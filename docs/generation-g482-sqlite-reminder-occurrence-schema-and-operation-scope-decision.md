# G482 — SQLite reminder occurrence schema and ExternalOperation scope decision packet

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: 64cd28ae1cb1d0f0a406ba40def7422422db215e
Status: source-backed DDL decision packet; no SQL or migration artifact authored.
Related: G469, G470, G471, G472, G480, G481.

## 1. Purpose

R1 (occurrence-only type contract) and the first R2 (fence-first UoW contract) source slices have been started under the G469 architecture and G481 continuation record. A source/schema incompatibility was found before authoring the SQLite occurrence adapter.

The owner-approved G469 contract requires a reminder ExternalOperation to be user-scoped, with `user_id` matching the occurrence owner and no product `generation_id`. The current SQLite v1 ExternalOperation schema does not permit that shape.

This packet asks for the separate DDL approval required by G469. It does not authorize migration execution.

## 2. Source facts

1. `migrations/sqlite_external_operation_schema_v1.sql` currently constrains OPERATIONAL rows to either:
   - global: `user_id IS NULL AND generation_id IS NULL`; or
   - product-generation-scoped: `user_id IS NOT NULL AND generation_id IS NOT NULL`.
2. The source model now defines the fixed operation type `telegram_reminder_send` and allows this one OPERATIONAL type to carry a positive `user_id` with `generation_id IS NULL`, matching G469.
3. The current SQL CHECK constraint rejects that model shape. The SQLite persistence adapter therefore cannot store the approved reminder operation yet.
4. The parent `external_operations` table is referenced by three existing child tables:
   - `external_operation_identity_aliases`;
   - `external_operation_audit_events`;
   - `external_operation_notifications`.
   Their foreign keys use `ON DELETE RESTRICT` and `ON UPDATE RESTRICT`.
5. The parent table has existing indexes and constraints. A simple `ALTER TABLE ADD COLUMN` cannot change its CHECK constraint. Any migration must preserve every existing operation row, all three child tables and their rows, indexes, triggers, and foreign-key relationships.
6. The current SQLite manifest is at schema version 2. The next source migration key under O480 is proposed as `20261230_003_reminder_occurrence_external_operation_scope`, predecessor 2, resulting version 3.
7. No live or offline database was inspected. No applied schema version is inferred.

## 3. O482-01 — proposed SQLite schema scope

**Recommended option A:** authorize authoring one additive, versioned SQLite migration 2→3 with both of the following changes.

### 3.1 Permit the approved reminder operation scope

Relax only the OPERATIONAL scope CHECK so it preserves the existing cases and adds exactly this case:

- `domain = 'operational'`;
- `operation_type = 'telegram_reminder_send'`;
- `user_id IS NOT NULL`;
- `generation_id IS NULL`.

Keep the existing PRODUCT, PAYMENT, global OPERATIONAL and generation-scoped OPERATIONAL rules unchanged. Keep PAYMENT reference-identity requirements unchanged. Do not add a new ExternalOperation domain.

The migration must rebuild the parent table safely if required by SQLite. It must preserve existing rows and all dependent child data and constraints, recreate all existing indexes/triggers, and verify referential integrity before commit. The exact rebuild mechanics and transactional treatment must be proven in the migration implementation review; do not use destructive shortcuts or silently discard child rows.

### 3.2 Add the occurrence-only `reminder_deliveries` table

Proposed columns:

| Column | Contract |
|---|---|
| `occurrence_id` | Stable UUID text primary key |
| `delivery_key` | Canonical non-empty text, unique, max 256 chars |
| `source_kind` | `user` or `task` |
| `source_id` | Canonical source identifier; user ID text for USER, task ID text for TASK |
| `user_id` | Positive integer owner/fence key |
| `scheduled_at` | Canonical timezone-aware timestamp text |
| `schedule_revision` | Positive integer |
| `task_revision` | NULL for USER; positive integer for TASK |
| `external_operation_id` | Nullable UUID text, unique when present; FK to `external_operations(operation_id)`, RESTRICT on delete/update |
| `occurrence_state` | `active`, `superseded`, or `cancelled` only |
| `created_at`, `updated_at` | Canonical timezone-aware timestamp text |

Required integrity:
- USER rows require `source_id = CAST(user_id AS TEXT)` and `task_revision IS NULL`.
- TASK rows require a non-empty task `source_id` and positive `task_revision`.
- `delivery_key` is unique and is derived from source kind, source identity, scheduled timestamp, schedule revision, and task revision for TASK.
- `external_operation_id` can be set once from NULL; it cannot later be cleared or changed to another operation.
- One ExternalOperation can be linked to at most one occurrence.
- Occurrence identity/snapshot fields are immutable after insert; only occurrence eligibility state, operation link (NULL→UUID), and `updated_at` may change.

The table must not contain provider lease/token/expiry, fencing version, attempt/retry count, dispatch marker, Telegram receipt, delivered/unknown/review state, message body, task title or financial profile. Those remain owned by ExternalOperation or are not persisted.

Suggested indexes:
- bounded due scan on `(occurrence_state, scheduled_at, occurrence_id)`;
- source lookup on `(user_id, source_kind, source_id, schedule_revision, task_revision)`.
The unique constraints above provide delivery-key and operation-link idempotency.

### 3.3 Migration and readiness requirements

- Migration key: `20261230_003_reminder_occurrence_external_operation_scope`.
- Predecessor: schema version 2.
- Result: schema version 3.
- Exact SQL bytes and SHA-256 must be pinned in the manifest/sidecar.
- Migration receipt, schema transition and DDL must be atomic.
- Readiness must verify the new table, required columns/constraints/indexes and supported migration receipt; ordinary startup remains read-only.
- No migration is applied by ordinary startup or by this source change.

## 4. Alternative B

Do not approve this schema scope. Keep reminder dispatch blocked until an alternative design is supplied. The current SQLite v1 scope CHECK cannot store the G469 reminder operation as approved; using PAYMENT, inventing a generation ID, or storing a userless operation would violate the approved architecture.

## 5. Boundaries

Approval of option A would authorize source-controlled DDL/migration artifact authoring and structural tests only. It would not authorize:
- applying migration 2→3 to any database, including a disposable database;
- inspecting or changing production SQLite, PostgreSQL, Neon or Infrlo;
- activating the reminder worker or calling Telegram/provider APIs;
- GitHub Actions, merge, PR completion or deployment;
- PostgreSQL schema changes or adapter enablement.

The exact immutable SQL and checksum will be reviewed as source artifacts. Migration execution remains a separate explicit permission gate.

## 6. Current implementation status

- R1 occurrence DTO: source contract updated; old reminder-owned provider lease/receipt/state interfaces removed.
- R1 tests: authored, not executed.
- R2 domain scope: `telegram_reminder_send` is represented as user-scoped OPERATIONAL without a product generation ID; coordinator has a narrow reminder capability route.
- R2 UoW: backend-neutral purpose/capability/composition contracts and transaction-manager/session entrypoints are present on the integration branch.
- SQLite concrete reminder occurrence/ExternalOperation adapters are not implemented or wired.
- PostgreSQL reminder adapter deliberately fails closed and remains unsupported.
- No source test suite, compile, Actions, database migration, Telegram call, merge or deployment has been run.

**Decision requested:** approve O482-01 option A, or reject/request an alternative. No DDL is authored until this gate is resolved.
