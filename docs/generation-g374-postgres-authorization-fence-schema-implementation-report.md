# G374 — PostgreSQL Authorization Fence schema artifact

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Implementation base: bc256482efda93ada1632025ca26d7a347a0593c
Type: source-only PostgreSQL schema artifact and static contract tests.

## 1. Scope and authority

Implemented the bounded G374 slice after owner approval.

G374 uses the approved G372-A decisions O372A-01..08 and the source-derived G371/G372 schema mapping. It addresses the missing PostgreSQL declaration for `user_authorization_fences`.

New files:
- `migrations/postgres_user_authorization_fence_v1.sql`
- `tests/test_postgres_user_authorization_fence_schema.py`

No existing application source, SQLite schema, transaction contract, production configuration or runtime composition was changed.

## 2. PostgreSQL table contract

The artifact creates only `user_authorization_fences` and uses the approved PostgreSQL-native representation:

| Column | PostgreSQL type | Contract |
|---|---|---|
| `user_id` | BIGINT NOT NULL | Positive signed 64-bit user ID; primary key |
| `authorization_version` | BIGINT NOT NULL | Nonnegative signed 64-bit version |
| `dispatch_blocked` | BOOLEAN NOT NULL | Native PostgreSQL boolean |
| `reason` | TEXT NULL | Exact four-value domain enum |
| `updated_at` | TEXT NOT NULL | Initial parity with SQLite; timezone-aware parsing/canonical UTC serialization remain adapter responsibilities |

Named CHECK constraints preserve the domain state rules:
- version zero is blocked and has no reason;
- a transitioned version has a reason;
- `authorized_restore` is unblocked;
- `privacy_revoke`, `ai_revoke` and `account_close` are blocked;
- unknown reason values are rejected.

The BIGINT type itself supplies the signed 64-bit upper bound; the DDL adds the nonnegative lower bound. No timestamp chronology or normalization rule was added beyond the approved logical contract.

## 3. Constraint and index decisions

- Primary key on `user_id` supplies the exact per-user unique lookup/lock index required by the fence access path.
- No secondary index was added: the G372-A query matrix identifies exact lookup by primary key, and no separate fence query family justifies another index.
- No foreign key was added. G372-A explicitly requires each FK to be proven against complete bootstrap coverage and lifecycle deletion semantics; no such evidence is established by this source-only slice.
- No cascading deletion behavior was added.
- No unrelated USER_DATA table constraints or indexes were included.

## 4. Explicit migration/bootstrap limits

The SQL file is an additive schema artifact, not a complete migration execution system.

It intentionally does not:
- create or alter `schema_migrations`;
- assign a migration key or schema version;
- calculate/store an immutable receipt;
- enumerate the 24 candidate-user tables;
- seed or rewrite any fence row;
- infer authorization from legacy `privacy_acceptances`;
- inspect or modify existing database data;
- implement migration locking, runner, backup or recovery.

Per O372A-02/O372A-03, any future bootstrap must create version-zero blocked fences for every valid candidate user, preserve valid existing fences, quarantine invalid/orphan records, and never automatically restore authorization from a legacy consent row. That target-specific process remains a separate approval gate.

The artifact must not be executed against production or an unapproved target. Before any execution, the owner must separately approve the exact immutable artifact checksum, isolated target identity, backup/recovery protocol and execution scope.

## 5. Static test inventory

Eight focused pytest functions were authored to inspect the checked-in DDL:
1. approved native PostgreSQL column types;
2. exact per-user primary key and positive user ID;
3. nonnegative BIGINT version domain;
4. exact reason enum;
5. blocked/version-zero initial state;
6. transitioned reason and blocked-state correspondence;
7. absence of bootstrap, data mutation, FK and migration-ledger scope;
8. primary key as the only index for the exact-user lookup contract.

The tests are static source-contract checks. They do not connect to PostgreSQL and do not execute SQL.

**Tests have not been run.** They must not be described as passing. GitHub Actions was not invoked.

## 6. Verification and non-actions

- G374 source files were created on the approved integration branch.
- Source contents were read back from GitHub for static review.
- No pytest, compile, type-check or GitHub Actions run.
- No PostgreSQL connection or database target opened.
- No Neon, Infrlo, production, Telegram, payment provider or AI provider accessed.
- No SQL executed; no migration applied; no fences seeded.
- No migration runner, PostgreSQL USER_DATA adapter, capability builder or runtime wiring added.
- No backend switch, payment enablement, merge, PR or deployment performed.

PostgreSQL USER_DATA remains fail-closed and is not production-ready.

## 7. Next dependency

G374 resolves only the missing table-definition artifact at source level. Before adapter work can safely proceed, the migration-ledger/receipt and runner physical design, isolated target inspection/bootstrap plan, and the remaining approved schema mapping gates must be handled separately. G373 session/factory remains source-only and unverified by execution.
