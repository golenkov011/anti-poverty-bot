# G248 — Approved Reminder Fence Architecture and Implementation Gate Matrix

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only recording of owner-approved O246 decisions and implementation gates.

## 1. Owner decision status

The owner explicitly approved all five O246 decisions in the recommended wording from G247.

| Decision | Approved architecture |
|---|---|
| O246-01 | Separate durable per-user UserAuthorizationFence with monotonic authorization version and dispatch-block state; G34 lifecycle remains separate. |
| O246-02 | One generic ExternalOperation owns Telegram provider-effect identity, claim/fencing, RUNNING marker, terminal outcome and audit evidence. ReminderOccurrence owns schedule identity/revision and references the operation. |
| O246-03 | One canonical lease/fencing authority for the provider effect; no independent competing reminder and ExternalOperation leases. |
| O246-04 | In one transaction validate fence version, consent, entitlement, opt-in, task state/revision and exact occurrence lease, then persist ExternalOperation RUNNING and authorization evidence. Commit before Telegram I/O. |
| O246-05 | Close/revoke fence committed before RUNNING prevents send. RUNNING committed first preserves potentially in-flight evidence for reconciliation and blocks subsequent occurrences; ambiguous sends are never blindly retried. |

Approval source: owner response in the project conversation, 2026-12-24, confirming all five O246 decisions.

**Boundary:** this is architecture approval only. It does not authorize source/test edits, schema/DDL/migrations, database/Neon operations, compile/tests, GitHub Actions, Telegram/provider calls, production changes, deployment, merge or PR workflow changes.

## 2. Canonical target model

The approved architecture has four distinct durable concepts:

1. **UserAuthorizationFence** — per-user monotonic authorization version and dispatch-block state. It is the first serialization point for user-scoped authorizing/mutating operations.
2. **G34 lifecycle context** — owns close/revoke procedure state, steps, checkpoints and terminal lifecycle status. It is not merged into the authorization fence.
3. **ExternalOperation** — the only durable owner of a provider effect, including canonical identity, claim/fencing, invocation marker, provider outcome and audit evidence.
4. **ReminderOccurrence** — domain schedule projection: stable occurrence identity, schedule revision, due instant, reminder kind/resource, and reference to the canonical ExternalOperation.

No reminder-only provider-operation journal is to be created. A reminder schedule/occurrence table is not a second provider-effect journal; it must not independently claim provider outcome or retry authority.

## 3. Required dispatch transaction

The only approved logical dispatch boundary is:

1. Begin a short purpose-scoped transaction.
2. Acquire UserAuthorizationFence first and read its current monotonic version/state.
3. If applicable, validate G34 lifecycle state and close fence.
4. Validate current privacy consent, active subscription entitlement, reminder opt-in and (for task reminders) task status/revision.
5. Validate exact occurrence identity, expected schedule revision and canonical lease/fencing token.
6. Prepare/claim or validate the one canonical ExternalOperation under its approved identity.
7. Persist ExternalOperation RUNNING plus minimal authorization evidence bound to:
   - user authorization version;
   - lifecycle/generation context where applicable;
   - occurrence ID and schedule revision;
   - lease/fencing token;
   - provider effect identity.
8. Commit.
9. Only after commit, call Telegram outside all DB transactions and locks.
10. Persist the provider outcome in a new transaction:
    - confirmed success: mark ExternalOperation SUCCEEDED and persist minimal Telegram receipt; update schedule only with exact expected revision CAS;
    - definitive rejection: record typed evidence and policy-permitted retryable/terminal result;
    - ambiguous outcome: mark UNKNOWN; no automatic resend;
    - inconclusive reconciliation: NEEDS_REVIEW and block dependent retries.

If schedule revision changed after the invocation marker, preserve the old occurrence's provider receipt but do not mutate the new schedule. A later revoke/close cannot erase evidence for a potentially accepted provider call.

This sequence is a target contract, not a statement that current runtime already implements it.

## 4. Invalidation precedence

| Event ordering | Required behavior |
|---|---|
| Privacy/AI consent revoke or reminder opt-out commits before dispatch marker | Dispatch transaction sees new fence/version or settings and rejects send. |
| Subscription expires before dispatch marker | Reject send; do not rely on an earlier worker read. |
| Task completes, is rescheduled, archived or superseded before dispatch marker | Exact task/schedule revision validation rejects stale occurrence. |
| G34 close fence commits before dispatch marker | No Telegram send; lifecycle close can continue subject to G34 rules. |
| Dispatch marker commits before revoke/close | Preserve in-flight operation and minimum evidence; do not assume provider rejection. |
| Telegram send returns success, local outcome commit fails | Treat provider outcome as potentially accepted; reconcile authoritative evidence, never blindly resend. |
| Telegram request times out or process crashes after RUNNING | UNKNOWN; no auto-claim/resend until trusted evidence establishes non-acceptance. |
| Old worker returns after schedule changed | Receipt may be retained for old occurrence; schedule CAS fails and new schedule remains unchanged. |

## 5. Implementation gate matrix

| Gate | Required work | Current status | Permission needed |
|---|---|---|---|
| G248-01 | Record approved O246 architecture | <b>Complete</b> | None |
| G248-02 | Complete global lock/wait graph and prove fence-first order | Open; G215/G242 evidence incomplete | Static analysis now; runtime concurrency tests later |
| G248-03 | Resolve G34-O1..O5 and close integration contract | Open | Owner decisions |
| G248-04 | Resolve D-06 reminder revoke/timeout policy | Open | Owner decision |
| G248-05 | Resolve D-01/D-02/D-08/D-09/D-10 and O-113 evidence/retention/legal dependencies | Open | Owner/legal decisions |
| G248-06 | Freeze UserAuthorizationFence pure DTO/Protocol delta | Not implemented | Exact source approval |
| G248-07 | Freeze operational TransactionManager capability and preserve Payment UoW isolation | Not implemented | Exact source approval |
| G248-08 | Freeze ReminderOccurrence revision and ExternalOperation identity mapping | Partial existing Protocol; needs exact delta | Exact source approval |
| G248-09 | Design additive SQLite/PostgreSQL persistence and migration/backfill | Not implemented | Separate schema/DB approval |
| G248-10 | Implement concrete adapters and transaction composition | Not implemented | Separate source + schema approval |
| G248-11 | Author unit/SQLite/PostgreSQL/two-worker/failure-injection tests | Not complete | Separate test-authoring approval |
| G248-12 | Execute tests and concurrency proof | Not complete | Separate test-execution + isolated DB approval |
| G248-13 | Replace legacy reminder worker | Not implemented | Exact runtime source approval |
| G248-14 | Production rollout and operational monitoring | Not approved | Separate production/deployment approval |

## 6. Source ownership map (static baseline)

| Responsibility | Existing source | Current role / limitation |
|---|---|---|
| Legacy reminder worker and routes | commercial.py | Active read-check-send-advance path; no approved fence/ExternalOperation composition |
| Reminder/task SQL and commits | commercial_storage.py | Legacy storage functions own their transactions; cannot be nested inside a composed UoW |
| Worker startup | main.py | Polling and reminder worker are separate asyncio tasks |
| Reminder pure contracts | reminder_repository.py | Protocol/DTO only; no concrete persistence adapter or runtime wiring |
| Generic operation model | external_operation.py | Pure model; generic domains/statuses |
| Generic operation repository | external_operation_repository.py | Protocol/contract layer; no concrete SQLite/PostgreSQL adapter wired |
| Generic operation coordinator | external_operation_coordinator.py | Requires a compatible UoW; scoped OPERATIONAL currently locks product context |
| Transaction capabilities | transaction_uow.py | Protocol/capability definitions; no concrete reminder-capable operational manager |
| G34 lifecycle contracts | generation_models.py / generation_repository.py | Partial pure contracts; G34 state machine/adapters still incomplete |

Baseline is the exact branch snapshot referenced in G243/G245. Before implementation, re-fetch and verify all current blob SHAs; this map is not permission to edit these files.

## 7. Mandatory safety invariants

- UserAuthorizationFence is always acquired before domain locks.
- No network I/O occurs while a database transaction or lock is held.
- No legacy helper that opens/commits its own get_db() transaction is called inside the composed UoW.
- Payment UoW remains payment-scoped and does not silently acquire product-generation/reminder locks.
- One provider effect has one canonical ExternalOperation identity and lease/fence.
- RUNNING is durable before Telegram call.
- UNKNOWN never automatically retries.
- Schedule advancement is guarded by occurrence ID and schedule revision CAS.
- A later revoke/close cannot erase minimum evidence for an already-started potentially billable/external operation.
- SQLite and PostgreSQL must implement equivalent observable transitions; SQLite BEGIN IMMEDIATE alone does not prove PostgreSQL row-lock behavior.
- No global lock-order claim is accepted without independent-session concurrency evidence.

## 8. Open decisions not resolved by O246

O246 does not settle:
- G34-O1..O5 lifecycle vocabulary, retry, immutable procedure graph, worker and legacy quarantine details;
- D-06 reminder send/revoke/timeout handling details;
- D-01 provider/storage region, D-02 key custody/rotation, D-08 test DB identity/permissions, D-09 backup/restore/deletion replay, D-10 legal/operator model;
- O-113-01..10 legal retention and evidence policy;
- R241-D01..D07 product decisions: DST fall-back fold, localized task due-date display, overdue reminder behavior after re-enable, distributed worker topology and related timing semantics;
- complete G215 lock-order proof and runtime deployment replica count;
- exact schema, indexes, backfill, rollback and migration sequence;
- exact source/test file approval lists.

No retention duration, legal basis or production behavior is inferred.

## 9. Next documentation/static-analysis sequence

Continue within current permissions:

1. G249: update the owner-decision register/crosswalk so O246-01..05 are marked APPROVED, while G34/D/O-113 and implementation permissions remain open.
2. G250: reconcile G215/G217/G242 resource graph with the approved fence-first architecture; enumerate every writer that must acquire the fence and every path that must remain read-only.
3. G251: prepare a source-file-level pure contract delta packet for UserAuthorizationFence and ReminderOccurrence revision, without editing source.
4. G252: prepare a transaction capability and migration dependency packet, retaining separate approval gates.

Do not implement any of these contracts until the relevant exact source/test/schema permission is separately granted.

## 10. Non-actions

G248 is documentation-only:
- no source/test file changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.
