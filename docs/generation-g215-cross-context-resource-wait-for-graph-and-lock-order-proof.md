# G215 — Cross-context resource wait-for graph and lock-order proof

**Status:** documentation-only static audit; global lock order is NOT proven  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Baseline:** exact current branch files listed below.  
**No source, test, schema, migration, database, provider, Telegram, compile, Actions, production, deployment, merge or PR workflow changes were made.

## 1. Reviewed baseline

| File | Blob SHA |
|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` |

This is a static source review. It does not establish a live PostgreSQL deadlock, nor does absence of a discovered cycle prove concurrency safety.

## 2. Executive result

**No single global lock order can be proven from the current runtime.** The inspected runtime contains several independently implemented transaction/locking families, while the shared TransactionManager and domain repositories are Protocol contracts rather than concrete runtime adapters.

The highest-priority confirmed structural risks are:

1. **AI settlement/reconciliation versus privacy revoke/account deletion:** AI settlement locks request then usage; deletion removes reconciliation rows, usage, then requests. PostgreSQL can form a request/usage wait cycle.
2. **Payment activation/cancellation versus account deletion:** payment mutation uses `payment_user_locks`; `delete_account_data()` updates subscriptions without acquiring that mutex.
3. **Consent/revoke versus AI dispatch and delivery:** no common durable authorization fence is acquired by both sides; a prior consent check is not serialized with later provider dispatch or Telegram answer delivery.
4. **Reminder worker versus revoke/close:** the worker checks consent/subscription and then sends/advances in separate operations; it is a separate asyncio task and is not serialized by polling's `handle_as_tasks=False`.
5. **Future ExternalOperation/G34 composition:** contracts exist, but no concrete shared transaction adapter exists to prove their lock order or atomic handoff.

These are design and race risks from source structure. They are not claims that a race or deadlock has been observed in production.

## 3. Resource inventory

| Resource | Current serialization mechanism | Main users | Current limitation |
|---|---|---|---|
| AI period budget | PostgreSQL transaction advisory lock keyed by period; SQLite `BEGIN IMMEDIATE` | `begin_ai_request()` | Does not serialize with revoke/delete or all later AI transitions |
| AI request row | PostgreSQL `SELECT ... FOR UPDATE`; SQLite write transaction | finish/reconcile | Separate from consent and lifecycle fence |
| AI reconciliation confirmation | PostgreSQL row lock in reconcile; confirmation-only claim | admin reconciliation | Deletion removes confirmation rows before request/usage |
| AI usage aggregate | PostgreSQL row lock in reconcile; updates in finish | reserve/finish/reconcile | User-owned aggregate also backs global totals |
| Payment user mutex | `payment_user_locks` insert-if-absent then PostgreSQL `FOR UPDATE`; SQLite transaction | activation, cancellation and auto-renew sync families | Not acquired by account deletion |
| Payment/intent/subscription/chain rows | Local SQL reads/updates within payment functions | checkout, activation, cancellation, refund/recovery | No shared UoW with G34 or AI |
| User authorization / consent | No common durable fence in inspected runtime | privacy revoke, AI revoke, /ask, reminders | Checks are not one linearizable authorization boundary |
| Reminder occurrence | Legacy due-check and schedule-advance functions | reminder worker | Reminder repository Protocol is not wired to worker |
| Product/generation context | Repository Protocol contracts | plan/product flows | No concrete shared runtime UoW in inspected files |
| ExternalOperation record/lease/audit | Repository/coordinator Protocol contracts | planned provider-effect workflows | No concrete SQLite/PostgreSQL adapter |
| G34 lifecycle close | Design/protocol only | revoke/delete lifecycle target | No durable lifecycle step ledger wired into these handlers |
| Telegram/provider network call | Outside local DB transactions in current reviewed flows | payment cancellation, AI, reminder send | Result may be ambiguous; needs durable before/after state |

## 4. Current lock/transaction paths

### 4.1 AI reservation

`commercial_storage.py::begin_ai_request()`:
1. Opens `get_db()`.
2. PostgreSQL: obtains transaction advisory lock for `antibednost-ai-reservations:{period}`; SQLite: `BEGIN IMMEDIATE`.
3. Reads global sums from `ai_usage`.
4. Reads the user's usage row.
5. Updates/upserts `ai_usage`.
6. Inserts `ai_requests`.
7. Commits.

This path does not lock a user authorization/consent row and does not create a durable provider-invocation marker.

### 4.2 AI settlement

`_finish_ai_request()`:
1. PostgreSQL: locks `ai_requests` row.
2. SQLite: starts `BEGIN IMMEDIATE`, then reads request.
3. Updates `ai_usage`.
4. Conditionally updates request status.
5. Commits.

The request-before-usage order is explicit for PostgreSQL.

### 4.3 AI reconciliation

`reconcile_ai_request()` after the G181 correction:
1. PostgreSQL locks `ai_requests`.
2. Locks `ai_request_reconciliation_confirmations`.
3. Locks `ai_usage`.
4. Updates usage, request, then confirmation status.
5. Commits.

The G181 correction aligns this path with request-before-confirmation-before-usage. SQLite uses `BEGIN IMMEDIATE` and reads confirmation then request; the database-wide writer lock changes the concurrency model, so PostgreSQL row-lock ordering must not be mechanically copied as an assumption about SQLite.

### 4.4 Privacy revoke and account deletion

`revoke_privacy_consent()` and `delete_account_data()`:
1. Open a database connection.
2. Delete reconciliation confirmation rows selected through the user's AI requests.
3. Delete a list of user-owned tables including `ai_usage` and `ai_requests`.
4. Account deletion additionally updates subscriptions to cancelled/auto-renew off.
5. Commit.

The deletion functions do not acquire the AI request/usage lock sequence and do not acquire `payment_user_locks`.

### 4.5 Payment mutation

`activate_subscription()` and related payment mutation functions use:
1. Insert the user's `payment_user_locks` row if absent.
2. Select that row; PostgreSQL appends `FOR UPDATE`.
3. Read/write payment, intent, subscription and chain rows.
4. Commit.

This provides a useful local payment serialization point. It is not a global authorization fence and is not shared with `delete_account_data()`.

### 4.6 AI and Telegram delivery

The `/ask` flow checks privacy consent, subscription and AI consent, reserves the request, calls the provider, settles the request and then sends the Telegram answer. There is no common lock/fence spanning the consent check, provider dispatch authorization and answer delivery. Network I/O is outside the database transaction, which is correct, but the missing durable invocation and delivery states leave race/recovery gaps.

### 4.7 Reminder worker

`main.py` starts polling and `reminder_worker()` as separate asyncio tasks. Polling uses `handle_as_tasks=False`, but that setting does not serialize the independent reminder task with handlers.

The reminder worker reads due reminders, checks privacy consent/subscription/due state, sends Telegram messages, then advances the reminder schedule. The legacy path may advance after a failed/ambiguous send to avoid tight duplicate loops; this is not a durable per-occurrence delivery receipt or UNKNOWN reconciliation protocol.

## 5. Wait-for graph

Legend:
- `A → B`: a transaction/path can hold or acquire A before requesting B.
- `[risk]`: a plausible cycle/race inferred from code ordering, not a live-observed deadlock.
- `[missing edge]`: no common serialization resource is currently acquired.

### 5.1 AI settlement versus deletion

```text
AI settlement:
  ai_requests row  ─────waits for─────> ai_usage row

Privacy revoke / account delete:
  ai_usage row     ─────may wait for──> ai_requests row (delete/update conflict)

Potential cycle:
  AI holds request, waits usage
  DELETE holds/changes usage, waits request
```

This is the G202-F01 risk. The source does not prove a live deadlock, but the lock acquisition order is inconsistent. A safe correction must align all AI mutation/deletion paths under one proven order and preserve unresolved provider evidence; merely swapping DELETE statement order is insufficient if FK/index/other writer paths add hidden locks.

### 5.2 Payment activation versus account deletion

```text
Payment mutation:
  payment_user_locks → payment/intent/subscription/chain rows

Account deletion:
  delete user data → UPDATE subscriptions
  (does not acquire payment_user_locks)
```

There is no shared mutex. A delayed successful payment, recovery or cancellation may race the account-delete subscription update. The user authorization/close fence must precede the payment mutex in the eventual design, with explicit handling of a payment event that arrives after close has won. The existing payment mutex must not be bypassed by the deletion path.

### 5.3 Consent/revoke versus AI dispatch

```text
/ask:
  read privacy consent → read subscription → read AI consent
  → reserve request → provider call

/ai_revoke:
  delete AI consent

/privacy revoke or account delete:
  delete consent and AI request/usage rows
```

There is no common lock or version comparison across these paths. A revoke can occur after the check but before the provider call or answer send. A future authorization fence must define a linearization point and generation token; the provider call remains outside the transaction.

### 5.4 Reminder delivery versus revoke/close

```text
reminder worker:
  read due occurrence → check consent/subscription → Telegram send → advance schedule

revoke/close:
  delete/disable consent and reminder data
```

No common fence/lease serializes the authorization check with send. The send may already have started when revoke/close commits. A durable occurrence lease plus fence authorization is required; ambiguous send must become UNKNOWN rather than silently treated as delivered or blindly repeated.

### 5.5 G34 and ExternalOperation

The interfaces support purpose-scoped UoWs and ExternalOperation coordination, but there is no concrete runtime adapter in the inspected source. Therefore the proposed order (authorization fence → lifecycle row if required → one domain mutex → domain rows → audit/outbox) is not yet demonstrated by implementation. The Payment UoW's existing contract says it must not acquire a generation lock; G34 handoff must be composed as explicit phases/transactions, not by hidden nested locks.

## 6. Required global order — candidate, not approved proof

The G203 candidate remains:

1. **UserAuthorizationFence** — first lock/CAS for user-authorized work.
2. **G34 lifecycle row** — only when the operation participates in close/revoke procedure.
3. **One domain serialization resource** — exactly one of payment mutex, AI request/usage serialization, product context lock, reminder occurrence lease, or ExternalOperation operation lease as appropriate.
4. **Domain rows in a documented local order**:
   - AI: request → reconciliation confirmation → usage;
   - Payment: payment mutex → intent/payment/subscription/chain rows (exact sub-order still needs full proof);
   - Reminder: occurrence lease/receipt → settings/task rows (to be specified);
   - ExternalOperation: operation → identity aliases → audit/outbox, with exact adapter row order specified;
   - Product: generation/context → product rows, subject to G34 close handoff.
5. **Audit/outbox rows**, in one documented order.

Rules:
- Never acquire the user fence after a domain lock.
- Never call Telegram/provider/network while a DB transaction or row lock is held.
- Do not hold payment mutex while calling Telegram.
- Do not nest legacy functions that open/commit their own connections inside a new UoW.
- A transaction may not acquire two independent domain serialization resources unless a separately reviewed cross-domain protocol specifies the exact order and proves no reverse path.
- If cross-domain coordination is needed, use durable phase boundaries and explicit handoff records rather than nested long transactions.
- CAS, fencing token and affected-row count are required for every leased transition.

## 7. Missing proof obligations

| ID | Proof obligation | Evidence required before implementation freeze |
|---|---|---|
| G215-P01 | Complete SQL/resource wait-for graph | All SQL statements, FK cascades, unique-index conflicts, advisory locks and transaction boundaries for every writer |
| G215-P02 | AI/deletion consistent order | Same request → confirmation → usage order across settle, reconcile, revoke, delete and cleanup; in-flight evidence preserved |
| G215-P03 | Payment/close serialization | All payment writers and account-close path acquire authorization fence then payment mutex; delayed payment-after-close policy |
| G215-P04 | Consent/dispatch linearization | Fence version checked at reservation and durable invocation marker; stale generation rejected |
| G215-P05 | Reminder send serialization | Per-occurrence lease/fence, Telegram outside transaction, durable sent/unknown receipt and revoke semantics |
| G215-P06 | Product/G34 close ordering | Concrete product/lifecycle adapters and close-step atomicity; no hidden generation lock in Payment UoW |
| G215-P07 | ExternalOperation composition | Concrete adapters; alias/audit/outbox order; claim/expiry/reconcile fencing |
| G215-P08 | SQLite parity | Explicit BEGIN/rollback/foreign-key/unique constraint semantics and deterministic concurrency tests |
| G215-P09 | PostgreSQL proof | Two-session race tests, deadlock detection evidence, lock-timeout tests and crash injection |
| G215-P10 | Runtime topology | Confirm one process/worker or define cross-process locking; in-memory FSM and worker topology cannot be assumed globally serial |

## 8. Implementation dependency order

1. **W0 — close proof inventory:** complete all caller/SQL/FK/unique/advisory lock paths and identify runtime process topology.
2. **W1 — authorization fence:** select persistence placement and exact transaction semantics; user has approved the architecture direction, not a concrete table/API/source patch.
3. **W2 — concrete TransactionManager and adapters:** one connection per UoW, explicit begin/commit/rollback, no nested commit helpers; do not implement before W0 lock proof.
4. **W3 — AI settlement/deletion:** align row order and preserve minimum unresolved evidence.
5. **W4 — payment/close:** fence before payment mutex, preserve delayed payment as review/evidence after close.
6. **W5 — AI dispatch and delivery:** invocation marker, provider call outside transaction, separate delivery receipt.
7. **W6 — reminder queue integration:** replace legacy check-send-advance with occurrence lease/fencing/receipt.
8. **W7 — product/G34/ExternalOperation adapters and handoff:** integrate only after cross-context order is proven.
9. **W8 — migrations and parity tests:** SQLite/PostgreSQL race and crash tests, with explicit DB identity and backup approvals.

This order preserves payment integrity and does not defer product, AI or reminders from the agreed product scope; it sequences their implementation behind the shared safety foundation.

## 9. Acceptance criteria for a future approved implementation

- No reverse lock edge exists among any two paths that can run concurrently.
- Every user-scoped mutation that can race revoke/close participates in the same authorization-fence protocol.
- AI settlement, reconciliation and deletion use one lock order and cannot erase unresolved billable evidence.
- Account deletion and payment activation/cancellation/recovery serialize on the same per-user payment mutex after the authorization fence.
- Telegram/provider calls occur only after a committed invocation/claim marker and outside transactions.
- Reminder sends have durable occurrence identity, lease/fencing, and explicit UNKNOWN state.
- G34 cannot complete cleanup while a required operation handoff is unresolved.
- All conditional updates verify exact rowcount and fencing/version token.
- SQLite and PostgreSQL pass the same logical race matrix, including crash at every durable boundary.
- No Protocol-only contract is counted as a runtime capability; concrete adapters and wiring are proven.

## 10. Decision and permission status

Already approved at architecture level:
- G148 Option A: one generic ExternalOperation mechanism, no second payment-only journal.
- O150-01..08.
- O203-01..06 broad architectural decisions, subject to the unresolved detailed quota policy under O203-06.

Still open:
- Detailed O203-06 quota semantics and period.
- G34-O1..O5, D-01/D-02/D-04/D-05/D-08/D-09/D-10, O-113-01..10.
- Concrete authorization-fence placement/API and final lock-order proof.
- AI provider evidence/pricing, payload/consent alignment, reminder and delivery retention.

This document authorizes no implementation. Each source, test-authoring, test-execution, schema/migration, database, provider/Telegram, Actions, production, deployment, merge or PR workflow scope still requires its own explicit permission.
