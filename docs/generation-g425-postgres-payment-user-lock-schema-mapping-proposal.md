# G425 — PostgreSQL payment user-lock schema mapping proposal

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only source/schema mapping. No executable SQL or migration.

## 1. Purpose

Record the PostgreSQL mapping required by the existing per-user payment serialization contract before further payment adapters are implemented.

Sources inspected:
- `commercial_storage.py`, `init_commercial_db()`;
- `commercial_storage.py` payment-intent, payment receipt and settlement callsites;
- `sqlite_payment_capabilities.py`, `SQLitePaymentTransactionCapability`;
- `docs/generation-g389-payment-subscription-postgres-adapter-parity-packet.md`;
- `docs/generation-g392-postgres-external-operation-schema-mapping-proposal.md`;
- `postgres_payment_capabilities.py`.

## 2. Source-of-truth SQLite schema

The existing schema declaration is:

```sql
CREATE TABLE IF NOT EXISTS payment_user_locks (
    user_id BIGINT PRIMARY KEY
)
```

The existing commercial-storage PostgreSQL-compatible code uses this exact lock protocol:
1. insert the user row with `ON CONFLICT(user_id) DO NOTHING`;
2. select the exact user row with `FOR UPDATE`;
3. perform the user's payment mutations in the same transaction.

The SQLite capability adapter does not execute this row lock because SQLite's `BEGIN IMMEDIATE` serializes writers globally. Its comment explicitly distinguishes the SQLite global writer lock from a future row-locking backend. PostgreSQL must therefore use the dedicated table, not re-lock the Authorization Fence row as a substitute.

## 3. PostgreSQL mapping proposal

| Object | Column | Type | Nullability | Key / rule |
|---|---|---|---|---|
| `payment_user_locks` | `user_id` | BIGINT | NOT NULL | PRIMARY KEY |

Preserve the current one-column shape. Do not add a foreign key to a user/profile table or a cleanup cascade. Rows are persistent lock anchors. The adapter validates that the user ID is a positive Python integer before insert/select.

The primary key supplies the unique conflict target for `ON CONFLICT (user_id) DO NOTHING`. No secondary index is needed.

## 4. Transaction and permission contract

- The Authorization Fence for the same user must be acquired first.
- Insert and `SELECT ... FOR UPDATE` must use the same connection and caller-owned transaction as the subsequent payment, subscription and ExternalOperation mutations.
- A missing row after insert/select is fail-closed.
- The lock-order state is updated only after the exact user row is returned.
- No provider/Telegram network call occurs while the transaction is open.
- No connection or transaction lifecycle is owned by this adapter.
- The runtime role needs only the table privileges required for the idempotent insert and row lock; exact grants remain blocked on the separate G381 security/role review.

## 5. Migration boundary

No migration key, checksum, DDL artifact or fingerprint was created here. The exact PG schema lineage, role ownership, target identity, backup/recovery and migration procedure remain governed by G387 WP-0/WP-1 and require separate approvals.

Do not execute ad hoc `CREATE TABLE` statements or add this table to an existing immutable G374/G376/G395 artifact. If approved, it must be a new additive migration with its own immutable bytes, migration key, checksum and fingerprint scope.

## 6. Implementation status

- `postgres_payment_capabilities.py` now uses this dedicated row protocol.
- Fake-driver tests cover insert-on-conflict, exact row lock, same-user lock ordering and missing-row fail-closed behavior.
- Tests have not been executed.
- No database or Neon target was connected.
- No DDL, migration, grants, roles, production settings, merge or deployment were changed.

## 7. Verdict

The payment serialization source contract is now aligned with the existing dedicated `payment_user_locks` table semantics. PostgreSQL payment adapters remain source-only until the complete schema mapping, approved migration path, purpose-bound capability composition and PG17 integration tests exist.
