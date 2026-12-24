# G207 — Cross-Context Implementation Dependency and Acceptance Matrix

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only; source-backed dependency analysis and implementation sequencing.  
**Owner decisions applied:** O203-01..05 as approved with qualifications in G204. O203-06 remains open at the detail level.  
**Related:** G148–G159, G169–G175, G180–G206, especially G202–G206.

## 1. Purpose

G207 consolidates the approved concurrency direction, the live callsite inventory and the two integration designs into one dependency-ordered implementation plan. It answers:

1. Which work must happen first, and why?
2. Which components can be developed independently after their prerequisites?
3. Which architectural questions still block schema or runtime implementation?
4. What evidence is required before a work package can be called complete?

G207 does not claim that the global lock order is implemented or proven. It does not authorize source edits, tests, schema, database, provider, production or deployment actions.

## 2. Source baseline and verified current behavior

The source-backed baseline was re-fetched from this branch. The relevant file SHAs match the inventory in G205:

| File | Blob SHA | Verified behavior relevant to G207 |
|---|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | AI reservation uses PostgreSQL period advisory lock before usage/request writes; AI finish locks request then usage; AI reconciliation uses request → confirmation → usage; revoke/delete remove confirmations before usage/request; delete-account subscription update does not use payment mutex. |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | `/ask` performs consent/subscription checks in separate reads, reserves, calls provider, settles and sends answer; no durable invocation marker or answer-delivery receipt. Reminder worker runs separately and advances schedules after send exceptions. |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | Privacy revoke calls one legacy cleanup function; account delete calls Telegram auto-renew cancellation, local sync, then deletes account data; no durable G34 close ledger/checkpoint in these handlers. |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | Generation UoW and lifecycle operations are Protocol contracts, not concrete runtime adapters. |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Product/plan/expense/reminder-settings UoWs are Protocol-only; live bot writes still use legacy user_id-based storage. |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Durable occurrence/lease/authorization/receipt/UNKNOWN contract exists as a Protocol; no concrete adapter or live worker integration. |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | Coordinator accepts caller-owned UoW and separates network I/O; no persistent adapter is present. |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` | Payment and readiness capabilities are Protocol-only; Payment capability intentionally excludes generation/Product locks. |

This is static evidence from the named source snapshots. It is not a dynamic call graph, database inspection or runtime concurrency proof.

## 3. Approved architecture constraints

The following are binding design constraints from G204:

- One per-user authorization/close fence is the first lock/CAS point for user-scoped operations that authorize, revoke, close or mutate user-owned state.
- The fence is distinct from privacy consent, AI consent, payment entitlement, G34 lifecycle state and ExternalOperation.
- First committed fence transition wins. A Telegram-confirmed payment arriving after close begins must be durably retained as evidence but must not silently grant entitlement.
- Before an AI invocation marker, revoke/close prevents provider dispatch. After the marker, the exact request may require accounting/reconciliation, but it cannot gain new dispatch permission or deliver an answer without a fresh authorization check.
- Reminder delivery authorization under the fence is the linearization point. A possibly accepted send that times out becomes UNKNOWN and is not automatically resent.
- Lock hierarchy direction is approved conditionally, but the complete cross-context order must be proven against all callers/adapters before implementation.
- Payment UoW remains restricted; do not smuggle a generation lock into it.
- O203-06 does not define a concrete quota policy. No implementation may assume that quota means attempts, billable calls, successful provider responses or delivered answers.

## 4. Dependency graph

The critical path is:

```text
D0 — Freeze unresolved policy and physical contracts
 |
 +--> D1 — UserAuthorizationFence + transaction/lock contract
 |      |
 |      +--> D2 — Concrete transaction manager and shared fence adapter
 |      |      |
 |      |      +--> D3 — AI authorization + evidence-only completion
 |      |      |
 |      |      +--> D4 — Payment / G34 close handoff
 |      |      |
 |      |      +--> D5 — Reminder occurrence delivery
 |      |      |
 |      |      +--> D6 — Product/generation write adoption
 |      |
 |      +--> D7 — Source callsite migration (incremental per domain)
 |
 +--> D8 — Independent-connection concurrency, rollback and parity proof
        |
        +--> D9 — Readiness, operational recovery and release gates
```

D3, D4, D5 and D6 can proceed as separate domain workstreams only after D1/D2 define the same first-lock and transaction semantics. Their provider network calls remain outside transactions. D8 must test mixed cross-domain interleavings, not just each repository in isolation.

## 5. Stage D0 — Close policy and physical-contract blockers

Before schema or adapter implementation, record decisions or formal constraints for:

| Item | Required resolution | Why it blocks |
|---|---|---|
| O203-06 | Explicitly define what consumes a per-user AI quota unit and how failed/uncertain requests are treated. | Determines reservation release, retries, usage accounting and whether answer-delivery failure consumes quota. |
| O203-01 physical placement | Compare dedicated user-fence row against a field/row in the G34 lifecycle aggregate; choose one only after G34 record/lock semantics are specified. | The logical decision is approved, but no physical schema is selected. |
| G34-O1..O5 | Close procedure state vocabulary, retry/step rules, immutable procedure graph, notification boundary and ambiguous legacy-operation quarantine. | Lifecycle close cannot be safely wired without the owning state machine. |
| D-01/D-02/D-04/D-05/D-08/D-09/D-10 | Resolve provider/data region, integrity/HMAC key handling, payment evidence, AI evidence, test DB identity, backup/recovery and legal/operator model. | These affect schema, security, retention, test environment and production readiness. |
| O-113-01..10 | Obtain qualified legal/retention decisions; do not invent retention durations. | Determines which consent, payment, AI and operation evidence may be retained and for how long. |
| AI payload/consent | Reconcile exact financial values currently sent to provider with the notice wording about anonymized indicators. | Dispatch authorization must describe the actual payload. |
| Provider evidence and price | Define authoritative usage/billing evidence and tariff identity, or explicitly mark what remains operator-attested. | Settlement cannot claim provider-verified costs without provider evidence. |
| Telegram semantics | Confirm exact refund amount representation and recurring-chain identity semantics before those values become immutable operation fingerprints. | Prevents incorrect idempotency identity or refund matching. |

D0 can be advanced by documentation/legal review in parallel. No D0 item is resolved by a broad «Продолжай».

## 6. Stage D1 — User fence and global transaction contract

### D1.1 Logical contract

The fence must expose a narrow capability, not a raw connection:

- read the current authorization state/version;
- CAS an allowed state transition (ACTIVE, revoked/closing terminal direction as specified by approved lifecycle policy);
- validate a captured authorization version;
- authorize only an explicitly scoped continuation;
- return a monotonic fencing version;
- reject stale workers and stale captured contexts.

It must not expose arbitrary domain SQL, provider credentials, raw financial data or a way for a domain to silently advance a newer fence state.

### D1.2 Physical placement evaluation

Two candidates remain:

1. **Dedicated user-fence record.** Cross-domain owner is explicit; can be acquired first by AI, payment, product, reminder and lifecycle transactions. Adds a new table and migration/readiness obligations.
2. **Fence fields on G34 lifecycle record.** Avoids a second serialization row, but requires a lifecycle record to exist before any consent/payment/AI/product path and requires every path to share its lock contract.

G207 recommends the dedicated logical capability regardless of physical storage. It does not select the physical candidate because the current G34 lifecycle implementation is not concrete and D0 legal/schema decisions remain open.

### D1.3 Lock hierarchy to prove

The candidate order remains:

1. user authorization fence;
2. G34 lifecycle row only when required by the exact use case;
3. one domain serialization resource (payment mutex, AI reservation advisory lock, product context, reminder occurrence lease);
4. domain rows in documented local order;
5. audit/outbox rows.

Rules:

- Never acquire the user fence after a domain lock.
- Payment: fence → `payment_user_locks` → payment/intent/subscription/chain rows → ExternalOperation rows.
- AI reservation: fence → period advisory lock → usage/request rows.
- AI terminal/reconciliation: fence validation before AI rows; then request → confirmation (if applicable) → usage.
- G34 close/revoke: fence first; then stable sorted request rows → confirmations → usage. Do not start with confirmation or usage.
- Reminder: fence → occurrence lease/receipt state; Telegram outside transaction.
- Product: fence → exact immutable generation context → product rows.
- No network I/O while any DB transaction, row lock, advisory lock or user fence is held.
- SQLite writer serialization is a backend-specific equivalent, not proof of PostgreSQL correctness.

**Conflict requiring explicit adapter proof:** the current Payment UoW excludes generation locks. The fence is not a generation lock. A future adapter may compose the narrow fence capability before Payment + ExternalOperation without exposing Product capabilities. This must be demonstrated by one-connection transaction contracts and lock-order tests; do not weaken Payment capability itself.

## 7. Stage D2 — Concrete transaction manager and adapters

This stage is the shared infrastructure prerequisite for runtime adoption:

- one connection per UoW;
- explicit begin, commit, rollback and close;
- no nested `get_db()` wrappers inside a composed transaction;
- purpose-bound capability surfaces;
- no auto-DDL or startup schema mutation;
- exact CAS/rowcount checks;
- SQLite and PostgreSQL parity;
- read-only readiness remains genuinely read-only.

Required adapter families:

- user-fence repository/capability;
- G34 lifecycle repository and deletion-ledger/step adapter;
- Payment + ExternalOperation adapter;
- AI accounting/evidence-only adapter;
- Product/generation adapter;
- Reminder occurrence/receipt adapter.

Do not create all domain adapters in one large patch. Implement the transaction manager and fence first, then add domain capabilities one by one.

## 8. Stage D3 — AI authorization and evidence-only completion

### Current defects to close

- Consent, subscription and lifecycle checks in `/ask` are separate reads from `begin_ai_request()`.
- `begin_ai_request()` does not atomically validate consent/fence.
- There is no durable pre-provider invocation marker.
- Provider timeout is conservatively left reserved, but no marker distinguishes definitely-not-started from potentially billable.
- `_finish_ai_request()` and reconciliation need the common fence-first rule without reversing the AI row order.
- Privacy revoke/account deletion currently delete AI request/usage evidence, including potentially in-flight requests.
- After settlement, `/ask` sends the answer without a fresh AI-consent/fence check.
- Exact financial amounts are currently placed in the provider summary while consent wording describes anonymized indicators.

### Target flow

1. Read-only preflight may improve user feedback but is never authoritative.
2. One reservation transaction: fence first; verify privacy consent, AI consent, active lifecycle, subscription/plan and approved quota/budget; persist request and captured authorization version.
3. Invocation-marker transaction: fence first; verify same version and consent; persist exact durable invocation marker/lease.
4. Commit, then call provider outside DB locks.
5. Provider success or ambiguity is recorded using evidence-only completion: exact pre-existing request only; request → confirmation → usage order; no new request, provider call, consent mutation, subscription change or product write.
6. Before Telegram answer delivery, perform a fresh fence + AI-consent check. If revoked/closing, suppress answer while preserving accounting evidence.
7. Reconciliation uses trusted provider evidence or separately approved operator-attested evidence; do not label the latter provider-verified.

Quota semantics (O203-06) must be decided before finalizing whether a confirmed provider failure releases quota, whether a successful but undelivered answer consumes quota, and how retry is charged.

## 9. Stage D4 — Payment and G34 close handoff

### Current defects to close

- Account deletion calls Telegram cancellation, then local subscription sync, then cleanup; no durable G34 procedure/step/receipt controls this sequence.
- `delete_account_data()` updates subscription status without the existing `payment_user_locks` mutex.
- Delayed Telegram payment events are persisted first, which must be preserved, but no close-fence rule currently blocks entitlement activation after close wins.
- Payment UoW intentionally excludes generation/Product locks.
- Telegram result uncertainty must not trigger a blind second cancellation/refund.

### Candidate handoff recommendation

Prefer a **recoverable, two-transaction G34 ↔ Payment handoff** over nesting a full lifecycle UoW inside Payment UoW:

1. G34 close initiation commits the user fence transition to CLOSING and persists an immutable procedure/step identity. No network call.
2. G34 step persists a deterministic reference to the exact cancellation ExternalOperation identity (and, where available, operation ID) before provider invocation. Repeating this preparation is idempotent.
3. Payment-scoped transaction acquires the user fence first, then payment mutex, then exact subscription/chain and ExternalOperation records. It permits only the close-authorized cancellation step; ordinary checkout/activation/recovery rejects CLOSING.
4. Persist RUNNING/invocation marker and commit.
5. Call Telegram outside transaction.
6. Finalize local auto-renew state and ExternalOperation evidence under fence → payment mutex → exact payment/chain → operation/audit order. Ambiguous result becomes UNKNOWN.
7. G34 worker discovers the deterministic operation identity, verifies terminal state/evidence and marks its step complete. If the process crashes between Payment finalization and G34 step completion, the worker repairs the link idempotently.
8. G34 cleanup starts only after all required payment operations are resolved and the deletion-ledger receipt gate is satisfied.

This recommendation preserves the Payment capability boundary and avoids a cross-domain nested UoW. It is still a design candidate: G34 procedure/step adapter, deterministic identity lookup and link-repair behavior must be specified and approved before source implementation.

### Delayed paid event

- Persist the exact Telegram-confirmed event even after close starts.
- Recheck fence before entitlement activation.
- If close won first, keep the event in a review/reconciliation path; do not auto-activate entitlement.
- If activation committed first, G34 must observe the exact subscription and perform the required cancellation/reconciliation.
- Refund policy, provider evidence and legal treatment remain open.

## 10. Stage D5 — Reminder delivery

### Current defects to close

- Live worker is separate from polling and can interleave with handlers or another process.
- It checks consent/subscription and due state in separate transactions.
- It calls Telegram and advances schedule; generic send exceptions also advance, so ambiguous results are not represented durably.
- Task reminder flow advances after any attempted send, even when Telegram outcome may be ambiguous.
- Reminder queue Protocol already describes occurrence identity, lease/fencing, delivery authorization, receipt, UNKNOWN and confirmed-unsent release, but has no adapter/live worker integration.

### Target flow

1. List due occurrences without claiming delivery.
2. Claim one occurrence with durable lease and fencing version under fence.
3. Authorize delivery under current fence, consent, subscription and exact generation context.
4. Commit, then send through Telegram gateway outside transaction.
5. Confirmed send: persist Telegram message receipt and schedule advancement atomically for that lease.
6. Definite not-sent: release only with authoritative proof and retry policy.
7. Timeout/ambiguous result: persist UNKNOWN; never automatically resend.
8. Disable/revoke/close before authorization prevents send. If authorization committed first, one already-authorized attempt may complete; this boundary must be reflected in user notice and audit policy.

## 11. Stage D6 — Product and generation writes

All live product mutations currently using legacy user_id-based storage must move incrementally to immutable `UserDataContext` and context-bound Product UoWs:

- diagnostics and plan creation/update;
- task completion, reschedule and plan history;
- expense breakdown persistence;
- reminder settings;
- any future progress/history writes.

A stale or closed generation must be rejected; no helper may silently capture a replacement generation after the user fence changed. This work depends on D1/D2 and the G34 lifecycle context, but can be migrated feature-by-feature after the transaction manager is stable.

## 12. Stage D7 — Callsite migration register

| Priority | Current path | Target package | Must preserve |
|---|---|---|---|
| P0 | `accept_privacy_consent()`, explicit consent button | AUTH | Explicit action; exact notice version/hash; no implied consent. |
| P0 | `revoke_ai_consent()`, `/ai_revoke` | AI | Prevent new dispatch; do not erase potentially billable in-flight evidence. |
| P0 | `revoke_privacy_consent()`, `/revoke_privacy` | AUTH + G34 + AI | Fence before cleanup; privacy revoke does not cancel subscription. |
| P0 | `delete_account_data()`, `/delete_me` | G34 + PAYMENT + AI | Close fence first; payment mutex; ExternalOperation; no cleanup before receipt. |
| P0 | `begin_ai_request()`, `/ask` | AI | Consent/fence atomic reservation; quota policy; invocation marker. |
| P0 | `_finish_ai_request()`, reconciliation | AI | Request → confirmation → usage; evidence-only completion. |
| P0 | `successful_payment()`, activation/recovery | PAYMENT | Inbox-first durable event; close precedence; no post-close entitlement. |
| P1 | Subscription cancellation/refund | PAYMENT | ExternalOperation; exact identity; UNKNOWN reconciliation; no blind retry. |
| P1 | `reminder_worker()`, reminder settings | REMINDER | Occurrence lease; fence authorization; receipt/UNKNOWN. |
| P1 | Product/plan/expense writes | PRODUCT | Immutable generation context; stale/closed rejection. |
| P2 | Read-only help/status/readiness | READ-ONLY | Revalidate before any later mutation; no write capability in readiness. |

This prioritization is about dependency and risk, not permission to change source.

## 13. Stage D8 — Required verification matrix

No package is complete on static review alone. The following evidence is required after separate approval for test authoring and execution:

### Cross-context PostgreSQL concurrency
- AI reserve versus AI revoke;
- AI finish versus privacy revoke;
- AI reconcile versus account close;
- payment activation versus close initiation;
- delayed successful_payment versus close;
- payment cancellation finalization versus close-step recovery;
- reminder authorization versus disable/revoke/close;
- two workers/processes claiming the same reminder occurrence;
- mixed AI/payment/reminder operations for the same user and for different users.

### Transaction correctness
- one connection per composed UoW;
- exact commit/rollback on all exceptions and early returns;
- stale fence version rejected;
- stale operation lease/fencing token rejected;
- rowcount mismatch rolls back every related mutation;
- no nested connection/commit path;
- no provider call while transaction open.

### Crash and uncertainty
- crash before invocation marker;
- crash after marker before provider call;
- provider accepts then worker crashes before local finalization;
- local finalization commits but G34 step completion does not;
- AI provider returns but settlement fails;
- AI settlement succeeds but consent is revoked before answer delivery;
- reminder Telegram send times out after possible acceptance;
- UNKNOWN operation does not auto-retry.

### Backend parity
- SQLite writer serialization and rollback;
- PostgreSQL independent-connection row-lock behavior;
- exact unique constraints/CAS/rowcount parity;
- migration readiness and read-only checks;
- backup/restore and deletion-ledger recovery under approved D-09 policy.

## 14. Work-package order and exit gates

| Order | Work package | Entry gate | Exit gate |
|---:|---|---|---|
| 0 | Policy/contract closure | G204 recorded | O203-06, physical fence placement, G34/O-113/D prerequisites resolved or explicitly scoped as blockers. |
| 1 | User fence + lock graph | D0 contract baseline | Fence API, physical design, caller inventory and lock graph consistent; no path takes fence after domain lock. |
| 2 | TransactionManager + adapters foundation | WP1 approved; schema/keys decisions | Concrete one-connection UoW, explicit rollback, no nested helpers, SQLite/Postgres contract evidence. |
| 3 | AI authorization/evidence lifecycle | WP2 + O203-06 + AI payload/retention policy | Atomic reserve/marker, evidence-only completion, answer suppression, mixed concurrency proof. |
| 4 | Payment/G34 handoff | WP2 + G34 procedure and payment evidence | Delayed paid event review, deterministic operation recovery, payment mutex and close-fence race proof. |
| 5 | Reminder occurrence delivery | WP2 + retention/UNKNOWN policy | Live worker uses durable occurrence lease/receipt; no blind resend; disable/revoke race proof. |
| 6 | Product/generation adoption | WP2 + G34 context model | All user-owned writes bind exact immutable context and reject stale/closed generation. |
| 7 | Cross-domain verification | WP3–WP6 implementation | Full independent-connection, crash, rollback, SQLite/Postgres parity matrix passes. |
| 8 | Release/readiness | WP7 evidence + legal/ops gates | Read-only readiness green, recovery runbooks, approved migrations/backups, production approval separately obtained. |

## 15. Approval boundaries

G204 owner approval permits use of O203-01..05 as conditional architecture directions and further documentation/static analysis. It does not authorize implementation.

Separate explicit approval is required for:
- each source-code work package and exact files;
- test authoring;
- test execution or compile/lint;
- schema/DDL/migrations and backup/restore;
- DB/Neon inspection or operations;
- Telegram/AI provider API;
- GitHub Actions;
- production, Infrlo, deployment/restart;
- PR creation/editing/merge or branch workflow changes.

No paid services or billing changes are implied.

## 16. Conclusion

The critical path is not “add a lock to every function.” It is: settle policy and physical fence contract → build a single-connection purpose-bound transaction foundation → migrate AI, payment/G34, reminders and product domains independently against the same first-lock rule → prove mixed PostgreSQL concurrency, crash recovery and backend parity.

The two most important blockers before implementation are:

1. the physical UserAuthorizationFence/G34 composition and complete lock graph;
2. O203-06 AI quota semantics, together with the AI payload/retention policy.

The payment/G34 handoff should initially favor the recoverable two-transaction design because it preserves the restricted Payment UoW boundary; it must not be implemented until the G34 step adapter and deterministic recovery contract are approved.

**Non-actions:** no source or test files changed; no tests, compile, Actions, schema, database/Neon, Telegram/provider APIs, production, deployment, merge or PR workflow operations were performed.
