# G382 — startup database initialization and PostgreSQL least-privilege conflict audit

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 39d2c0cf95de6c7105bffb922ec0be750c29c071
Scope: read-only source audit of startup initialization paths. No code change, database connection, SQL execution, test run or privilege change.

## 1. Executive finding

**BLOCKER: the current PostgreSQL startup path performs schema DDL and data migrations using the same database identity that starts the bot.**

The active branch's main.py imports init_db from storage.py and init_commercial_db from commercial_storage.py. During every normal main() startup, before creating the Telegram Bot session, it calls:

1. init_db()
2. init_commercial_db()

Both functions open the ordinary get_db() connection. When STORAGE_BACKEND=postgres, get_db() uses DATABASE_URL. No separate migration connection or role is visible in this startup call path.

This conflicts with G378/G381's intended security boundary: the application runtime must not own or create/alter migration-managed schema objects and must not have broad DDL privileges.

The safe conclusion is not to grant the runtime role CREATE/ALTER privileges. The startup path must be separated into:
- read-only schema/readiness validation for the bot runtime;
- explicitly authorized schema migrations/bootstrap under a separate migration identity;
- separately reviewed one-time data backfills;
- ordinary runtime DML through purpose-bound capabilities.

No such separation is implemented or authorized by this audit.

## 2. Source evidence

### 2.1 Startup call chain

File: main.py

Observed order:
- validate BOT_TOKEN;
- call init_db();
- call init_commercial_db();
- create Bot(token=BOT_TOKEN);
- configure dispatcher and routers;
- start Telegram polling and reminder worker.

Both initializers run on every process startup. The source comment says storage initialization/schema availability must fail before opening a Telegram HTTP session.

The current implementation does not call a dedicated read-only PostgreSQL schema readiness checker at this point. It calls mutating initialization routines.

### 2.2 Core storage initializer

File: storage.py, init_db()

PostgreSQL path:
1. CREATE TABLE IF NOT EXISTS user_answers with BIGINT/BOOLEAN/TEXT columns and defaults.
2. Call _migrate_postgres_money_schema(conn).
3. CREATE TABLE IF NOT EXISTS diagnostic_progress.
4. Commit.

The PostgreSQL money migration:
- reads information_schema.columns filtered to table_schema='public' and table_name='user_answers';
- detects legacy ruble columns versus current kopeck columns;
- if legacy format is detected and ALLOW_LEGACY_MONEY_MIGRATION permits it, validates legacy values;
- renames columns;
- drops defaults;
- updates NULL values;
- alters column types to BIGINT;
- sets NOT NULL;
- restores defaults.

This is conditional but real ALTER TABLE and UPDATE behavior in the normal initializer. It is not a read-only readiness check.

### 2.3 Commercial storage initializer

File: commercial_storage.py, init_commercial_db()

It opens get_db() and executes a list of CREATE TABLE IF NOT EXISTS statements for commercial/payment/user-data storage, followed by index creation and compatibility migrations.

The declared table set includes:
1. payment_intents
2. payment_user_locks
3. payments
4. telegram_subscription_chains
5. subscription_cancel_confirmations
6. confirmed_payment_reviews
7. telegram_payment_events
8. payment_recovery_confirmations
9. subscriptions
10. financial_snapshots
11. action_tasks
12. task_schedule_events
13. action_plan_revisions
14. plan_diagnostic_links
15. user_reminders
16. task_reminders
17. ai_consents
18. privacy_acceptances
19. terms_acceptances
20. ai_usage
21. expense_breakdowns
22. ai_request_reconciliation_confirmations
23. ai_requests

The initializer also creates multiple indexes, including indexes for subscription-chain lookup, payment-event status, task schedule history, plan links, reminders and task supersession.

After table/index creation, it performs startup data work:
- INSERT ... SELECT backfill into task_reminders from open action_tasks;
- reads information_schema.columns for several tables, with table_schema='public' hard-coded;
- adds compatibility columns with ALTER TABLE to action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments and ai_usage when absent;
- creates a partial unique index on action_tasks.supersedes_task_id;
- UPDATE action_tasks to backfill legacy plan_id values;
- UPDATE subscriptions to backfill last_payment_charge_id from payments.

These operations are part of the initializer, not an independently invoked migration command.

## 3. Confirmed security and architecture conflicts

### Finding F382-01 — runtime DDL privilege conflict

The ordinary bot startup path executes CREATE TABLE, CREATE INDEX and ALTER TABLE operations through get_db(). A runtime identity restricted as G381 requires will fail when the schema is missing or needs a compatibility change.

Do not solve this by granting runtime CREATE on the schema, ownership, ALTER capability or broad table privileges. That would defeat the approved role-separation objective.

### Finding F382-02 — startup data mutation conflict

The same startup functions execute INSERT and UPDATE backfills. These are data migrations, not structural readiness checks. They must not be silently retained inside a read-only readiness function.

They need explicit classification:
- one-time, idempotent data migration;
- recurring repair/backfill that should not run at every startup;
- runtime business operation that belongs in a normal capability.

The source audit identifies the statements but does not authorize moving or rewriting them.

### Finding F382-03 — target namespace mismatch

G378 deliberately leaves the target schema name unresolved and requires an exact owner-approved namespace. Current PostgreSQL compatibility inspection in storage.py and commercial_storage.py filters information_schema.columns using table_schema='public'.

That is a hard-coded schema assumption. A future non-public target schema would not be handled correctly by these checks. This must be reconciled before target/schema approval or runtime wiring.

### Finding F382-04 — migration ledger coverage gap

G374/G376 currently define only:
- user_authorization_fences;
- schema_migrations.

They do not yet define the 23 commercial tables, the two core diagnostic tables, their indexes, compatibility columns or historical data transformations.

Therefore the G374/G376 ledger is not a complete schema migration history for the existing application. It must not be described as proof that the entire application schema is installed or current.

### Finding F382-05 — startup readiness contract is not yet wired

The repository has backend-neutral readiness DTO/protocol definitions and a read-only readiness capability for selected migration contexts. The observed main.py startup call path still invokes the mutating initializers directly. No evidence in this audit establishes a complete PostgreSQL USER_DATA schema readiness check covering all tables and constraints required by the bot.

## 4. Required target architecture (proposal, not implementation approval)

Separate four operational planes:

### Plane A — migration/bootstrap operation

- Runs only through a separately approved migration identity.
- Applies immutable, versioned schema artifacts and records their receipts atomically.
- Handles schema creation, table/index/constraint changes and structural upgrades.
- Never runs implicitly from the bot's normal startup path.
- Uses exact target identity, backup/recovery and namespace checks.

### Plane B — data migration/backfill operation

- Each transformation has a stable migration identity and bounded scope.
- Validates preconditions and row ownership before changing data.
- Is idempotent or has a documented exactly-once/unknown-outcome recovery protocol.
- Records completion evidence.
- Is separately approved where it affects payment, consent, entitlement or financial history.
- Does not execute merely because a worker restarts.

### Plane C — runtime readiness operation

- Read-only.
- Verifies exact database/schema version, required tables/columns/indexes, structural fingerprint and security readiness.
- Fails closed if any required component is absent, extra or incompatible.
- Does not create, alter, repair, seed or backfill anything.
- Does not use migration-owner credentials.

### Plane D — ordinary runtime operations

- Use the existing purpose-bound UoW/capability boundaries.
- Have only the minimum table/column/function privileges established from the runtime query inventory.
- Never perform schema DDL.
- Do not inherit migration-owner or recovery privileges.

The startup flow should eventually become: validate configuration -> read-only readiness -> initialize Telegram client -> start workers. This is a target design only; no source code was changed.

## 5. Migration decomposition work still required

Before implementation approval, inventory every startup initializer operation and classify it into:
1. baseline table/index/constraint DDL;
2. additive schema migrations;
3. legacy money conversion;
4. reminder backfill;
5. task plan_id backfill;
6. subscription last_payment_charge_id backfill;
7. any further legacy data transformations discovered in full source review.

For each data migration, record:
- stable migration key and predecessor;
- exact source/target schema preconditions;
- row selection and ownership rules;
- transaction boundary;
- idempotency and concurrent-run fencing;
- expected row counts or reconciliation evidence;
- rollback/recovery behavior;
- effect on payments, entitlements, consent and user data;
- explicit approval requirement.

Do not fold these into a single giant migration. Preserve the existing product behavior and user data.

## 6. Implementation sequencing recommendation

1. Complete source-level inventory of all runtime SQL reads/writes and startup mutations.
2. Define complete application schema inventory and migration chain; G374/G376 alone are insufficient.
3. Define migration/bootstrap and data-backfill boundaries, including recovery semantics.
4. Define read-only startup readiness contract for the complete schema.
5. Define exact runtime role grants from actual call-site requirements.
6. Implement in small approved slices with tests.
7. Test against an explicitly approved disposable PostgreSQL 17 target.
8. Conduct separate production readiness review before any production switch.

The current GitHub Actions quota remains unavailable until its stated reset date; no workflow was run as part of this audit.

## 7. Verification and limits

Verified from active branch source:
- main.py invokes both initializers on normal startup;
- storage.py init_db() contains PostgreSQL DDL and conditional data/schema migration;
- commercial_storage.py init_commercial_db() contains table/index DDL, compatibility ALTER statements and data backfills;
- PostgreSQL compatibility introspection assumes the public schema.

Not verified:
- no live PostgreSQL behavior;
- no actual database role privileges;
- no live Neon state;
- no runtime deployment state;
- no tests or Actions;
- no completeness claim for all SQL call sites outside the two inspected initializers.

## 8. Safety boundary

G382 is a read-only source audit and design proposal only.

No code, tests, SQL migration, database connection, Neon access, SQL execution, schema change, role/grant change, ledger bootstrap, fence seeding, runtime backend switch, payment enablement, merge, PR or deployment was performed.
