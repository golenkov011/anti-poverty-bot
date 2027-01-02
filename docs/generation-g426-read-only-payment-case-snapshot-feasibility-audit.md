# G426 — read-only payment case snapshot feasibility audit

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: f4be757479d379c61c5d803f20515532933735a5
Scope: source-only architecture audit and implementation boundary. No application source, tests, SQL/DDL, database or runtime changes.

## 1. Decision

A consolidated payment case can be built without new database tables, but it cannot safely be implemented by composing the existing public UoWs and legacy storage helpers as they stand.

The smallest sound route is one new purpose-bound, read-only payment-review snapshot capability backed by one connection and one read-only transaction. Reuse existing tables and the canonical entitlement verifier. Do not reuse the write-capable USER_DATA or payment UoWs, and do not assemble the dossier from independent legacy getters.

## 2. What exists today

### Transaction manager and sessions

- `DefaultTransactionManager._unit_of_work(read_only=True, ...)` already supports one session, one read-only transaction and a single consistent transaction scope.
- `readiness_unit_of_work()` is the only current read-only UoW. It exposes only schema/migration readiness metadata through `ReadinessQueryCapability`; it cannot read payment, subscription, review or user-fence records.
- `USER_DATA` is explicitly a write transaction. Its capabilities are consent-fenced user data operations, not payment case records.
- Payment, refund, cancellation, inbox and user-data UoWs are write-only by contract.
- Both SQLite and PostgreSQL session classes can begin a read-only transaction, but their capability builders currently expose no payment-review read-only capability.

### Existing SQLite fence and payment capabilities

- `SQLiteAuthorizationFenceCapability.lock_authorization_fence(user_id)` requires an active transaction, reads the exact fence and records the fence-first order in the shared lock-order object.
- The method name says "lock", but the SQLite implementation itself does not issue a row-level lock. Existing write UoWs use `BEGIN IMMEDIATE`, which serializes SQLite writers; a read-only transaction uses `BEGIN` and must rely on its consistent read snapshot.
- The existing payment capability is accepted only in write-capable payment purposes. It cannot be obtained from a read-only session.
- The SQLite user-data capabilities similarly require their existing write UoW and do not provide a payment dossier.

### Legacy storage

- `list_confirmed_payment_reviews`, `get_payment_by_charge_id`, `get_telegram_payment_event`, and `list_telegram_subscription_chains` each open their own `get_db()` context.
- Calling these helpers sequentially would read from different connections and potentially different database snapshots. It is not a valid consistent case dossier.
- Existing refund/cancellation operation repositories are scoped to their write UoWs; no read-only case projection is exposed.
- The canonical `verify_existing_paid_entitlement` is a read-only query function parameterized by an execute callback. It can be reused inside the new snapshot connection; its logic must not be copied into the handler.

## 3. Minimal design that fits the existing architecture

Add a distinct read-only purpose, e.g. `PAYMENT_REVIEW_READ`, rather than widening `READINESS` or misusing a write purpose.

Add one narrow immutable result contract, e.g. `PaymentReviewCaseSnapshot`, and one capability protocol with a single operation to read one exact charge case. It should return bounded typed sections for:
- inbox event and review row;
- payment and matching invoice intent;
- subscription and all matching chain candidates;
- exact refund and same-chain cancellation ExternalOperation records;
- canonical existing-entitlement evidence result;
- snapshot/read completeness and conflict reasons.

The capability must not expose generic SQL execution or mutation methods.

Composition requirements:
1. Validate the exact charge ID and admin identity before accessing the case.
2. Open one read-only transaction.
3. Identify the owner with a minimal lookup inside that same transaction.
4. Read the Authorization Fence first, then all payment/review/subscription/chain/operation evidence using the same private connection and transaction.
5. If the fence is missing, blocked, or cannot be read, return a safe blocked/unknown case outcome; do not fall back to legacy getters.
6. Reuse `verify_existing_paid_entitlement` with an execute callback bound to this same connection. A VERIFIED result means only that the existing entitlement proof is present; it is not permission to create or extend access.
7. Close the transaction without writes. The session's read-only mode must be enforced by SQLite `PRAGMA query_only=ON` and `BEGIN`, and PostgreSQL `BEGIN READ ONLY`.
8. Return an explicit as-of timestamp and never imply that the view is live provider state.

No schema changes are required for this first read-only projection if the existing tables contain the required evidence. If a field is not stored, mark it unavailable; do not add a table merely to make the screen look complete.

## 4. Important concurrency qualification

A read-only SQLite transaction gives the case view one database snapshot, but it does not acquire a per-user writer lock. The current SQLite fence capability's order marker is not a row lock. Therefore:
- do not claim that the read blocks concurrent revoke/delete or payment writes;
- read the fence as the first user-scoped record in the same transaction;
- label the result as an as-of snapshot;
- test concurrent mutation behavior and confirm the configured SQLite journal mode;
- if product policy requires serialization against deletion rather than a consistent historical snapshot, that is a separate design decision and must not be approximated by a fake lock.

For PostgreSQL, the corresponding read-only adapter must explicitly implement fence-first row locking or another owner-approved consistent-read policy. It must not be assumed equivalent to SQLite.

## 5. Why simpler alternatives are unsafe

- **Reuse `READINESS`:** wrong domain and insufficient capability surface.
- **Reuse `USER_DATA` or payment UoW:** both are write transactions; capability purpose and session guard reject read-only use.
- **Call legacy getters one after another:** multiple connections can produce a mixed-time dossier.
- **Use `get_db()` plus ad-hoc SQL in the Telegram handler:** bypasses the purpose-bound capability architecture and makes a read-only guarantee difficult to enforce.
- **Add a new table:** unnecessary for a projection over existing evidence.
- **Create a generic admin SQL/reporting API:** broader authority than this exact case view needs.

## 6. Implementation order and gates

1. Define the read-only purpose and immutable snapshot contract.
2. Add the SQLite read-only capability builder path and one-connection query implementation; keep the exact allow-list of tables/columns narrow.
3. Add tests proving read-only enforcement, same-connection snapshot, fence-first ordering, no mutations, no Telegram/provider calls, and all missing/conflict states.
4. Wire a detail command only after the capability tests pass.
5. Add deterministic queue pagination separately; it is not a prerequisite for the exact-charge detail command.
6. Add PostgreSQL read-only adapter only after the exact PG target/role and adapter authorization policy are separately approved. The current generic PostgreSQL session shell is not a payment read adapter.
7. Run focused and full tests on the exact candidate commit. Do not infer success from authored tests.

## 7. Verification boundary

Inspected active-branch source:
- `transaction_manager.py`;
- `transaction_uow.py`;
- `sqlite_transaction_session.py`;
- `postgres_transaction_session.py`;
- `sqlite_payment_capabilities.py`;
- `sqlite_user_data_capabilities.py`;
- `sqlite_transaction_lock_order.py`;
- `payment_entitlement_evidence.py`;
- `commercial_storage.py`;
- `commercial.py`.

This is a static feasibility audit only. No application code or tests were changed or executed. No database, Neon, Telegram, production configuration, CI, PR, merge or deployment was touched.
