# G48 — repository-wide static SQL callsite inventory and ownership reconciliation

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source audit; no tests, Actions, DB connections, DDL, data reads, migration, deployment or PR workflow changes.

## 1. Scope and evidence

Рекурсивное дерево GitHub branch inspected. В snapshot обнаружено:
- 25 production Python modules;
- 30 Python test modules;
- 5 JSON architecture/manifests;
- 1 workflow YAML, pytest.ini;
- отдельные `.sql` migration files отсутствуют в tree snapshot.

Все 25 production Python modules и 30 test modules fetched from the target branch. Static scan for SQL/DDL keywords and table references was performed across these source files. This is source-level evidence only; it is not runtime SQL tracing and cannot prove that all dynamically generated statements or externally provisioned objects have been discovered.

Key source blobs:
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`
- `commercial_storage.py`: `b0a823cebfc5ed294a3828258175a1f857768c2e`
- `tools/generation_profiler.py`: `45b41119ffbf953a2ca720131ef499d85f626a8e`
- `tests/test_commercial_storage.py`: `f9cfeb133b3a77c2600144a380d71e53f92339d3`
- `tests/test_postgres_integration.py`: `a5f09c7499cfe40c19d5d898bd32f70011e9590d`
- `tests/test_storage.py`: `e906571bcaa0863135889d7446ce16b87f1d3284`
- `tests/test_storage_backend.py`: `268dd7960bafb43180e41ee9f3309c881ae57449`
- `tests/test_generation_profiler.py`: `d8548af4e8df7783324054bc31f74cd3df5369e8`
- `tests/test_diagnostic_restart.py`: `076690b047c758069e5a2092a5e444aab19447cc`

Architecture manifests reconciled:
- `docs/generation-function-table-manifest.json`: `557acb4f11775682713730859655586932706a3d`
- `docs/generation-callsite-manifest.json`: `964a8dd83d868fbe645a7cd2c35bd2814cb59230`
- `docs/generation-g24-table-coverage-gap-report.json`: `976e526e05a0198c7071f1cc4e15b455e69f9308`
- `docs/generation-g25-table-ownership-manifest.json`: `d2ca5a3b53655f27f58bd1c3bd99ab20b9d7e355`
- `docs/generation-external-side-effect-manifest.json`: `56ce8b748ce5b37a0038f0b01be27cca9048ce07`

## 2. Executive findings

1. Direct application SQL/DDL is concentrated in `storage.py` and `commercial_storage.py`.
2. `tools/generation_profiler.py` contains read-only metadata and aggregate profiling SQL; it is a tooling boundary, not a product repository adapter. It must remain read-only and use explicitly injected connections.
3. Other production Python modules use storage APIs / repository Protocols; no direct SQL statement pattern was found in the remaining production modules in this scan. Existing G12/G13 callsite manifests remain the more detailed caller/API mapping.
4. Test SQL is concentrated in SQLite/PostgreSQL integration/storage tests and profiler tests. Those statements mostly create synthetic fixtures and validate behavior; they are not production DDL.
5. The function-table manifest covers 119 module-level functions (17 in `storage.py`, 102 in `commercial_storage.py`) and 200 function-to-table associations. This is not a full call graph or generation-fence proof.
6. G24 reports 26 distinct table names because it includes `user_answers_v2`, a dynamically named intermediate table in SQLite legacy money-schema rebuild. It is not a steady-state product table.
7. G47's 25 declared persistent table count (2 core + 23 commercial) is consistent with DDL declarations; G25/G24's 26 current names additionally count the migration staging object `user_answers_v2`. This discrepancy is now explicitly reconciled, not an unexplained count mismatch.
8. G25 has 37 ownership entries: 26 current/source-derived names plus 11 proposed new objects. These classifications are provisional; a status label `confirmed` inside the proposal is not evidence of a separate owner approval.

## 3. Current/source-derived table inventory (26 names)

The following 26 names reconcile the function-table manifest and G25 source inventory. The first 25 are steady-state table declarations; `user_answers_v2` is a migration-only intermediate object.

| Table | Provisional class | SQL/source role | Manifest status / caveat |
|---|---|---|---|
| `user_answers` | PRODUCT | Core diagnostic profile | Current persistent table |
| `user_answers_v2` | PRODUCT / migration quarantine | Temporary SQLite rebuild table for legacy money migration | Not a steady-state table; inspect leftover object after interrupted migration |
| `diagnostic_progress` | PRODUCT | Unfinished diagnostic progress | Current persistent table |
| `financial_snapshots` | PRODUCT | Completed diagnostic snapshots | Current persistent table |
| `action_plan_revisions` | PRODUCT | Plan revision history | Current persistent table |
| `plan_diagnostic_links` | PRODUCT | Plan-to-diagnostic snapshot links | Current persistent table |
| `action_tasks` | PRODUCT | User action tasks | Current persistent table; G24 overlap warning resolved by semantic ownership |
| `task_schedule_events` | PRODUCT | Task schedule change history | Current persistent table |
| `task_reminders` | PRODUCT | Per-task reminder schedule | Current persistent table; G24 overlap warning resolved by semantic ownership |
| `user_reminders` | PRODUCT | User reminder preferences/schedule | Current persistent table; G24 overlap warning resolved by semantic ownership |
| `expense_breakdowns` | PRODUCT | Saved expense analysis report with expiry | Current persistent table |
| `ai_consents` | CONSENT_EVIDENCE candidate / quarantine | Mutable AI consent projection | Not append-only; must not be treated as canonical evidence ledger |
| `privacy_acceptances` | CONSENT_EVIDENCE candidate | Current privacy acceptance projection | One-row-per-user projection; historical event completeness not proven |
| `terms_acceptances` | CONSENT_EVIDENCE candidate | Current terms acceptance projection | One-row-per-user projection; historical event completeness not proven |
| `payments` | PAYMENT | Payment records/charge state | Payment bounded context |
| `payment_intents` | PAYMENT | Invoice and checkout intent | Payment bounded context |
| `payment_recovery_confirmations` | PAYMENT | Payment/auto-renew recovery review | Payment bounded context |
| `payment_user_locks` | PAYMENT / OPERATIONAL boundary | Per-user checkout serialization lock | Concurrency infrastructure; confirm retention separately |
| `confirmed_payment_reviews` | PAYMENT | Admin-confirmed payment review evidence | Payment bounded context |
| `telegram_payment_events` | PAYMENT | Durable Telegram payment event inbox | Payment bounded context |
| `telegram_subscription_chains` | PAYMENT | Telegram recurring subscription chain ledger | Payment bounded context |
| `subscription_cancel_confirmations` | PAYMENT | Admin cancellation confirmation | Payment bounded context |
| `subscriptions` | PAYMENT | Entitlement/renewal projection | G24 overlap warning resolved: payment-owned; product code reads entitlement |
| `ai_usage` | MIXED_QUARANTINE | User quota + provider cost aggregate | Blocked until per-generation quota/global provider spend split approved |
| `ai_requests` | MIXED_QUARANTINE | AI request reservation/status/cost ledger | Blocked until ownership, deletion, and accounting identity split approved |
| `ai_request_reconciliation_confirmations` | MIXED_QUARANTINE | Admin AI reconciliation review | Preserve unresolved evidence; owner/retention mapping unresolved |

The exact 25 steady-state declarations are the two `storage.py` tables plus 23 `commercial_storage.py` tables. The extra 26th name is the temporary migration object `user_answers_v2` found in the function/table mapping.

## 4. Proposed new objects (11 names)

G25 also contains 11 proposed objects; these are not currently declared in the production schema modules and must not be mistaken for existing tables:

| Proposed object | Provisional class | Status / dependency |
|---|---|---|
| `user_data_generations` | OPERATIONAL | New; G34 lifecycle decision |
| `generation_user_locks` | OPERATIONAL | New; shared lifecycle mutex |
| `generation_operations` | OPERATIONAL | New; lifecycle journal |
| `generation_operation_steps` | OPERATIONAL | New; lifecycle step journal |
| `generation_operation_audit` | OPERATIONAL | New; lifecycle audit |
| `generation_notification_outbox` | OPERATIONAL | New; notification intent/outbox |
| `external_deletion_ledger_or_tombstones` | OPERATIONAL | New; D-01 external deletion replay/provider decision |
| `immutable_consent_evidence_ledger` | CONSENT_EVIDENCE | New; D-03 approval |
| `external_operations` | OPERATIONAL | New; external side-effect journal |
| `external_operation_audit` | OPERATIONAL | New; external-operation audit |
| `external_operation_notifications` | OPERATIONAL | New; durable notification intent ledger |

G25 total = 37 entries = 26 source-derived names (including staging) + 11 proposed objects. This arithmetic is consistent. It does not mean all 37 objects exist or are approved for DDL.

G42's global provider accounting design also requires a dedicated durable accounting ledger/budget bucket. Its exact physical table names are not represented as a separate approved set in the above 11-object list and must be reconciled in a future schema proposal after D-02. Do not silently assume `ai_usage` is an acceptable substitute.

## 5. Direct SQL and DDL locations

### Production

**`storage.py`**
- `_sqlite_create_user_table`: dynamic CREATE TABLE for `user_answers`;
- `_migrate_sqlite_money_schema`: introspects `user_answers`, creates temporary `user_answers_v2`, copies data, drops old table and renames staging table; checks custom indexes/triggers and table metadata;
- `_migrate_postgres_money_schema`: reads `information_schema.columns`, validates legacy values, renames money columns and changes type/default/nullability;
- `init_db`: creates `user_answers` and `diagnostic_progress`, then calls money migration;
- CRUD methods: read/write/delete `user_answers` and `diagnostic_progress`.

**`commercial_storage.py`**
- `init_commercial_db`: declares 23 tables and 9 named indexes; runs task-reminder backfill and additive ALTER/UPDATE operations;
- CRUD/query functions cover product plans/tasks/reminders/snapshots/expense report, consent projections, AI request/usage/reconciliation, payments/intents/subscriptions/Telegram payment events and chains;
- SQLite and PostgreSQL metadata inspection branches differ; current initializer still mixes schema creation, migration, backfill and commit in one startup path.

**`tools/generation_profiler.py`**
- SQLite: read-only catalog metadata (`sqlite_master`, PRAGMA table/index/FK metadata) and aggregate profiling queries;
- PostgreSQL: read-only catalog metadata (`pg_class`, `pg_attribute`, `pg_constraint`, `pg_trigger`, `pg_index`, namespaces) and aggregate profiling queries;
- checker enforces SQLite query_only mode; no DDL path is intended. Its generic table/column identifiers must remain allow-listed and safely quoted. It is a profiling tool, not a migration runner.

No standalone SQL migration file was found in the repository tree snapshot. The workflow YAML does not define schema DDL.

### Tests

SQL/DDL fixture statements occur in:
- `tests/test_commercial_storage.py`;
- `tests/test_postgres_integration.py`;
- `tests/test_storage.py`;
- `tests/test_storage_backend.py`;
- `tests/test_diagnostic_restart.py`;
- `tests/test_generation_profiler.py`.

These tests construct synthetic SQLite/PostgreSQL tables, exercise migration compatibility, assert deletion and payment behavior, or mock read-only profiler catalogs. They are test fixtures and not additional production schema declarations. `tests/test_generation_profiler.py` deliberately uses synthetic names such as `customer_records`, `duplicate_rows`, `surprise_table`, `sample`, and `users`; these must not be added to product manifests.

## 6. G24 overlap reconciliation

G24 identified five tables that appeared under multiple function classification labels:
- `action_tasks`;
- `task_reminders`;
- `user_reminders`;
- `ai_usage`;
- `subscriptions`.

Reconciliation:
- `action_tasks`, `task_reminders`, `user_reminders`: product-owned records. Their classification as PAYMENT in some function rows reflects that the initializer or a payment-adjacent function touches them; it does not change data ownership.
- `subscriptions`: payment-owned entitlement/renewal state. Product feature gates consume the entitlement; they do not own the underlying recurring payment chain.
- `ai_usage`: remain MIXED_QUARANTINE. It currently combines user-period quota and provider spend counters, which must be separated under G42/D-02 before lifecycle deletion or global spend accounting can be safe.

This resolves the semantic ambiguity for three product tables and the payment entitlement table at proposal level. It does not authorize migration or remove the AI quarantine.

## 7. Nine named indexes

The source declaration scan found:
- `idx_subscription_chains_user_state`;
- `idx_subscription_chains_user_payload`;
- `idx_subscription_chains_last_charge`;
- `idx_telegram_payment_events_status_received`;
- `idx_task_schedule_events_user_task`;
- `idx_action_plan_revisions_previous` (unique partial);
- `idx_plan_diagnostic_links_user`;
- `idx_task_reminders_due`;
- `idx_action_tasks_supersedes` (unique partial).

This list excludes implicit PK/UNIQUE indexes and SQLite autoindexes. A future backend-specific manifest must also inventory constraints, FK actions, CHECKs, defaults, triggers, views, and expression/partial index predicates.

## 8. Backend and startup migration risks

- Core profile schema has different SQLite and PostgreSQL migration mechanics.
- SQLite money migration uses a temporary table and destructive drop/rename sequence; an interrupted run may leave `user_answers_v2` or another partial state. G46 readiness must detect this as PARTIAL_MIGRATION/DRIFT, not silently clean it.
- PostgreSQL money migration alters columns in place; migration history/checksum and transaction recovery are not yet unified with SQLite.
- `init_commercial_db` currently combines CREATE TABLE, CREATE INDEX, ALTER TABLE, UPDATE/backfill and commit. This is a startup mutation path, not a versioned migration system.
- The current code has no unified physical schema registry/checksum gate.
- No proof exists yet that every schema object has identical logical invariants across SQLite and PostgreSQL.
- No actual database was queried during G48; all findings are source inspection only.

## 9. Manifest completeness status

**Static SQL callsite coverage:** broad repository-wide Python scan completed for this branch snapshot.

**Physical schema manifest:** NOT COMPLETE.

Reasons:
1. Runtime-generated SQL and dynamic table names cannot be fully resolved by regex scan alone.
2. External/provisioned database objects and any schema drift are not visible in source.
3. Implicit indexes and all constraint definitions still need a canonical backend-specific extraction/manifest.
4. Ownership/retention decisions for AI and consent/payment boundaries remain open.
5. Proposed global provider accounting objects are not yet concretely mapped.
6. The current G25 `confirmed` label is not an owner approval artifact.
7. Legacy migration crash/recovery and schema-registry bootstrap still need implementation design and approval.

## 10. Required next work

G49 — construct backend-specific logical schema manifest drafts from the exact DDL branches:
- capture all column types/nullability/defaults/PK/UNIQUE/FK/CHECK constraints;
- capture all nine named indexes and all implicit/constraint-backed indexes;
- document SQLite and PostgreSQL differences;
- classify `user_answers_v2` as transient migration artifact, never a steady-state table;
- include expected absence/presence rules for migration staging objects;
- separate current source schema from proposed generation foundation and AI global accounting;
- mark all uncertain semantics as blocked/review;
- cross-reference G46 readiness result codes.

Do not create a migration runner, modify init routines, execute SQL, inspect live DBs, run tests/Actions, or deploy as part of G49.

## 11. Restrictions retained

- No production/main/Infrlo/Neon production changes or service operations.
- No DB connections, SQL execution, DDL/DML, backfill or schema switch.
- No tests or GitHub Actions before 1 Jan absent separate explicit permission.
- No PR merge/retarget/close/Draft status change.
- No paid service or billing changes; no secrets access.
- No migration of old Infrlo SQLite data.
- No deletion, freezing or deferral of agreed product functionality.
- G34 and D-01/D-02/D-03/D-05/D-08/D-09/D-10 remain unresolved prerequisites as applicable.
