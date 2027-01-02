# G39 — AI schema, migration and SQLite/PostgreSQL parity audit

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический аудит исходников и тестов; без подключения к БД, DDL, миграций, runtime-тестов и GitHub Actions.

## 1. Источники и точные снимки ветки

Проверены:
- `commercial_storage.py` — `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- `tests/test_postgres_integration.py` — `a5f09c7499cfe40c19d5d898bd32f70011e9590d`;
- `tests/test_storage_backend.py` — `268dd7960bafb43180e41ee9f3309c881ae57449`;
- `docs/storage-parity-readiness.md` — `7eae4edb8c665091fe3c1480c8987a5af6102f81`.

## 2. Текущая общая схема AI

`init_commercial_db()` создаёт общие SQL-операторы для обоих backend:

### ai_consents
- `user_id BIGINT PRIMARY KEY`
- `consented_at TEXT NOT NULL`

### ai_usage
- `user_id BIGINT NOT NULL`
- `period TEXT NOT NULL`
- `request_count BIGINT NOT NULL`
- `input_tokens BIGINT NOT NULL DEFAULT 0`
- `output_tokens BIGINT NOT NULL DEFAULT 0`
- `cost_kopecks BIGINT NOT NULL DEFAULT 0`
- `PRIMARY KEY(user_id, period)`

### ai_requests
- `request_id TEXT PRIMARY KEY`
- `user_id BIGINT NOT NULL`
- `period TEXT NOT NULL`
- `reserve_kopecks BIGINT NOT NULL`
- `status TEXT NOT NULL`
- `created_at TEXT NOT NULL`
- `settled_at TEXT`
- `input_tokens BIGINT NOT NULL DEFAULT 0`
- `output_tokens BIGINT NOT NULL DEFAULT 0`
- `actual_cost_kopecks BIGINT`

### ai_request_reconciliation_confirmations
- `request_id TEXT PRIMARY KEY`
- `admin_id BIGINT NOT NULL`
- `created_at TEXT NOT NULL`
- `status TEXT NOT NULL DEFAULT 'pending'`
- `outcome TEXT`
- `input_tokens BIGINT`
- `output_tokens BIGINT`
- `actual_cost_kopecks BIGINT`

All four tables are created with `CREATE TABLE IF NOT EXISTS`. The current DDL does not declare foreign keys between request/reconciliation/usage/consent tables, CHECK constraints for statuses or non-negative amounts, nor dedicated AI indexes beyond primary keys. Do not infer these constraints from Python validation.

## 3. Migration behavior

### 3.1 Existing migration that is present

After table creation, code reads existing `ai_usage` columns:
- PostgreSQL via `information_schema.columns`;
- SQLite via `PRAGMA table_info(ai_usage)`.

It additively adds only:
- `input_tokens BIGINT NOT NULL DEFAULT 0`;
- `output_tokens BIGINT NOT NULL DEFAULT 0`;
- `cost_kopecks BIGINT NOT NULL DEFAULT 0`.

The migration assumes `user_id`, `period`, `request_count` and the composite primary key already exist. It does not inspect/repair primary-key shape, nullability or data type.

### 3.2 Missing AI-specific migration coverage

No corresponding introspection/additive migration was found for:
- `ai_requests` columns, primary key, nullability or uniqueness beyond CREATE IF NOT EXISTS for a missing table;
- `ai_request_reconciliation_confirmations` columns, primary key or state fields;
- `ai_consents` key/consent timestamp;
- AI foreign keys, CHECK constraints, status domain or supporting indexes;
- partial/half-applied migration recovery or a schema-version ledger.

Consequently, a pre-existing table with the right name but incomplete or incompatible columns is not repaired by CREATE IF NOT EXISTS. Later queries may fail at runtime. A malformed existing `ai_usage` primary key is also not normalized by the additive three-column migration.

This is a static migration coverage gap; the actual current Neon/SQLite schemas were not inspected.

## 4. SQLite/PostgreSQL behavior

- DDL text is shared; backend adapter changes placeholders and connection semantics.
- Request-ledger reservation: SQLite explicitly starts `BEGIN IMMEDIATE`; PostgreSQL takes a transaction-scoped advisory lock keyed by period.
- Request settlement: SQLite uses `BEGIN IMMEDIATE`; PostgreSQL selects the exact request `FOR UPDATE`.
- Admin reconciliation: PostgreSQL locks confirmation/request rows; SQLite relies on transaction behavior in the shared connection layer.
- Legacy aggregate reservation also uses the same period advisory lock/SQLite write lock.
- Existing PostgreSQL integration tests exercise legacy aggregate reservation concurrency and request-ledger idempotent settlement/failure separately.
- PostgreSQL integration source does not cover admin AI reconciliation prepare/claim/settle, despite SQLite-oriented tests covering this lifecycle.
- The existing PostgreSQL privacy-revoke test explicitly creates and then expects deletion of AI request/reconciliation rows.
- No evidence was found in the inspected source for a formal migration version/checksum ledger, an AI schema drift detector, or an AI-specific PostgreSQL index/constraint parity assertion.

The shared DDL is useful but does not prove physical schema parity on pre-existing databases.

## 5. Structural risks to resolve before implementation

1. **Weak relational integrity:** request/reconciliation ownership is linked only by matching request_id in application queries; no FK enforces that confirmation references a real request. No DB constraint enforces status vocabulary or non-negative reservation/cost/token fields.
2. **Partial-schema drift:** CREATE IF NOT EXISTS does not repair malformed existing tables; only three ai_usage columns have additive migrations.
3. **No migration version:** repeated initialization is intended to be additive, but there is no explicit per-migration ledger/checksum or tested interrupted-migration recovery for AI.
4. **No parity proof for reconciliation:** PostgreSQL test source does not cover admin prepare/claim/reconcile concurrency, expiry or exact rollback semantics.
5. **Current ownership coupling remains:** `ai_usage` is both per-user quota and global budget source; `ai_requests` and confirmation rows are erased on revoke/delete. G37/G38 B12-B15 remain open.
6. **Legacy API/schema coexistence:** both aggregate-only and request-ledger APIs operate on the same `ai_usage` aggregate. Schema cannot distinguish whether a usage increment has a corresponding request-ledger row.

## 6. Proposed migration strategy — not approved DDL

Do not patch the four tables in place ad hoc. The safer future path, after owner/legal decisions:
1. Define a versioned AI schema contract and table ownership manifest, including explicit global budget ledger, per-generation quota, request reconciliation and consent evidence boundaries.
2. Freeze the exact legacy schema variants that are supported; inventory real schemas read-only in isolated copies, never production.
3. Add a schema version/checksum mechanism with transactional, idempotent expand-only migrations; record pre/post column, type, PK, FK, CHECK and index fingerprints.
4. Add new tables/columns first; do not drop/rename or backfill mixed AI rows until ownership and retention are approved.
5. Build deterministic validation and quarantine for unknown/malformed legacy rows; never guess missing owner/generation/request mappings.
6. Prove SQLite and PostgreSQL DDL parity, repeated init, interrupted migration recovery, concurrent reserve/settle/reconcile and revoke/delete race behavior using isolated disposable DBs.
7. Only after dual-read/shadow checks and owner approval may a separate cutover plan change canonical reads/writes. Rollback must preserve old source-of-truth rows until a defined evidence gate passes.

This is a plan, not permission to connect to, migrate or alter Neon/production.

## 7. Required test matrix (not executed)

- Empty DB initialization on SQLite and PostgreSQL.
- Repeated initialization preserves rows and does not duplicate/alter constraints.
- Legacy `ai_usage` with each supported column variant migrates exactly once.
- Missing/extra/wrong-type columns and wrong PK shape fail closed with actionable diagnostics or a reviewed repair path.
- Interrupted migration resumes safely without partially exposing new schema.
- Constraint parity: PK, FK, CHECK, NOT NULL, indexes and status vocabulary.
- Request reserve/settle/fail idempotency and concurrent independent connections.
- Admin reconciliation prepare/claim/expiry/confirm/reconcile parity across both backends.
- Deletion/revoke while request is reserved, provider call in flight, provider outcome UNKNOWN and reconciliation pending.
- Global budget totals remain correct when user quota is deleted.
- Backup restore followed by deletion-ledger replay before workers start.

No test in this list was run during G39.

## 8. Open decisions and gates

- D-02/D-03/D-05/D-09/D-10: global accounting, consent evidence, retention, key custody, deletion/replay and legal/operator obligations.
- G25 AI ownership remains MIXED_QUARANTINE; no legacy backfill or schema cutover.
- G34 lifecycle/procedure proposal still requires owner review before typed lifecycle implementation/adapters.
- G38 B13/B14/B15 remain open.
- No code, DDL, DB, Neon, Infrlo, provider settings, secrets, bot polling, deployment, tests, Actions or PR workflow were changed/run.

## 9. Conclusion

G39 confirms the current AI schema is created through shared `CREATE TABLE IF NOT EXISTS` statements and only three `ai_usage` columns receive additive migrations. Existing malformed/incomplete `ai_requests`, reconciliation or consent tables are not repaired; primary-key, foreign-key, status and amount constraints are not comprehensively asserted. PostgreSQL manual reconciliation parity is not demonstrated by current test source. A versioned expand-only migration framework and approved ownership split are prerequisites before physical schema work.
