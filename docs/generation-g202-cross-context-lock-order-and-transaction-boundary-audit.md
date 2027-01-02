# G202 — Cross-Context Lock-Order, Transaction-Boundary and Runtime-Serialization Audit

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only static audit; no runtime concurrency claims.  
**Source baseline:** `commercial_storage.py` `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`; `commercial.py` `7b5fdc0f84917926f5acb73321ba3a35fba60907`; `storage.py` `c09a051b452123071991cea517d53b124185d91b`; `main.py` `64856fc238d3542f00304d78e63886ea6d90741c`; `generation_repository.py` `65d1228e717fc8f022f6c6a636aa6e601a45f9fc`; `product_repository.py` `e920f15e05565db017fa421f4a31a6594662b4b2`; `reminder_repository.py` `f32e4bdf562262ff705390bd94c5e53ce21717ab`; `external_operation_repository.py` `867adee80fe546f68f925e91ed4a977c47937eb0`; `external_operation_coordinator.py` `faa62ff875b5e3e972dd9346408c81e161e06ba3`; `transaction_uow.py` `17bc1a32b33e597d9d50897866a68a82e83bed50`.  
**Related:** G157, G170, G175, G180–G184, G194–G201.  
**Scope:** static source review of lock acquisition order, transaction boundaries, cross-context serialization and worker behavior. No code, tests, schema, database or production changes.

## 1. Executive conclusion

The repository still has no implemented global transaction manager or shared per-user authorization fence. Payment code has a recurring `payment_user_locks → payment/intent/subscription/chain rows` pattern, and AI accounting has its own request/confirmation/usage locking. These local patterns do not compose into one cross-context lock order.

A concrete PostgreSQL lock-order inversion is visible between AI settlement/reconciliation and privacy revoke/account deletion: settlement locks `ai_requests` before `ai_usage`, while revoke/delete delete `ai_usage` before `ai_requests`; reconciliation additionally locks request then confirmation, while revoke/delete delete confirmation first. Concurrent transactions can form a deadlock cycle. This is a static risk, not an observed production deadlock.

Product, generation, reminder and ExternalOperation repository files remain interface contracts rather than concrete persistent adapters. The proposed `TransactionManager` is also only a Protocol. Therefore G194/G201 serialization rules are not yet enforceable in the live storage path.

## 2. Source-backed transaction and lock inventory

### 2.1 Connection lifecycle

`storage.py::get_db()` opens a SQLite or PostgreSQL connection, yields it and closes it in `finally`. It does not own a shared UoW, and it does not explicitly commit or rollback on context exit. Individual storage functions perform their own commits. The future transaction manager must define begin/commit/rollback/close semantics explicitly and must not nest these high-level connection-owning functions inside a new UoW. This carries forward G182.

### 2.2 Payment context

Recurring payment mutation paths use `payment_user_locks` as their serialization point. Inspected paths include invoice creation/checkout claim, subscription activation, confirmed payment-event finalization, subscription cancellation/auto-renew sync and refund reservation. PostgreSQL adds `FOR UPDATE` to the user lock row; SQLite relies on its write transaction/locking behavior and explicit commits.

One recovery path (`recover_confirmed_first_payment`) first reads its confirmation without a row lock, derives the user, acquires `payment_user_locks`, then locks and re-reads the confirmation before applying the recovery. The initial read is not authoritative; the post-user-lock reread is. The reviewed confirmation claim/release functions update the confirmation row without subsequently acquiring `payment_user_locks`, so this inspection did not establish a reverse confirmation→payment-user lock cycle.

Payment locks are local to payment code. They are not acquired by privacy revoke/account deletion, AI accounting, product writes or reminder delivery.

### 2.3 AI accounting context

Current durable AI row-lock sequences:
- `begin_ai_request()`: PostgreSQL period-scoped advisory transaction lock → read aggregate/user usage → update/upsert `ai_usage` → insert new `ai_requests`; SQLite starts `BEGIN IMMEDIATE` → same logical writes.
- `_finish_ai_request()`: lock exact `ai_requests` row (`FOR UPDATE` in PostgreSQL; `BEGIN IMMEDIATE` in SQLite) → update `ai_usage` → conditional terminal update to `ai_requests` → commit.
- `prepare_ai_request_reconciliation()`: lock `ai_requests` → read/upsert confirmation; SQLite uses `BEGIN IMMEDIATE`.
- `claim_ai_request_reconciliation()`: conditional update of confirmation row only; it does not then acquire request/usage rows.
- `reconcile_ai_request()`: PostgreSQL locks `ai_requests → ai_request_reconciliation_confirmations → ai_usage`; SQLite uses `BEGIN IMMEDIATE` and reads confirmation then request before updating usage.

G198's finding that the principal AI request/settlement/reconciliation paths do not show another reverse row-lock sequence remains valid for those paths. It did not include the revoke/delete deletion sequence now compared here.

### 2.4 Consent and lifecycle deletion context

`revoke_privacy_consent()` and `delete_account_data()` both delete AI reconciliation confirmation rows first, then delete `ai_usage`, then delete `ai_requests`, all in one transaction. Neither acquires `payment_user_locks` or a shared user authorization/generation fence.

`revoke_ai_consent()` deletes the AI-consent row in its own transaction. `begin_ai_request()` does not acquire a shared consent/revoke fence as part of the same transaction. This preserves the G192/G200 race finding.

`delete_account_data()` updates subscription rows to cancelled after deleting product/AI data, but it does not acquire `payment_user_locks`. In contrast, subscription activation and cancellation/sync functions do acquire that lock. This leaves account deletion and payment-side state transitions without one shared serialization point.

### 2.5 Product and generation contexts

`generation_repository.py` defines `GenerationRepository`/`GenerationUnitOfWork` Protocols. `product_repository.py` defines generation-bound Product/Plan/Expense/Reminder UoW Protocols and explicitly describes itself as unused by current bot runtime. The inspected files contain no concrete SQLite/PostgreSQL adapter or live shared transaction manager.

### 2.6 ExternalOperation and TransactionManager

`external_operation_repository.py` defines repository/UoW Protocols; `external_operation_coordinator.py` calls an injected repository's `unit_of_work()`. `transaction_uow.py` defines purpose-bound Payment/ExternalOperation and read-only readiness Protocols plus a `TransactionManager` Protocol. These are contracts only; no concrete persistent adapter or cross-context connection composition is present in the inspected source baseline.

### 2.7 Reminder worker

`reminder_worker()` runs as a separate asyncio task alongside Telegram polling. It fetches due reminders, then separately checks privacy consent, subscription and due state, then sends Telegram messages and advances reminder schedules. These checks and the send are not protected by a shared user fence or durable delivery lease in the live path. A revoke/disable can commit after the check but before `send_message()`.

For ordinary user reminders, the worker advances the schedule after either send success or exception. For task reminders, it advances after a send attempt even when the result is ambiguous, but leaves storage/eligibility failures retryable. This is an at-most-one-attempt/backoff behavior, not a durable UNKNOWN/reconciliation receipt. G174's concern remains open.

`main.py` runs polling with `handle_as_tasks=False`, serializing inbound update handlers in that polling loop, but starts the reminder worker as a separate task. This does not serialize worker delivery against inbound revoke/disable commands, nor does it provide cross-process coordination if more than one process is ever run.

## 3. Findings

### G202-F01 — AI settlement/reconciliation versus revoke/delete has a PostgreSQL lock-order inversion

**Severity:** HIGH — potential deadlock under concurrent transactions.

Settlement order is `ai_requests → ai_usage`. Reconciliation order is `ai_requests → ai_request_reconciliation_confirmations → ai_usage`. Privacy revoke and account deletion delete `ai_request_reconciliation_confirmations → ai_usage → ai_requests`.

Possible cycle for settlement versus deletion:
1. Transaction A locks the request row in `_finish_ai_request()`.
2. Transaction B deletes and locks the user's `ai_usage` row.
3. A attempts to update that usage row and waits for B.
4. B proceeds to delete `ai_requests` and waits for A's request-row lock.

Possible cycle for reconciliation versus deletion:
1. Reconciliation locks request, then waits for/locks confirmation.
2. Revoke/delete locks confirmation first, then proceeds toward usage and request.
3. Each transaction can wait for a row held by the other.

This is a source-derived lock cycle, not evidence that PostgreSQL has observed or logged a deadlock. SQLite's `BEGIN IMMEDIATE` serializes writers differently and does not prove PostgreSQL safety.

**Required remediation design:** establish one lock order for AI settlement, reconciliation, revoke and delete; use one exact transaction boundary; make the close fence win/lose deterministically; preserve required in-flight evidence separately from product-data deletion. Do not merely reorder one DELETE statement without reviewing all callers and FK behavior.

### G202-F02 — Account deletion is not serialized with payment entitlement mutation

**Severity:** HIGH.

`delete_account_data()` updates subscriptions without acquiring `payment_user_locks`, while activation, cancellation and auto-renew synchronization acquire that lock. A payment event or recovery operation can therefore race with account deletion. The current Telegram cancellation-first handler reduces one user-facing risk but does not provide a database-level fence against delayed payment events or another process.

**Required remediation design:** account-close authorization must serialize with payment mutations using the approved lifecycle/payment handoff. Preserve PAYMENT ExternalOperation identity invariants and exact charge matching. Do not let a close transaction grant, renew or silently rewrite entitlement.

### G202-F03 — Privacy revoke and AI reservation/dispatch have no common serialization fence

**Severity:** HIGH; carries forward G192/G194/G200.

AI consent deletion, privacy revoke, AI reservation and provider dispatch are separate transactions. No shared user authorization generation/CAS check is visible in the inspected runtime path. An earlier consent read is not a durable authorization for a later reservation or provider call.

**Required remediation design:** implement the G201 fence across consent mutation, reservation and a durable pre-invocation marker. No provider I/O inside a transaction. Preserve potentially billable evidence after invocation.

### G202-F04 — Reminder send can race with revoke/disable and lacks durable delivery outcome

**Severity:** HIGH for privacy correctness; MEDIUM for duplicate/lost reminders.

The worker checks consent/subscription/due state, then performs Telegram I/O without a lease/fence transaction that is shared with revoke/disable. A revoke may win after the check yet before send. A timeout may mean Telegram accepted the message even though the worker logs an exception and advances the schedule. The pure `ReminderQueueRepository` contract describes lease/fence/UNKNOWN behavior, but the live worker does not use it.

**Required remediation design:** use a durable occurrence identity, lease, short-lived delivery authorization under the user fence, explicit UNKNOWN on ambiguous Telegram result, and a policy for confirmed-unsent retries. Do not hold DB locks across Telegram I/O.

### G202-F05 — Proposed cross-context transaction contracts have no concrete adapters

**Severity:** BLOCKER for claiming G194/G201 implemented.

Generation, Product, ReminderQueue, ExternalOperation and TransactionManager surfaces inspected are Protocols. The live runtime still uses legacy storage functions that each open and commit their own connection. Therefore there is no single connection capable of atomically composing user fence + AI accounting + lifecycle step or payment + ExternalOperation.

**Required remediation design:** implement adapters only after owner/legal/schema gates and a proven lock-order graph. A new UoW must use connection-accepting low-level methods; it must not call legacy high-level functions that open/commit independently.

### G202-F06 — Connection context does not define explicit rollback semantics

**Severity:** MEDIUM; carries forward G182.

`get_db()` closes the connection in `finally`, while commit/rollback are delegated to each storage function. The context manager itself does not explicitly rollback on exception/early return. Driver close behavior may discard uncommitted work, but the application contract is implicit and backend-specific.

**Required remediation design:** a concrete TransactionManager must explicitly begin, commit once, rollback on any exception or incomplete exit, and close. Tests must verify rollback parity for SQLite and PostgreSQL.

### G202-F07 — No globally proven lock order exists across user, lifecycle, payment, AI, product and reminder resources

**Severity:** BLOCKER for cross-context implementation.

G194 explicitly left the global order unresolved. This audit confirms separate local orders and missing adapters; it does not claim a complete graph can be safely ordered from current code alone. In particular, future user-fence/generation rows cannot be inserted casually before or after payment locks without re-auditing every transaction path.

## 4. Current lock-order matrix

| Context/path | Observed acquisition order | Cross-context status |
|---|---|---|
| Payment mutation | `payment_user_locks → payment/intent/subscription/chain rows` | Local convention only; close/delete does not join it |
| AI begin | PostgreSQL period advisory lock → usage aggregate/row → new request insert | No shared user/consent fence |
| AI finish | request row → usage row | Reversed by revoke/delete sequence |
| AI prepare/reconcile | request → confirmation → usage | Reversed by revoke/delete sequence |
| AI revoke/delete | confirmation delete → usage delete → request delete | Potential deadlock with finish/reconcile |
| Generation/Product | Protocol-defined context/UoW only | No concrete runtime adapter in inspected files |
| Reminder delivery | read due → read consent/subscription → read due again → Telegram send → advance | No shared delivery lease/fence in runtime worker |
| ExternalOperation | injected repository UoW contract | No concrete persistent adapter in inspected files |

Do not publish a single total lock order until all concrete adapters and SQL callsites are mapped. A conceptual order is not a verified runtime invariant.

## 5. Required next engineering sequence

1. Resolve G202-F01 with a full transaction-level AI/revoke/delete lock graph, including confirmation rows and any future FK constraints.
2. Define the shared user authorization/close fence and its relationship to `payment_user_locks`; decide whether one row or a strictly ordered pair is required.
3. Map every payment path, including delayed successful-payment events, manual recovery, cancellation and refund, to the close fence without changing canonical PAYMENT operation identity.
4. Define reminder occurrence lease and authorization semantics; integrate revoke/disable with the same fence.
5. Implement one concrete transaction manager and backend adapters with explicit rollback; avoid nested legacy storage functions.
6. Only then author concurrency and failure-injection tests for independent PostgreSQL connections and SQLite parity.
7. Obtain separate approval for every source, test, schema, DB and runtime work package; current broad continuation does not authorize them.

## 6. Acceptance matrix

- G202-A01: concurrent `_finish_ai_request()` and privacy revoke cannot deadlock; one deterministic outcome and no lost accounting evidence.
- G202-A02: concurrent `reconcile_ai_request()` and account deletion cannot deadlock or orphan confirmation state.
- G202-A03: concurrent payment activation/recovery and account close serialize; no entitlement is granted after close wins.
- G202-A04: privacy revoke and AI reservation/dispatch produce a deterministic fence winner.
- G202-A05: a stale AI worker cannot settle or deliver after a newer close/revoke generation unless an approved accounting-only completion is allowed.
- G202-A06: reminder revoke/disable winning before delivery authorization prevents Telegram send.
- G202-A07: ambiguous reminder send becomes UNKNOWN and is not blindly resent.
- G202-A08: confirmed-unsent reminder can be retried under a fresh lease only.
- G202-A09: all cross-context UoWs use one connection and one commit/rollback boundary.
- G202-A10: any exception or early exit rolls back on SQLite and PostgreSQL.
- G202-A11: stale leases/fencing tokens cannot commit state after a newer worker claims the operation.
- G202-A12: PostgreSQL independent-connection stress tests show no lock-order cycle across all mapped paths.
- G202-A13: SQLite concurrency tests prove write serialization and equivalent state transitions.
- G202-A14: no network call is performed while a DB transaction or row lock is held.
- G202-A15: all live product/generation/reminder/ExternalOperation callers use concrete adapters before G194/G201 are declared implemented.

## 7. Decisions and boundaries

Still open: G34-O1..O5, D-01/D-02/D-04/D-05/D-08/D-09/D-10, O-113-01..10, AI quota semantics, provider usage evidence, answer retention/delivery policy and exact reminder delivery policy. Previously approved G148 Option A, O150-01..08, D-03 Model C direction, A2 and B3 remain unchanged.

No retention duration is invented. No source or test change is authorized by this audit. No test/compile, Neon/DB, Telegram/provider API, Actions, production, deployment, merge or PR workflow was run.

**Conclusion:** G202 found one concrete potential PostgreSQL deadlock cycle and multiple missing cross-context serialization boundaries. The safest next step is to design and owner-approve the narrow lock-order remediation and fence integration before any implementation.