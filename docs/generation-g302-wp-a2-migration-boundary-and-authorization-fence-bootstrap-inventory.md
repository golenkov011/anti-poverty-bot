# G302 — WP-A2 migration boundary and AuthorizationFence bootstrap inventory

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation/static source inventory only.
Status: proposed migration/bootstrap design; no migration or database operation authorized.

## 1. Purpose

G301 specified the five-table SQLite logical schema. This document resolves the next design dependency: where existing user IDs can be found, how a fail-closed version-zero AuthorizationFence population must be defined, and how the new schema can be migrated without routine startup DDL.

This is a static inventory of schema declarations and code paths in the current branch. No database was opened, no rows or counts were read, and no user identifiers were retrieved.

## 2. Source fingerprints

- \`storage.py\`: \`c09a051b452123071991cea517d53b124185d91b\`
- \`commercial_storage.py\`: \`9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17\`
- \`main.py\`: \`64856fc238d3542f00304d78e63886ea6d90741c\`
- \`legacy_generation_migration.py\`: \`2fbf1973650972139602431ffaf0f45203da4277\`
- \`legacy_migration_batch_planner.py\`: \`not re-fingerprinted in this inventory output; do not use as an implementation baseline\`

## 3. Existing user-ID source inventory

### 3.1 Core diagnostic storage — 2 tables

Declared in \`storage.py\`:
1. \`user_answers\` — \`user_id\` is the primary key.
2. \`diagnostic_progress\` — \`user_id\` is the primary key.

These are not a complete user population source because the commercial schema retains user-linked payment, subscription, task, consent and AI records independently.

### 3.2 Commercial storage — 22 tables

Declared in \`commercial_storage.py\`:

| # | Table | User identity shape / migration note |
|---:|---|---|
| 1 | \`payment_intents\` | \`user_id\` required in current DDL |
| 2 | \`payment_user_locks\` | \`user_id\` primary key; may be the only surviving lock row for an otherwise sparse user |
| 3 | \`payments\` | \`user_id\` required; retained payment ledger |
| 4 | \`telegram_subscription_chains\` | \`user_id\` required; recurring-chain history |
| 5 | \`subscription_cancel_confirmations\` | \`user_id\` required; also stores separate \`admin_id\` |
| 6 | \`confirmed_payment_reviews\` | \`user_id\` required |
| 7 | \`telegram_payment_events\` | \`user_id\` required |
| 8 | \`payment_recovery_confirmations\` | current create DDL requires \`user_id\`; additive legacy migration may add it nullable |
| 9 | \`subscriptions\` | \`user_id\` primary key; retained subscription state |
| 10 | \`financial_snapshots\` | \`user_id\` required |
| 11 | \`action_tasks\` | \`user_id\` required |
| 12 | \`task_schedule_events\` | \`user_id\` required |
| 13 | \`action_plan_revisions\` | \`user_id\` required |
| 14 | \`plan_diagnostic_links\` | \`user_id\` required |
| 15 | \`user_reminders\` | \`user_id\` primary key |
| 16 | \`task_reminders\` | \`user_id\` required |
| 17 | \`ai_consents\` | \`user_id\` primary key |
| 18 | \`privacy_acceptances\` | \`user_id\` primary key |
| 19 | \`terms_acceptances\` | \`user_id\` primary key |
| 20 | \`ai_usage\` | composite primary key includes \`user_id\` |
| 21 | \`expense_breakdowns\` | \`user_id\` primary key |
| 22 | \`ai_requests\` | \`user_id\` required |

### 3.3 Related table without a direct user_id

\`ai_request_reconciliation_confirmations\` is keyed by \`request_id\` and stores \`admin_id\`, not the owning user ID. Where its owning request must be included in a retention or audit inventory, the relationship is through \`ai_requests.request_id\`. \`admin_id\` must not be mistaken for the user whose fence is being created.

### 3.4 Static conclusion

The bounded DDL scan found 24 tables with a direct \`user_id\` column across the two storage modules, plus the request-keyed reconciliation table that can be associated through \`ai_requests\`.

This is a source inventory, not proof that no additional user-ID-bearing persistence exists outside the inspected modules or in future migrations. Before any migration, repeat a whole-repository schema/call-site search and inspect the actual target database schema under a separately approved read-only gate.

## 4. Important lifecycle consequence: deleted users may remain in the payment ledger

The current \`delete_account_data(user_id)\` deletes product, task, reminder, consent, AI and diagnostic records, but:
- updates the user's \`subscriptions\` row to cancelled/auto-renew disabled rather than deleting it;
- retains the payment ledger;
- does not delete the user's \`payment_user_locks\` row;
- does not delete \`telegram_subscription_chains\`, \`confirmed_payment_reviews\`, \`telegram_payment_events\`, or \`subscription_cancel_confirmations\` in the inspected deletion list.

The current \`revoke_privacy_consent(user_id)\` removes a different subset of product/consent/AI/payment-intent data and also leaves the payment ledger and subscription records outside its deletion loop.

Therefore the bootstrap population must include historical/closed users represented only by retained payment/subscription/operational records. It must not be derived only from \`user_answers\`, \`diagnostic_progress\`, active subscriptions, or current consent rows.

This matters for safety: a retained historical payment identity must not be treated as an authorization to dispatch. Its initial fence is blocked.

## 5. Proposed exhaustive bootstrap population

### 5.1 Logical population

Define the candidate user set as the DISTINCT positive \`user_id\` values from all 24 direct user-ID tables listed in section 3, with these rules:
- exclude NULL, zero and negative values from automatic insertion and report them as migration blockers;
- preserve user IDs found only in retained payment, subscription-chain, payment-event, review, recovery or lock records;
- do not include \`admin_id\` as a user merely because it appears in an operator confirmation table;
- include the owner of \`ai_request_reconciliation_confirmations\` only through a valid \`request_id\` → \`ai_requests.request_id\` relation; the direct \`ai_requests.user_id\` already contributes to the candidate set;
- if a legacy \`payment_recovery_confirmations.user_id\` is NULL, resolve only through an exact, unique \`charge_id\` match to \`payments.charge_id\`. If no unique match exists, quarantine/report the row; never guess the owner.

### 5.2 Bootstrap state

For each candidate user, the only automatic initial record is:
- \`authorization_version = 0\`;
- \`dispatch_blocked = 1\`;
- \`reason = NULL\`;
- \`updated_at = migration timestamp in canonical UTC\`.

No candidate is automatically restored to unblocked, even if an old consent row exists. A consent record is not proof of current dispatch authorization under the approved O246/O292 fence model.

### 5.3 Atomicity and rerun behavior

The migration must:
- insert missing version-zero blocked rows idempotently;
- never overwrite an existing fence row, version, blocked state or reason;
- compare any pre-existing fence row against valid domain constraints and quarantine incompatible state instead of repairing it silently;
- run under a reviewed transaction/backup boundary;
- record aggregate counts only: candidate IDs, inserted rows, already-present rows, invalid IDs, unresolved owner mappings, conflicting fence rows;
- never print or persist raw user IDs in migration logs or reports.

A migration rerun must not increment versions or unblock users.

### 5.4 Completeness proof

The migration acceptance report must establish:
- all 24 source tables were present or explicitly classified as absent in the target schema;
- every source table was scanned to completion;
- distinct positive candidate set count is reconciled with inserted + already-present fence rows;
- all NULL/invalid IDs and orphan recovery mappings are accounted for;
- every resulting fence row is version-zero blocked or an independently validated pre-existing fence state;
- no unblocked row was created by the migration;
- a post-migration independent read-only reconciliation returns zero missing candidates and zero invalid new fence rows.

No such query was run. No counts are known.

## 6. Dedicated migration runner boundary

### 6.1 Current startup behavior

The inspected \`main.py\` calls \`init_db()\` and \`init_commercial_db()\` before constructing the Telegram Bot. \`init_commercial_db()\` currently creates many tables, performs reminder backfill and applies additive \`ALTER TABLE\` migrations at startup.

G300 explicitly prohibits adding the five new domain tables or their backfill to these routine startup functions.

### 6.2 Recommended runner shape

Create a separate, manually invoked migration entrypoint in a later approved implementation package. It must:
1. require explicit target backend and database path selection;
2. refuse production/unknown targets by default and require an independently approved target allowlist;
3. verify the target file/path and application backend agree; never create a new empty database because a path is missing;
4. acquire an exclusive migration lock and refuse to run while the bot/worker is active;
5. perform preflight schema/version checks and backup/integrity checks before writes;
6. apply one immutable, checksummed migration artifact in one controlled migration transaction where supported;
7. record migration identity, checksum and applied timestamp in platform migration metadata;
8. perform post-migration integrity, foreign-key and aggregate fence reconciliation;
9. emit aggregate-only results with no user IDs, payment identifiers, secrets or row payloads;
10. exit nonzero and leave the application not-ready on any unresolved inconsistency.

This runner must not be imported or executed by \`main.py\`. Normal startup may only run the read-only readiness gate after migration has been performed separately.

### 6.3 Migration metadata

The five O300 domain tables remain exactly the five domain tables. A small \`schema_migrations\` metadata table may be used by a future runner as platform migration bookkeeping; it is not an ExternalOperation or user-domain table. Its exact design and cross-backend equivalent must be reviewed before DDL approval.

For SQLite, \`PRAGMA user_version\` is an alternative single-version marker, but it does not by itself provide a migration ID/checksum history. Do not select or implement either mechanism without a separate migration-design decision. No migration ledger was found in the inspected runtime source.

### 6.4 Backup and rollback

Before migration:
- establish the actual database file and storage durability behavior;
- stop all writers;
- take a consistent backup using a SQLite-safe backup mechanism (not an uncoordinated file copy while WAL writes may be active);
- verify backup integrity and record its hash/size in restricted operational evidence;
- define restore procedure and operator decision point.

After migration:
- verify database integrity, foreign keys, schema fingerprint and aggregate fence reconciliation;
- do not automatically roll back by deleting new tables if any application process may have observed or written them;
- use a reviewed restore/forward-fix plan. RPO/RTO and backup region remain open.

No backup, database read, lock, migration or restore was performed in this review.

## 7. Existing migration helpers are not a general schema migration framework

The inspected \`legacy_generation_migration.py\` and \`legacy_migration_batch_planner.py\` are pure domain/planning modules. They do not open a database, discover schema, execute migrations or maintain a migration ledger. They cannot be treated as an existing migration runner.

The current \`init_db()\`/\`init_commercial_db()\` startup functions are schema initializers with embedded additive migrations, not the dedicated reviewed migration boundary required by O300-07.

## 8. Proposed migration sequence

| Stage | Work | Gate |
|---|---|---|
| M0 | Fresh whole-repository inventory of user-bearing tables and source fingerprints | Documentation/static only |
| M1 | Confirm actual target DB schema and user-ID source completeness | Separate read-only DB approval |
| M2 | Approve exact DDL, migration metadata, backup and rollback design | Owner approval |
| M3 | Author versioned DDL/migration and read-only readiness code | Separate code/DDL approval |
| M4 | Review and test migration on isolated disposable SQLite fixture | Separate test/isolated DB approval |
| M5 | Execute against any real environment | Separate explicit environment-specific approval |
| M6 | Build concrete adapters and same-session capability builder | Separate implementation approval |
| M7 | Wire runtime and migrate payment workflows | Separate application/production approvals |

No stage implies permission for the next.

## 9. Remaining blockers

1. The actual target database schema and its table presence are unknown; this document uses source declarations only.
2. Actual row counts, invalid IDs, orphan recovery confirmations and fence pre-existence are unknown.
3. Existing-user population cannot be declared complete until a read-only target inventory confirms all expected tables and relationships.
4. Database file location/durability/WAL mode and backup/restore behavior have not been verified.
5. No migration ledger/runner exists in the inspected runtime source.
6. Legal retention/hold/deletion rules remain unresolved; the fence and audit records need category-specific treatment.
7. HMAC key lifecycle and lease timeout bounds remain unresolved.
8. No DDL, migration, adapter or tests are authorized by O300 approval alone.

## 10. Decision and next safe step

G302 identifies a defensible candidate bootstrap rule: union all 24 direct user-ID sources, preserve retained/historical payment users, resolve nullable recovery owners only through exact unique charge linkage, and insert version-zero blocked fences only.

It does **not** establish actual population completeness because no live database was inspected. The next safe step is a separate owner packet requesting narrowly scoped read-only inspection of the selected non-production SQLite database, with no row payloads or user IDs returned—only table presence, schema fingerprints, aggregate counts and orphan/invalid-ID counts.

If no isolated/non-production database is available, do not substitute the Infrlo production database. The user must separately decide whether to create/identify a safe disposable target; no environment creation is implied here.

## 11. Verification record

- Branch: \`integration/final-diagnostic-polling-postgres-2026-12-21\`
- Static tree inventory: 69 Python files; 14 relevant runtime/domain files fetched for schema/writer scanning; full tree was not modified.
- Direct \`user_id\` DDL declarations found in the two inspected storage modules: 24 tables (2 core + 22 commercial).
- Startup path: \`main.py\` calls \`init_db()\` and \`init_commercial_db()\`; those functions currently perform DDL/backfill/migrations.
- No migration ledger or general-purpose migration runner was found in the inspected runtime files.
- No database/Neon/Infrlo read or write, SQL query, test, compile, Actions, Telegram/provider, production, deployment, merge or PR workflow was performed.
