# G372 — PostgreSQL USER_DATA schema and SQL mapping packet

Date: 2026-12-28
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Base: `3807fa2d3d73055ab469229f9f869d80dbca29f8`
Type: read-only static source/schema mapping; documentation-only result.

## 1. Scope and evidence boundary

This packet maps the ten required USER_DATA capabilities identified in G371 to the current SQLite adapter SQL and the PostgreSQL DDL declared in repository source.

Inspected source:
- `storage.py`: PostgreSQL `user_answers` and `diagnostic_progress` DDL; legacy money migration; common parameter helper.
- `commercial_storage.py`: common commercial table DDL, PostgreSQL introspection/migrations, and the explicit PostgreSQL USER_DATA fail-closed guard.
- `sqlite_user_data_capabilities.py`
- `sqlite_user_data_diagnostic_finalization.py`
- `sqlite_user_data_expense_capability.py`
- `sqlite_user_data_reminder_capability.py`
- `sqlite_payment_capabilities.py` (composition/factory boundary)
- Existing schema design references G301, G303, G307 and G92.

This is source evidence only. No live PostgreSQL catalog, Neon branch, SQLite file, runtime, tests, migration runner, Actions, Telegram or Infrlo were accessed. DDL below means DDL declared by source, not proof of the schema installed in any database.

## 2. Executive result

**The current PostgreSQL schema declaration is incomplete for USER_DATA. Do not implement or activate the PostgreSQL USER_DATA adapter against it yet.**

The most important findings:

1. `user_authorization_fences` is required by every sensitive USER_DATA path, but its only concrete DDL found is in `migrations/sqlite_external_operation_schema_v1.sql`. No PostgreSQL equivalent or PostgreSQL migration for this table was found. This is a hard schema blocker.
2. `user_answers` and `diagnostic_progress` have explicit PostgreSQL DDL in `storage.py`. Most commercial USER_DATA tables are declared by `commercial_storage.init_commercial_db()` using a shared SQL statement list with `BIGINT`, `INTEGER` and `TEXT`; the same list is executed for PostgreSQL.
3. The current schema declarations are permissive: most commercial tables have primary keys but no domain CHECK constraints, no foreign keys for user ownership, and few supporting indexes. The adapters therefore cannot rely on the database to enforce the full ownership/state contract.
4. Existing `storage._execute()` only rewrites `?` placeholders to `%s`. That is not a complete dialect adapter and does not address result-row shape, boolean representation, type conversion, concurrency or affected-row semantics.
5. Existing SQLite capabilities use both positional row access and named row access. The existing PostgreSQL `get_db()` uses psycopg `dict_row`; that row factory is not a drop-in replacement for adapters that use `row[0]`.
6. The code stores timestamps as TEXT/ISO strings in the shared commercial schema. A PostgreSQL adapter must preserve the current accepted timestamp forms or introduce a separately reviewed canonicalization/schema contract; it must not assume existing rows are uniformly normalized UTC strings.

No schema gaps were filled and no SQL was applied.

## 3. USER_DATA capability-to-table map

| Capability | Tables read | Tables written/deleted | PostgreSQL source declaration |
|---|---|---|---|
| Authorization fence | `user_authorization_fences` | `user_authorization_fences` | **Missing**. Only SQLite migration DDL found. |
| Privacy consent | `user_authorization_fences`, `privacy_acceptances`, `action_tasks` | none in read capability | `privacy_acceptances` is in commercial DDL; fence missing. |
| Lifecycle | fence and product-data tables; account-close orchestration separately reads the active subscription and its Telegram subscription-chain state before external cancellation | fence; privacy acceptance; AI consent; progress; user profile/product data, reminders/tasks/history, expense breakdowns, payment intents and payment-recovery confirmations as listed by the lifecycle adapter | Most product tables in commercial DDL; fence missing. Paid `payments`, `subscriptions`, `telegram_subscription_chains`, `telegram_payment_events` and confirmed-payment review evidence are not in the lifecycle deletion lists; ephemeral `payment_intents` and `payment_recovery_confirmations` are. |
| Paid follow-up | fence, privacy acceptance, subscriptions, action tasks, plan revisions, diagnostic links, task schedule events/reminders, user reminders | action tasks, task reminders, schedule events, plan/task state | Commercial DDL exists for these tables; schema-level ownership/FK constraints are incomplete. |
| AI consent | fence, privacy acceptance, AI consent, subscriptions, AI usage, AI requests, AI reconciliation evidence | AI consent, AI usage, AI requests | Commercial DDL exists for all except fence. |
| Diagnostic progress | fence, privacy acceptance, diagnostic progress, user profile | diagnostic progress | Base DDL exists; fence missing. |
| Reminder settings | fence, privacy acceptance, subscriptions, user reminders, task reminders, action tasks | user reminders, task reminders | Commercial DDL exists; flags are declared INTEGER. |
| Expense breakdowns | fence, privacy acceptance, subscriptions, expense breakdowns | expense breakdowns | Commercial DDL exists; JSON payload is TEXT. |
| Financial history | fence, privacy acceptance, financial snapshots | none in history read capability | Commercial DDL exists. |
| Diagnostic finalization | fence, privacy acceptance, diagnostic progress, user profile, subscriptions, financial snapshots, action plan revisions, action tasks, task reminders, plan diagnostic links | user profile, progress, snapshots, plan revisions, tasks, reminders, diagnostic links | DDL exists for these tables except fence. |

The ten-capability composition is indivisible. A PostgreSQL manager must not expose a partial set or route a missing capability to legacy storage functions.

## 4. PostgreSQL DDL inventory found in source

### 4.1 Base storage — `storage.py`

`init_db()` declares:

- `user_answers`: `user_id BIGINT PRIMARY KEY`; five `*_kopecks BIGINT NOT NULL DEFAULT 0`; four native PostgreSQL `BOOLEAN NOT NULL DEFAULT FALSE` fields; `income_stability TEXT NOT NULL DEFAULT 'stable'`; `current_step TEXT NOT NULL DEFAULT 'start'`.
- `diagnostic_progress`: `user_id BIGINT PRIMARY KEY`; `answers_json TEXT NOT NULL`; `current_step TEXT NOT NULL`.

The existing PostgreSQL money migration checks information_schema and converts legacy ruble columns to BIGINT kopecks only when the explicit environment flag is enabled. That migration is separate from USER_DATA and must not be coupled to a new adapter rollout.

### 4.2 Commercial storage — `commercial_storage.py`

The common `init_commercial_db()` statement list includes the following USER_DATA tables and column shapes:

| Table | Declared key | Relevant declared columns |
|---|---|---|
| `privacy_acceptances` | `user_id BIGINT PRIMARY KEY` | `accepted_at TEXT NOT NULL, version TEXT NOT NULL` |
| `ai_consents` | `user_id BIGINT PRIMARY KEY` | `consented_at TEXT NOT NULL` |
| `ai_usage` | `(user_id BIGINT, period TEXT) PRIMARY KEY` | `request_count BIGINT NOT NULL, input_tokens BIGINT NOT NULL DEFAULT 0, output_tokens BIGINT NOT NULL DEFAULT 0, cost_kopecks BIGINT NOT NULL DEFAULT 0` |
| `ai_requests` | `request_id TEXT PRIMARY KEY` | `user_id BIGINT, period TEXT, reserve_kopecks BIGINT, status TEXT, created_at TEXT, settled_at TEXT, input_tokens BIGINT, output_tokens BIGINT, actual_cost_kopecks BIGINT` |
| `subscriptions` | `user_id BIGINT PRIMARY KEY` | plan/status, start/expiry, Telegram charge IDs, `auto_renew INTEGER`, last payment charge ID and update timestamp |
| `financial_snapshots` | `snapshot_id TEXT PRIMARY KEY` | user ID, recorded timestamp, income/balance kopecks, debt ratio, reserve months, risk level |
| `action_tasks` | `task_id TEXT PRIMARY KEY` | user ID, title, due/status/created/completed timestamps, `schedule_locked INTEGER`, plan ID, superseded task ID |
| `task_schedule_events` | `event_id TEXT PRIMARY KEY` | task/user IDs, old/new due timestamps, source, created timestamp |
| `action_plan_revisions` | `plan_id TEXT PRIMARY KEY` | user ID, previous plan ID, source, timestamp and task counters |
| `plan_diagnostic_links` | `plan_id TEXT PRIMARY KEY` | user ID, snapshot ID, timestamp, diagnostic financial values |
| `user_reminders` | `user_id BIGINT PRIMARY KEY` | `enabled INTEGER`, next/update timestamps, interval, timezone and daily time |
| `task_reminders` | `task_id TEXT PRIMARY KEY` | user ID, `enabled INTEGER`, next and last-sent timestamps |
| `expense_breakdowns` | `user_id BIGINT PRIMARY KEY` | `data_json TEXT`, updated and expiry timestamps |

The same commercial DDL list also declares payment and operational tables. They are outside the ten USER_DATA capabilities except for subscription entitlement reads and the account-close pre-cancellation check of the subscription chain. The lifecycle adapter's explicit deletion lists include ephemeral `payment_intents` and `payment_recovery_confirmations`, but do not include paid `payments`, `subscriptions`, `telegram_subscription_chains`, `telegram_payment_events` or `confirmed_payment_reviews`. Preserve this distinction in any PostgreSQL implementation; do not broaden deletion by table family.

### 4.3 Missing PostgreSQL declaration

No PostgreSQL DDL for `user_authorization_fences` was found in `storage.py`, `commercial_storage.py`, or a PostgreSQL migration artifact.

The SQLite artifact `migrations/sqlite_external_operation_schema_v1.sql` defines the fence with:
- `user_id INTEGER PRIMARY KEY CHECK(user_id > 0)`;
- `authorization_version INTEGER NOT NULL` bounded to signed 64-bit nonnegative range;
- `dispatch_blocked INTEGER NOT NULL CHECK IN (0,1)`;
- constrained `reason` enum;
- state CHECKs coupling version, reason and blocked state.

Those SQLite declarations are not executable PostgreSQL DDL as-is: SQLite trigger syntax and `RAISE(ABORT,...)` are dialect-specific, and SQLite `typeof()` checks have no direct PostgreSQL equivalent. A PostgreSQL version must preserve the domain invariants using PostgreSQL-native types and constraints, and must be designed/approved as a separate migration. This packet does not choose or create that DDL.

## 5. SQLite SQL operations and PostgreSQL mapping requirements

### 5.1 Shared SQL patterns

Observed in the adapters:
- parameterized `SELECT`, `INSERT`, `UPDATE`, `DELETE`;
- `INSERT ... ON CONFLICT (...) DO UPDATE` and `excluded.column`;
- bounded `LIMIT`;
- joins, `GROUP BY`, `MIN`, `MAX`, `COUNT`, `SUM`, `COALESCE`, `CASE`, `NOT EXISTS`;
- ownership predicates using both user ID and record ID;
- conditional updates whose row count is used to detect stale state;
- timestamp comparisons and ordering on TEXT values.

PostgreSQL supports most of these constructs, including `ON CONFLICT`, `excluded`, `LIMIT`, joins and aggregate expressions. This does not make the statements semantically portable without explicit parameter, row, type and lock handling.

### 5.2 Placeholder handling

Current `storage._execute()` performs a global `query.replace("?", "%s")` for PostgreSQL. That helper is used by legacy storage. It is not a sufficient USER_DATA adapter contract:
- it does not select or validate a driver-specific cursor/result strategy;
- it does not handle row factories;
- it does not translate boolean values;
- it does not map SQLSTATE errors to the domain error taxonomy;
- it does not add required row locks or validate affected-row counts;
- it does not prove that the same transaction-bound connection is used by every capability.

The PostgreSQL adapter should use a single deliberate placeholder/execute convention and typed persistence error mapping. Do not mechanically port every query through textual replacement and call it complete.

### 5.3 Row shape

The SQLite capabilities use both `row[0]` and named columns such as `row["expires_at"]`. The current legacy PostgreSQL connection is opened with psycopg `dict_row`, which is not compatible with positional integer indexing.

Decision required for implementation:
- use a row representation that supports every access pattern; or
- normalize adapter queries/mappers to one consistent named-column strategy; or
- use tuple rows and change named access accordingly.

The simplest maintainable target is a single explicit row-mapping convention for all PostgreSQL USER_DATA adapters. No convention is selected in this read-only packet.

### 5.4 Boolean/integer representation

The base PostgreSQL `user_answers` uses native BOOLEAN columns. Commercial DDL uses INTEGER for several flags (`subscriptions.auto_renew`, `action_tasks.schedule_locked`, `user_reminders.enabled`, `task_reminders.enabled`, and integer consent/event flags in payment tables).

The SQLite adapters commonly bind/read 0/1 and call `bool(value)`. PostgreSQL native BOOLEAN columns require Python bool values, while INTEGER columns require integer values. A future adapter must bind according to each declared PostgreSQL column type; do not globally convert every bool to bool or every bool to 0/1.

### 5.5 Timestamp representation

Commercial DDL declares timestamps as TEXT and adapter code writes ISO strings using multiple serializers (`datetime.isoformat()`, `_iso()`, and direct stored-string reuse). Some readers accept naive strings by treating them as UTC; others parse and compare aware values.

PostgreSQL TEXT preserves this representation but does not provide chronological ordering guarantees across arbitrary offsets or mixed naive/aware legacy strings. Before relying on database-side timestamp ordering, establish and test a canonical UTC serialization/backfill contract or use a separately approved typed timestamp migration. Do not silently change existing data or switch to `TIMESTAMPTZ` in an adapter-only change.

## 6. Required PostgreSQL constraints and indexes to design

The source DDL currently declares few domain constraints on commercial USER_DATA tables. A future migration design must explicitly assess:

1. Positive `user_id` constraints and signed-64-bit bounds where applicable.
2. `user_authorization_fences` state invariants and version compare-and-swap.
3. Same-user ownership constraints for task/reminder/schedule-event and plan/snapshot relations.
4. Foreign keys and delete/restrict semantics that preserve payment/audit evidence while allowing approved product-data deletion.
5. AI request status and accounting invariants; uniqueness and reservation idempotency.
6. Unique task-plan and diagnostic-link identity, plus indexes for user-scoped history and due reminders.
7. Query indexes for every bounded history, due-work and exact ownership lookup.
8. CHECK constraints for boolean-like INTEGER columns, allowed statuses and nonnegative monetary/counter fields.
9. Whether existing tables/data can accept additive constraints without backfill or quarantine.
10. Whether constraints belong in the existing legacy schema or a new versioned migration boundary.

No constraint/index additions are authorized by G372. Existing SQLite migration receipts and ExternalOperation schema must not be conflated with a new PostgreSQL USER_DATA migration.

## 7. Locking and transaction mapping

The adapter must preserve the G371/G92 requirements:

- one transaction manager owns one PostgreSQL connection for the complete USER_DATA UoW;
- fence row is the first protected resource; no product-data read/write may precede successful fence acquisition;
- a missing fence row is not silently created by a read/lock path;
- use PostgreSQL row locking (normally `SELECT ... FOR UPDATE`) for the exact existing fence row and then follow one documented lock order for the remaining rows;
- every mutation uses exact user/record ownership predicates and checks rowcount or `RETURNING` results;
- multi-table lifecycle, task and diagnostic-finalization operations remain atomic;
- database transactions never include Telegram, AI provider or other network calls;
- deadlock/serialization retry is local-transaction-only and must not replay an external side effect;
- absent/blocked/stale fence, schema mismatch and unknown commit outcomes fail closed.

A per-user fence row lock cannot be implemented safely until its PostgreSQL table and bootstrap/population contract are approved. Do not invent a row on demand as a fallback.

## 8. Prioritized schema/adapter gap register

| ID | Priority | Gap | Required next action |
|---|---|---|---|
| G372-01 | P0 / blocker | PostgreSQL `user_authorization_fences` DDL and migration absent | Prepare separate additive PG schema decision packet; no implementation until approved. |
| G372-02 | P0 / blocker | Fence row population/bootstrap policy not established for existing users | Inventory exact user population on an approved isolated target; define fail-closed behavior for missing rows. |
| G372-03 | P1 | Row factory conflict between positional and named SQLite row access | Choose and test one PostgreSQL row mapping contract. |
| G372-04 | P1 | Boolean/native BOOLEAN vs INTEGER flags differ by table | Define per-column bind/read mapping and tests. |
| G372-05 | P1 | Timestamp TEXT ordering assumes canonical representation not proven for existing data | Audit serializers/readers and define normalization/backfill or typed timestamp plan. |
| G372-06 | P1 | Commercial USER_DATA DDL lacks many ownership/FK/CHECK constraints | Produce table-by-table additive constraint/index matrix with data impact. |
| G372-07 | P1 | Legacy placeholder rewrite is not full dialect support | Implement explicit PostgreSQL execution/error/result adapter after schema contract. |
| G372-08 | P1 | Row locks and exact CAS/rowcount behavior absent from SQLite SQL | Add PG-specific locking and concurrency tests per capability. |
| G372-09 | P1 | No PostgreSQL USER_DATA session, builder or ten adapters | Follow G373-G378 sequence only after schema decisions. |
| G372-10 | P2 | JSON text fields lack DB-level shape constraints | Preserve current text contract initially; consider typed JSON only through separate reviewed change. |

## 9. Recommended next sequence

1. **G373 schema decision packet:** define the additive PostgreSQL fence table, bootstrap policy, constraints, ownership/FK/index matrix and timestamp/boolean/row-mapping decisions. This remains design-only until owner approval.
2. After approval, implement the PostgreSQL transaction session/factory and complete ten-capability builder as one fail-closed composition boundary.
3. Implement capabilities in the dependency order recorded in G371; do not enable partial capability composition.
4. Run adapter contract and integration tests against an isolated PostgreSQL database whose exact host is allowlisted. Never use production as a test target.
5. Only after parity evidence and a separate production readiness review should backend activation be considered.

## 10. Verification and non-actions

- Static source readback only.
- No live database catalog queried.
- No Neon or Infrlo connection.
- No SQL executed and no DDL/migration created or applied.
- No source code or tests changed.
- No test suite, compile, GitHub Actions, Telegram/provider or AI request run.
- No merge, PR or deployment.
- PostgreSQL USER_DATA remains not ready and must remain fail-closed.

