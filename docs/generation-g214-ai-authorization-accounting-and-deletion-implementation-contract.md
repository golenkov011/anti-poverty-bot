# G214 — AI authorization, accounting and deletion implementation contract

**Status:** documentation-only implementation contract; no source or schema authorization  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Reviewed source baseline:**

| File | Blob SHA |
|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` |

**Explicit non-actions:** no source/test/schema/migration changes; no compile or tests; no Actions, DB/Neon, provider/Telegram API, production, deployment, merge or PR workflow changes.

## 1. Purpose and scope

G211–G213 identified that the current AI reservation/accounting model is coupled to user-owned rows and does not provide a durable provider-invocation boundary, a shared revoke/close fence, or a separate answer-delivery lifecycle.

This contract translates those findings and the approved O203 architecture direction into a dependency-ordered implementation specification. It is not approval to implement any of the packages below.

The contract preserves the distinct ownership of:
- user authorization and consent;
- G34 account lifecycle and deletion;
- AI provider operation and cost accounting;
- project-wide budget controls;
- Telegram answer delivery;
- generic ExternalOperation recovery where a provider-side effect requires it.

It does not introduce a second generic external-operation journal alongside the approved ExternalOperation design.

## 2. Source facts that constrain implementation

1. `/ask` currently checks privacy consent, subscription and AI consent before creating a reservation, then calls `begin_ai_request()`, invokes the provider, settles the request and only then sends the Telegram answer.
2. The current request reservation is not a durable "provider invocation started" marker. A crash after reservation cannot be safely distinguished from a crash after provider acceptance.
3. The current provider exception branch retains the reservation because the outcome may be ambiguous. It does not distinguish definitive rejection from timeout/unknown.
4. `ai_usage` contains per-user request and cost aggregates and is also summed to enforce project-wide monthly limits.
5. Full privacy revoke and account deletion remove `ai_usage`, `ai_requests` and AI reconciliation rows. This can erase unresolved evidence and lower the calculated global totals.
6. AI-only consent revoke removes the consent row but does not fence an in-flight handler or its later answer delivery.
7. `transaction_uow.py`, generation/product/reminder repositories and ExternalOperation interfaces are contracts/Protocols at this baseline; the required shared persistent transaction implementation is not present in the inspected runtime.
8. The current quota bucket is UTC calendar month. The commercial plan descriptions say 30 days. O203-06 remains open; no quota-period migration is authorized.
9. P0 ExternalOperation model/repository/coordinator contracts exist, but there is no concrete persistent SQLite/PostgreSQL adapter or schema integration in the inspected baseline.
10. The G203 lock hierarchy is provisional. No globally proven lock order exists yet.

## 3. Target invariants

### 3.1 Authorization fence

- Every operation that can expose or process user data must be authorized against one durable per-user authorization generation/fence.
- Consent mutation, account-close initiation, AI reservation and AI invocation authorization must serialize through the same first boundary.
- A handler must not rely on an earlier in-memory consent check after another transaction may have revoked consent or advanced the fence.
- A stale worker carrying an older authorization generation cannot start a provider call or deliver an answer.
- The fence is a concurrency mechanism, not a replacement for separate privacy consent, AI consent, subscription entitlement or G34 lifecycle states.

### 3.2 AI request and provider evidence

- Reservation and invocation-start are separate durable transitions.
- The invocation marker is committed before the provider call begins.
- The provider call occurs outside all database transactions and row locks.
- A process crash/timeout after invocation-start is potentially billable and becomes UNKNOWN/NEEDS_REVIEW; it is never blindly retried.
- A confirmed provider result is settled idempotently against the exact request identity.
- A confirmed no-effect failure can release monetary reserve; whether it restores user request allowance remains owner policy O203-06.
- Provider usage/cost evidence and pricing version must be sufficient to reproduce the accounting calculation without retaining user question/profile text.

### 3.3 Global budget ledger

- Project-wide request/cost ceilings are based on project-owned period aggregates and operation transitions, not a sum of deletable user-owned rows.
- Global reservation, settlement and confirmed release are idempotent and transactionally coupled to the provider-operation state.
- Account deletion and privacy revoke cannot reduce already incurred or unresolved global spend.
- Global budget period and per-user entitlement period are separate policy dimensions.
- Do not silently change the current UTC calendar-month global budget or user quota behavior while implementing storage separation.

### 3.4 Answer delivery

- Provider completion and Telegram delivery are separate states.
- A completed answer must not require a second provider call merely because Telegram delivery failed.
- Delivery records contain only the minimum protected content/reference needed to deliver the already-generated response, with explicit access and retention rules.
- If content retention is not legally approved, the implementation must not silently persist raw answer text; use an approved encrypted/short-lived payload or a safe user-visible regeneration policy.
- Revocation/close after provider invocation can preserve accounting evidence while independently suppressing answer delivery.

### 3.5 Deletion and retention

- G34 owns the close procedure and final CLOSED transition.
- AI accounting owns the minimal unresolved provider-operation evidence and project budget transition.
- User-owned diagnostic/profile/conversation content is not retained merely because accounting evidence must survive.
- Before cleanup, unresolved AI operations must be settled or durably handed off to a minimal evidence record under approved retention authority.
- No arbitrary retention duration is invented. D-05, D-09 and O-113 legal decisions remain gates.

## 4. State model

The following is a logical state model; implementations may map it to the approved canonical enums where possible.

| Dimension | Candidate states | Owner |
|---|---|---|
| Authorization generation | ACTIVE, REVOKED, CLOSING, CLOSED (with monotonically increasing version) | User authorization/G34 |
| AI operation | RESERVED, INVOCATION_STARTED, SETTLED, CONFIRMED_NO_EFFECT, UNKNOWN, NEEDS_REVIEW | AI accounting / provider adapter |
| Global reservation | RESERVED, CONSUMED, RELEASED, UNKNOWN_RESERVED | Project budget ledger |
| Answer delivery | NOT_READY, READY, SUPPRESSED, SENDING, DELIVERED, DELIVERY_UNKNOWN | Delivery subsystem |
| Account lifecycle | G34 procedure/step states | G34 lifecycle |
| Provider side effect recovery | ExternalOperation canonical states | ExternalOperation |

Do not merge these into one status column. Each dimension answers a different question and has a different deletion/retention owner.

## 5. Transaction boundaries and ordering

### 5.1 Required transaction phases

**T1 — authorize and reserve**
- Acquire the per-user authorization fence first.
- Verify lifecycle is not CLOSING/CLOSED and required privacy/AI consent is current.
- Verify active entitlement and the currently approved quota policy.
- Reserve per-user allowance and project global budget atomically.
- Create the durable AI request with a unique idempotency identity and authorization generation.
- Commit.

**T2 — authorize invocation**
- Acquire the same authorization fence first.
- Verify the exact request remains RESERVED, authorization generation is unchanged, and consent/lifecycle still permits dispatch.
- Write INVOCATION_STARTED and the minimum provider/model/pricing metadata.
- Commit before network I/O.

**N — provider call**
- Invoke the provider outside a transaction.
- No database lock is held across the network call.
- Do not automatically retry after timeout or process uncertainty.

**T3 — settle provider outcome**
- Reopen a transaction and acquire locks in the proven global order.
- Verify exact request identity and current operation version/fence.
- Apply provider evidence; transition to SETTLED, CONFIRMED_NO_EFFECT or UNKNOWN.
- Replace/release global reservation exactly once.
- Apply per-user quota behavior only according to approved O203-06.
- Preserve minimal accounting evidence if user authorization has since been revoked or account close has begun.
- Commit.

**T4 — authorize and deliver answer**
- Acquire the authorization fence first.
- Verify delivery remains permitted for the current authorization generation.
- Create/claim one delivery occurrence with a lease/fencing token.
- Commit; send Telegram outside the transaction.
- Persist confirmed delivery or UNKNOWN outcome in a second transaction.
- A delivery retry must reuse the completed response and must never call the AI provider again.
- If revoke/close wins before delivery authorization, mark delivery SUPPRESSED without deleting accounting evidence.

**T5 — revoke or close**
- Acquire authorization fence first and advance authorization generation.
- Prevent any new reservations, invocation markers and answer deliveries under the old generation.
- Identify in-flight operations.
- Operations before INVOCATION_STARTED may be safely cancelled only under a durable proof that provider dispatch did not begin.
- Operations after INVOCATION_STARTED remain potentially billable until verified outcome/reconciliation.
- Transfer minimal unresolved evidence to the accounting owner before G34 cleanup.
- Delete user-owned content only after the G34 deletion ledger and required accounting handoff are durable.
- Commit each lifecycle step according to G34; do not hold a transaction across Telegram/provider calls.

### 5.2 Lock order remains conditional

Candidate order from G203:
1. per-user authorization fence;
2. G34 lifecycle/close row only when required;
3. one domain serialization resource (AI request/usage, payment mutex, product context or reminder lease);
4. domain rows in documented local order;
5. audit/outbox.

This is not yet a proven global order. Before adapter implementation, construct the full resource wait-for graph including:
- AI reservation, finish, reconciliation and deletion;
- payment activation/cancellation/refund and account close;
- reminder claim/send/advance and revoke;
- product generation writes and close;
- ExternalOperation claim/reconcile/finalization;
- any advisory locks and uniqueness waits.

No transaction may acquire the authorization fence after a domain lock. No network call may occur while locks are held. If G34 and payment require a cross-context handoff, split it into durable transactions rather than nesting UoWs.

## 6. Implementation work packages and dependencies

| Package | Scope | Depends on | Gate |
|---|---|---|---|
| W0 — policy and evidence freeze | O203-06, AI payload/consent, provider usage evidence, D-05/D-09/O-113 retention | owner/legal decisions | no implementation until closed |
| W1 — authorization fence | persistent per-user fence, monotonic generation, transaction API, caller inventory | W0 and proven lock graph | separate source/schema approval |
| W2 — AI operation accounting | reserve/invocation marker/settlement/UNKNOWN; provider verifier boundary | W1, W4 | source/schema approval |
| W3 — project global budget ledger | project-owned period aggregate, atomic reservation/settlement/release, reconciliation | W2, W4 | schema/migration approval |
| W4 — transaction manager/adapters | concrete SQLite/PostgreSQL UoW, connection-accepting repositories, rollback/CAS | full lock graph, D-08 | DB/test identity approval |
| W5 — answer delivery | durable delivery occurrence, protected payload/reference, suppression, lease/recovery | W1, W2, W0 retention decision | source/schema approval |
| W6 — G34 close handoff | lifecycle step + AI evidence handoff + cleanup checkpoint | W1–W5, G34 decisions | separate lifecycle/DB approval |
| W7 — migration and backfill | preserve existing reservations and aggregates; reconcile unknown legacy rows | W0–W6 | backup/restore and migration approval |
| W8 — acceptance and release | SQLite/Postgres parity, race/failure injection, readiness evidence | W1–W7 | test execution and release approvals |

### Dependency rule

W1, W4 and the lock graph are foundational. W2/W3/W5 must not be built on a fake in-memory fence or a Protocol-only UoW. W6 cannot delete user data before W2/W3 provide a durable evidence handoff. W7 cannot be planned as a destructive migration until unknown/reserved rows have an explicit classification.

## 7. Data migration and legacy compatibility

Migration must be additive and reversible until parity is proven.

1. Inventory all current writers/readers of `ai_usage`, `ai_requests`, reconciliation confirmations and all legacy aggregate quota functions.
2. Snapshot and classify existing request states: reserved, settled, failed, unresolved, and rows with missing/mismatched aggregates.
3. Do not infer provider outcome from age alone. A stale reservation may be UNKNOWN, not a confirmed failure.
4. Backfill project global aggregate from the best available existing accounting evidence, record the source and reconciliation status, and do not claim exactness where user deletion may already have erased history.
5. Preserve current per-user quota semantics during dual-read/dual-write until O203-06 is approved.
6. Introduce idempotent dual-write/compare phase; do not allow both old and new paths to independently charge the same request.
7. Cut over only after exact reconciliation tolerances, no unexplained differences, and SQLite/PostgreSQL parity are evidenced.
8. Retire legacy functions only after repository-wide zero-caller proof and tests are migrated.

No schema, SQL, migration script or backfill is authorized by this document.

## 8. Required acceptance matrix

### Authorization and revoke
- A revoke committed before T1 prevents reservation.
- A revoke between T1 and T2 prevents invocation marker and provider call.
- A revoke after T2 preserves potential billing evidence but prevents T4 delivery if policy says so.
- A stale worker with an older authorization generation cannot dispatch or deliver.
- Account close racing with any AI transition has one deterministic winner at the fence.

### Provider and budget
- Reservation is globally counted exactly once.
- Confirmed no-effect releases money reserve exactly once.
- UNKNOWN retains the reserve and blocks automatic retry.
- Settlement replaces reserve with actual cost exactly once.
- Duplicate callback/reconciliation cannot double-settle or double-release.
- Deletion of user rows cannot reduce project global totals.
- Pricing/model version and token evidence reproduce the settled cost.
- Missing provider usage evidence follows a documented conservative fallback, not an invented actual cost.

### Delivery
- Provider success + Telegram failure creates a recoverable delivery occurrence.
- Delivery retry never calls provider again.
- Revoke/close before delivery authorization suppresses delivery.
- Ambiguous Telegram send does not trigger blind duplicate send unless Telegram idempotency/evidence semantics support it.

### Lifecycle and database parity
- G34 cannot mark CLOSED before unresolved operation evidence is handed off.
- No DB transaction spans provider/Telegram network I/O.
- No lock inversion in the complete resource graph.
- SQLite and PostgreSQL have equivalent outcomes under concurrent reserve/revoke/settle/delete/deliver races.
- Crash after every commit boundary recovers without double charge, lost evidence or unauthorized delivery.

## 9. Owner and legal decisions still open

- **O203-06:** quota unit, failed-provider allowance behavior, quota period anchor and delivery-failure policy remain unapproved. No rolling 30-day quota or changed failure refund rule is authorized.
- **D-05:** AI in-flight cost/revoke policy and evidence handling.
- **D-09:** backup/restore/deletion-ledger replay.
- **D-01/D-02/D-04/D-08/D-10:** provider/region, key management, payment evidence, test DB identity, legal/operator model.
- **O-113-01..10:** retention and legal review.
- AI consent wording versus exact financial values sent to provider remains an open alignment issue.
- Provider authoritative usage/billing reconciliation semantics and answer payload retention remain open.

## 10. Explicit authorization boundary

This document is a technical contract only. It does not authorize:
- modifying `commercial_storage.py`, `commercial.py`, `ai_assistant.py`, `bot.py`, `main.py` or any other source file;
- adding or editing tests;
- adding schema, DDL, migrations, backfills or changing storage backend;
- compiling or running tests;
- GitHub Actions;
- Neon/DB operations;
- Telegram/provider API calls;
- production, deployment, service restart, merge or PR workflow changes.

Each implementation package requires a separate explicit scope approval. Test authoring and test execution are separate approvals. Production and deployment remain separately gated.
