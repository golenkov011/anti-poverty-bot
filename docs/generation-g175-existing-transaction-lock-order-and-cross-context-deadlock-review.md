# G175 — existing transaction lock order and cross-context deadlock review

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only static review; no implementation or DB action authorized.

## 1. Scope

Inspected:
- `storage.py::get_db` and SQLite migration transaction entry;
- payment lock patterns and exact subscription sync in `commercial_storage.py`;
- generation UoW Protocol in `generation_repository.py`;
- product UoW Protocol in `product_repository.py`;
- reminder delivery Protocol in `reminder_repository.py`;
- AI request lifecycle callsites in `commercial.py`.

No database connections, SQL writes, lock experiments, concurrency tests or runtime actions were performed.

## 2. Existing transaction primitives

### Connection lifecycle

`storage.py::get_db`:
- opens one SQLite or PostgreSQL connection;
- yields the connection;
- closes it in finally;
- does not provide a shared application UoW abstraction;
- existing storage functions commonly own their own commit/rollback behavior.

The inspected SQLite money-schema migration explicitly uses BEGIN IMMEDIATE. This is a migration-specific serialization primitive, not a general cross-context transaction manager.

### Payment user lock

Many payment storage functions in `commercial_storage.py` follow the same local pattern:
1. insert `payment_user_locks(user_id)` if absent;
2. select exact user lock row;
3. append FOR UPDATE on PostgreSQL;
4. read/revalidate and mutate payment/intent/subscription/chain records;
5. commit within that storage function.

The exact subscription cancellation function follows this payment lock pattern, then checks the chain, updates subscription and optionally chain, and commits.

This is a useful per-user payment serialization mechanism. It is not a shared lock-order contract with generation lifecycle or product data.

### Other local lock families

AI request/reconciliation functions contain request-level FOR UPDATE patterns in PostgreSQL and BEGIN IMMEDIATE in SQLite paths. They are separate from the payment_user_locks protocol.

The inspected generation/product/reminder repositories are Protocols; no concrete implementation was found in the inspected root source inventory. Therefore their real lock acquisition order cannot yet be established from source.

## 3. Cross-context lock-order conclusion

G170 proposed a candidate order beginning with payment_user_locks for transactions touching payment, followed by lifecycle generation fence and exact payment/operation/step rows.

G175 cannot certify that order as globally deadlock-safe because:
- no concrete generation repository adapter is present;
- no concrete product adapter is present;
- no lifecycle step repository/worker is present;
- no shared TransactionManager composes payment + generation + ExternalOperation;
- the live AI and reminder paths use separate legacy storage calls and do not participate in a common generation fence.

Thus the G170 ordering remains a design hypothesis, not a verified lock order.

## 4. Potential deadlock pattern to prevent

A future implementation must not allow:
- path A: acquire generation fence, then payment_user_locks;
- path B: acquire payment_user_locks, then generation fence.

On PostgreSQL this can produce a cycle if both transactions touch the same user/generation/payment rows. SQLite's BEGIN IMMEDIATE may serialize writes more coarsely, but that does not make inconsistent acquisition order an acceptable cross-backend contract.

Likewise, avoid one transaction locking payment_user_locks then request/reconciliation rows while another path locks request/reconciliation rows then payment_user_locks, unless the code proves those resources are never jointly acquired.

## 5. Required lock inventory before any adapter implementation

Before approving concrete UoW/adapters, produce a machine-checkable matrix containing:
- each transaction entry point and read/write purpose;
- first lock acquired;
- all subsequently locked rows/tables in order;
- whether lock is row-level, advisory, transaction-wide or implicit;
- whether any helper opens a second connection or commits independently;
- exact user/generation/payment identities;
- rollback behavior and rowcount/CAS predicates;
- SQLite equivalent and PostgreSQL equivalent.

The matrix must include:
- payment_user_locks;
- generation row/close fence;
- product generation owner rows;
- ExternalOperation row and aliases;
- lifecycle operation and step rows;
- AI request/reservation/reconciliation rows;
- reminder occurrence/lease rows;
- deletion ledger/outbox and notification outbox.

## 6. Candidate rules for future shared UoW

These are design constraints, not approved implementation choices:
1. One connection and one transaction for each atomic local cross-context transition.
2. No nested get_db() calls or high-level storage functions that commit independently inside a shared UoW.
3. No network I/O while any DB transaction is open.
4. Define one total lock order for all rows that can be co-acquired; document exceptions only when disjointness is enforced.
5. Payment lock acquisition must remain stable for all payment mutations.
6. Generation close/revoke must serialize against product write and external delivery authorization.
7. ExternalOperation fencing and lifecycle step CAS must be validated in the same local finalization transaction where the contexts transition together.
8. Deadlock retry, if used, may retry only a wholly rolled-back local transaction before any provider side effect; never repeat Telegram dispatch.
9. SQLite and PostgreSQL must have equivalent observable state transitions, even if locking primitives differ.
10. No readiness check may mutate schema or acquire a write lock.

## 7. Immediate implementation implications

- Do not implement the G170 global lock order as code yet.
- First define the complete cross-context resource matrix and resolve G34/O-113/D-01/D-02/D-04/D-09/D-10 where they affect the transaction design.
- Then design one TransactionManager that composes Payment, ExternalOperation and Lifecycle capabilities without exposing unrelated product/AI/reminder mutators to payment operations.
- Add deterministic lock-order tests and PostgreSQL concurrency/failure injection only after a named disposable DB and exact test permission are approved.

## 8. Current readiness

- Payment per-user lock: implemented in existing payment storage functions.
- General connection wrapper: implemented, but no shared UoW/transaction manager.
- Generation/Product/Reminder UoW: Protocols only in inspected modules.
- Global cross-context lock order: NOT VERIFIED.
- PostgreSQL deadlock/concurrency parity: NOT VERIFIED in this audit.
- Production/payment readiness: NOT ESTABLISHED.

No source/test/schema/DB/Telegram/compile/Actions/production/deployment/merge/PR workflow changes were made.
