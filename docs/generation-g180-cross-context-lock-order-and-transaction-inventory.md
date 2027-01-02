# G180 — Cross-Context Lock Order and Transaction Inventory

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Scope:** inspect source-level transaction and row-lock patterns in payment, AI accounting, diagnostic storage, product/generation contracts and ExternalOperation contracts. No database was opened and no concurrency test was run.

## 1. Executive result

The current application has several local transaction/locking mechanisms, but no concrete shared TransactionManager or verified global cross-context lock order is present in the inspected source.

A significant new static finding is visible in PostgreSQL AI request reconciliation:
- prepare path locks ai_requests first, then upserts ai_request_reconciliation_confirmations;
- reconcile path locks ai_request_reconciliation_confirmations first, then locks ai_requests.

When both paths overlap for the same request and an existing confirmation row, this opposite lock order can form a PostgreSQL deadlock cycle. SQLite's BEGIN IMMEDIATE serializes writers differently, so the same cycle is not established for SQLite. This is a static risk; no live deadlock or runtime failure was observed.

Other findings:
- payment operations consistently use a per-user payment_user_locks row before mutating payment/subscription/chain records;
- AI accounting has separate PostgreSQL advisory/row locks and SQLite BEGIN IMMEDIATE transactions;
- privacy revoke and account deletion do not acquire a common user/generation close lock before deleting product/AI data;
- reminder paths use read/check/update flows without a visible shared generation fence;
- GenerationRepository and ProductRepository are Protocols; no concrete adapters were found in the inspected root source;
- P0 ExternalOperation contracts expose caller-owned UoW boundaries, but the inspected repository has no concrete persistent SQLite/PostgreSQL adapter or schema.

## 2. Source snapshot

| File | Blob SHA | Scope |
|---|---|---|
| commercial_storage.py | 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a | Payment and AI SQL transactions, locks, commits |
| storage.py | c09a051b452123071991cea517d53b124185d91b | SQLite migration transaction and diagnostic writes |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc | Generation transaction Protocol |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 | Product UoW Protocols |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 | ExternalOperation repository contract |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 | Coordinator caller-owned transaction methods |
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 | Transaction purpose/capability contracts |

## 3. Existing transaction and lock families

### 3.1 Shared connection helper

storage.py::get_db opens one SQLite or PostgreSQL connection, yields it and closes it. It does not expose a shared application UoW, automatically commit on clean exit or explicitly roll back every uncommitted transaction in a common exit block. Existing storage functions own their commits and transaction boundaries.

The placeholder helper converts ? to %s for PostgreSQL. This is SQL dialect adaptation, not transaction composition.

### 3.2 Diagnostic storage

- SQLite legacy money-schema rebuild explicitly starts BEGIN IMMEDIATE, performs a table rebuild, commits on success and rolls back on exception.
- Ordinary profile/progress functions open their own connection and commit their own writes.
- These operations do not acquire a GenerationRepository lock or a shared user close fence.

### 3.3 Payment

The payment schema defines payment_user_locks(user_id PRIMARY KEY). Payment mutation callsites generally:
1. insert the per-user lock row if absent;
2. select the row, appending FOR UPDATE for PostgreSQL;
3. read/revalidate exact payment, intent, subscription or chain identity;
4. perform conditional updates;
5. commit once.

This pattern appears across checkout claim/activation, subscription cancellation/synchronization, refund reservation/finalization, payment event reconciliation and recovery. Some paths perform an initial non-locking lookup to discover user_id, then acquire the per-user lock and re-read exact state before mutation.

This is a local payment serialization discipline. It is not yet a shared lock protocol with G34 generation closure, AI, product or reminders.

### 3.4 AI request accounting

PostgreSQL:
- begin_ai_request uses pg_advisory_xact_lock keyed by period to serialize global quota/budget reservations;
- _finish_ai_request locks the exact ai_requests row FOR UPDATE, then updates ai_usage;
- prepare_ai_request_reconciliation locks ai_requests FOR UPDATE, then upserts the reconciliation confirmation;
- reconcile_ai_request locks the confirmation row FOR UPDATE, then the ai_requests row FOR UPDATE, then the ai_usage row FOR UPDATE.

SQLite:
- begin_ai_request, _finish_ai_request, prepare_ai_request_reconciliation and reconcile_ai_request use BEGIN IMMEDIATE before reading/updating relevant rows.

AI request accounting is not protected by payment_user_locks and has no common generation close fence in the inspected code.

### 3.5 Reminders

Reminder reads and updates use independent connection scopes. The worker obtains due rows, then re-checks due/consent/subscription conditions before sending, and advances schedules in separate storage calls. No shared lock is visible that serializes reminder delivery against privacy revoke or generation closure. A Telegram send may have an uncertain outcome independent of the later schedule update.

### 3.6 Generation and product

GenerationRepository defines lock_generation and a unit_of_work Protocol. ProductRepository defines context-bound ProductUnitOfWork contracts. These are interfaces only in the inspected repository snapshot; no concrete adapter/transaction implementation was found in the inspected root files.

### 3.7 ExternalOperation

P0 coordinator/repository contracts include a payment-scope lock and caller-owned UoW methods. The coordinator asks the supplied UoW to lock payment scope before preparing payment-domain operations. This is a contract boundary, not proof of persistent database lock behavior: no concrete SQLite/PostgreSQL adapter, migration or shared TransactionManager is present in the inspected source.

## 4. G180-F01 — PostgreSQL AI reconciliation lock inversion

### 4.1 Prepare path

commercial_storage.py::prepare_ai_request_reconciliation:
1. PostgreSQL SELECTs the target ai_requests row FOR UPDATE.
2. Reads the corresponding ai_request_reconciliation_confirmations row without FOR UPDATE.
3. Performs INSERT ... ON CONFLICT(request_id) DO UPDATE on the confirmation row.
4. Commits.

Thus, for an existing confirmation row, the upsert may need a row lock after the request row is already locked.

### 4.2 Reconcile path

commercial_storage.py::reconcile_ai_request:
1. PostgreSQL SELECTs the confirmation row FOR UPDATE.
2. SELECTs the ai_requests row FOR UPDATE.
3. SELECTs the ai_usage row FOR UPDATE.
4. Updates usage, request and confirmation; commits.

### 4.3 Potential wait cycle

If prepare and reconcile overlap for the same request:
- prepare can hold ai_requests and wait for the confirmation row;
- reconcile can hold the confirmation row and wait for ai_requests.

This is a classic opposite-order row-lock cycle and may be detected by PostgreSQL as a deadlock, aborting one transaction. The exact timing and occurrence rate are runtime-dependent.

SQLite uses BEGIN IMMEDIATE for both flows and serializes database writers before these reads, so this exact two-row PostgreSQL cycle is not established for SQLite.

**Severity: HIGH for PostgreSQL correctness.** Before production use of the AI reconciliation path, define one canonical order and add a real PostgreSQL concurrency/deadlock test. Do not silently assume SQLite tests prove PostgreSQL lock safety.

## 5. Cross-context lock-order risks

| ID | Context A | Context B | Current evidence | Risk / required closure |
|---|---|---|---|---|
| G180-F02 | Payment | ExternalOperation | Payment uses payment_user_locks; coordinator contract acquires payment scope before operation work | Concrete adapter must preserve payment-scope → operation → alias/audit order in one UoW |
| G180-F03 | Generation close | Payment cancellation | G170 proposes lifecycle/ExternalOperation coordination; current delete flow invokes Telegram cancellation then local sync without G34 durable close-step lock | No proven serialization between close fence and payment mutation |
| G180-F04 | Generation close | AI request | /ask checks consent before provider call; no generation lock or post-provider close check | Request may be in flight while revoke/close happens through another process |
| G180-F05 | Generation close | Reminder delivery | Due check and send are separate from deletion/revoke transaction | Potential send after close/revoke if concurrent process or delayed worker |
| G180-F06 | AI reconciliation | AI prepare | Opposite confirmation/request row order in PostgreSQL | Potential deadlock; canonical row order required |
| G180-F07 | Privacy/account deletion | Payment/AI/product writes | Deletion loops run their own transaction without shared close fence | A concurrent write may race deletion or recreate data after cleanup |
| G180-F08 | Product | Reminder/task schedule | Product and reminder Protocols define UoW contracts but no concrete common adapter | Transaction and lock composition unverified |
| G180-F09 | Payment | Refund/chain operations | Per-user payment lock exists, but external Telegram call necessarily occurs outside DB transaction | ExternalOperation durable invocation/evidence boundary must bridge the gap without holding DB locks across network I/O |

These are architectural concurrency risks, not observed incidents.

## 6. Canonical lock-order candidate for future implementation

The following is a candidate for a single documented order, not an approved source change and not yet proven against all callsites:

1. Acquire the generation/user close fence when the operation is user-data scoped.
2. Acquire payment_user_locks only for payment-domain work.
3. Lock exact domain rows in one deterministic order (payment intent/payment/subscription/chain as applicable).
4. Lock the ExternalOperation record.
5. Lock identity aliases.
6. Append audit/outbox records.
7. Commit once.

For AI reconciliation, use one order consistently across prepare/reconcile, e.g. request → confirmation → usage, or a separately justified common lock root. The final choice must be validated against every other AI mutation path and provider settlement path.

No network request may run while holding these database locks. The durable invocation marker must commit before Telegram/provider dispatch; outcome evidence and local finalization must be committed afterward in a separate transaction.

The generation-first candidate must be checked against the exact lock acquisition in every close/payment/product/reminder/AI path. It must not be adopted merely because it appears in a design document.

## 7. Required acceptance tests before adapter release

### 7.1 PostgreSQL concurrency

- PG-180-01: simultaneous AI reconciliation prepare and reconcile for the same request; no deadlock and exactly one valid terminal transition.
- PG-180-02: concurrent AI settlement and reconciliation for one request; one winner, no double decrement of reserve.
- PG-180-03: concurrent two-user requests sharing monthly global budget; budget never exceeded.
- PG-180-04: payment checkout claim versus payment activation for one user; no duplicate active entitlement.
- PG-180-05: refund reservation/finalization versus payment event reconciliation; exact charge and chain remain consistent.
- PG-180-06: account close versus payment auto-renew cancellation; no cleanup before external operation reaches a safe terminal/reconciled state.
- PG-180-07: account close versus AI response delivery; answer is not delivered after the durable close fence.
- PG-180-08: account close versus reminder send; no notification after close fence unless an already-started delivery is reconciled according to policy.
- PG-180-09: task completion/reschedule versus reminder advancement; no lost schedule transition.
- PG-180-10: adapter rollback after each lock acquisition; no partial audit/outbox/domain state.

### 7.2 SQLite/PostgreSQL parity

- SQ-180-01: same logical transitions and rowcount outcomes under BEGIN IMMEDIATE.
- SQ-180-02: SQLite foreign-key enforcement is explicitly enabled on every adapter connection.
- SQ-180-03: failed operations roll back without leaving partial rows.
- SQ-180-04: lock timeout/busy behavior is bounded and returned as safe retry/review outcomes.

### 7.3 Evidence required

Each concurrency test must record backend/version, transaction interleaving, expected lock order, observed SQLSTATE/error class, final rows, row counts and rollback result. Fake in-memory tests alone do not satisfy these gates.

## 8. Implementation blockers and permissions

Still missing:
- concrete shared TransactionManager and SQLite/PostgreSQL adapters;
- concrete GenerationRepository/ProductRepository/ExternalOperation repositories;
- migration/readiness ledger and persistent operation schema;
- approved G34 procedure/state/lock decisions;
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10 and O-113 decisions;
- trusted provider evidence verifier and durable invocation-attempt implementation;
- PostgreSQL concurrency and rollback evidence.

This document authorizes none of the above. Any source, test, schema, database or production work still requires the corresponding separate explicit approval.

## 9. Explicit non-actions

Documentation only. No source/tests changed; no compile or tests run; no SQL was executed; no database or Neon branch accessed; no Telegram/AI API called; no production, deployment, Actions, merge or PR workflow changed.

**Conclusion:** G180 identifies one concrete PostgreSQL AI reconciliation lock-order inversion and confirms that the current per-context transaction mechanisms do not yet form a proven global transaction/close-fence protocol. This is a release-critical input to P1 adapter work and G34 integration.
