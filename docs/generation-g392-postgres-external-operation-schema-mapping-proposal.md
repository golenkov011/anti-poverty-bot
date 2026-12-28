# G392 — PostgreSQL ExternalOperation schema mapping proposal

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `808cb41b342ed1909b86b19e9971a086dec81025` (G391)  
Тип работы: design-only schema mapping; executable DDL не создавался.

## 1. Цель и граница

G392 переносит смысл SQLite ExternalOperation schema artifact в PostgreSQL 17 design contract, не копируя SQLite DDL механически.

Источники:
- `migrations/sqlite_external_operation_schema_v1.sql`;
- `sqlite_payment_capabilities.py` required tables/columns/indexes/triggers;
- `external_operation.py` domain model/status transitions/HMAC identity;
- `external_operation_repository.py` backend-neutral repository contract;
- PostgreSQL G374 Authorization Fence artifact;
- PostgreSQL G376 schema ledger artifact;
- G377 fingerprint contracts.

**G392 не разрешает писать/исполнять SQL.** Это mapping proposal для последующего owner review. G374/G376 остаются отдельными immutable artifacts; их нельзя копировать или изменять в новой миграции.

## 2. Migration boundary proposal

Current approved PostgreSQL schema lineage:
- schema version 0 → 1: G374 Authorization Fence table, with G376 ledger baseline/manifest.
- proposed next additive transition: schema version 1 → 2 for the four missing ExternalOperation tables, indexes and immutable audit enforcement.

Migration key for the proposed transition is intentionally **unassigned**. Do not assume the generation number is the migration key. Exact key, raw-byte checksum, artifact version and resulting fingerprint must be set only after the design is approved and executable source artifact is authored.

The new migration must not recreate:
- `schema_migrations` (G376);
- `user_authorization_fences` (G374).

It creates only:
- `external_operations`;
- `external_operation_identity_aliases`;
- `external_operation_audit_events`;
- `external_operation_notifications`.

No backfill, legacy-table access or fence seeding is included.

## 3. PostgreSQL type mapping

The mapping below is a proposed type contract. It preserves domain semantics while using native PostgreSQL types where they improve validation. All timestamps remain TEXT initially, consistent with G372's approved decision to preserve existing TEXT timestamp/JSON contracts until a separate canonicalization migration is approved.

### 3.1 external_operations

| Column | Proposed PostgreSQL type | Nullability | Contract |
|---|---|---|---|
| `operation_id` | UUID | NOT NULL, PK | stable operation identity |
| `domain` | TEXT | NOT NULL | product / payment / operational |
| `operation_type` | TEXT | NOT NULL | trimmed, 1..100 chars |
| `provider` | TEXT | NOT NULL | trimmed, 1..80 chars |
| `user_id` | BIGINT | nullable | positive when present; product/payment require it |
| `generation_id` | UUID | nullable | required for product; absent for payment; operational follows exact domain rule |
| `external_reference_hash` | TEXT | nullable | lowercase SHA-256 hex when present |
| `reference_algorithm_version` | TEXT | nullable | 1..40 canonical chars when present |
| `reference_key_version` | TEXT | nullable | 1..80 canonical chars when present |
| `fingerprint_hash` | TEXT | NOT NULL | lowercase SHA-256 hex |
| `fingerprint_schema_version` | BIGINT | NOT NULL | positive |
| `workflow_id` | UUID | nullable | stable chain/workflow correlation |
| `status` | TEXT | NOT NULL | exact eight-value ExternalOperationStatus |
| `attempt_count` | BIGINT | NOT NULL | nonnegative |
| `fencing_version` | BIGINT | NOT NULL | nonnegative |
| `lease_owner` | TEXT | nullable | trimmed, 1..128 chars when present |
| `lease_token` | UUID | nullable | exact lease token |
| `lease_expires_at` | TEXT | nullable | canonical UTC ISO string produced by domain serializer |
| `created_at` | TEXT | NOT NULL | canonical UTC ISO string |
| `envelope_created_at` | TEXT | NOT NULL | canonical UTC ISO string |
| `updated_at` | TEXT | NOT NULL | canonical UTC ISO string |
| `completed_at` | TEXT | nullable | present only for SUCCEEDED |

Required domain constraints:
1. `domain` is exactly `product`, `payment` or `operational`.
2. `operation_type` length 1..100 and `operation_type = btrim(operation_type)`.
3. `provider` length 1..80 and trimmed.
4. `user_id IS NULL OR user_id > 0`.
5. Product requires non-null user_id and generation_id.
6. Payment requires non-null user_id and null generation_id.
7. Operational allows exactly (user_id NULL, generation_id NULL) or (user_id non-null, generation_id non-null).
8. The three external reference identity fields are either all null or all non-null.
9. Payment domain requires all three external reference identity fields non-null.
10. Hashes are lowercase 64-character hexadecimal strings.
11. Reference algorithm/key version lengths and trim rules match the source artifact.
12. Status belongs to the exact eight-value domain.
13. attempt_count and fencing_version are nonnegative BIGINT.
14. CLAIMED/RUNNING require all three lease fields; every other status requires all three lease fields null.
15. SUCCEEDED requires completed_at non-null; all other statuses require it null.

Do not add a generic database trigger that independently changes operation status. State transitions remain controlled by the domain contract and exact compare-and-swap capability methods.

### 3.2 external_operation_identity_aliases

| Column | Proposed PostgreSQL type | Nullability |
|---|---|---|
| `domain` | TEXT | NOT NULL |
| `user_id` | BIGINT | NOT NULL |
| `provider` | TEXT | NOT NULL |
| `operation_type` | TEXT | NOT NULL |
| `external_reference_hash` | TEXT | NOT NULL |
| `reference_algorithm_version` | TEXT | NOT NULL |
| `reference_key_version` | TEXT | NOT NULL |
| `operation_id` | UUID | NOT NULL, FK |
| `created_at` | TEXT | NOT NULL |

Constraints:
- same domain/provider/operation type/hash/version validation as main operation;
- positive user_id;
- composite primary key across domain, user_id, provider, operation_type, external_reference_hash, reference_algorithm_version, reference_key_version;
- FK operation_id → external_operations(operation_id), ON DELETE RESTRICT, ON UPDATE RESTRICT.

The alias row is a versioned HMAC digest. Raw Telegram charge IDs/provider references and HMAC keys must never be stored here.

### 3.3 external_operation_audit_events

| Column | Proposed PostgreSQL type | Nullability |
|---|---|---|
| `event_id` | UUID | NOT NULL, PK |
| `operation_id` | UUID | NOT NULL, FK |
| `domain` | TEXT | NOT NULL |
| `action_code` | TEXT | NOT NULL |
| `prior_status` | TEXT | nullable |
| `resulting_status` | TEXT | NOT NULL |
| `actor_ref_hash` | TEXT | nullable |
| `evidence_ref_hash` | TEXT | nullable |
| `created_at` | TEXT | NOT NULL |

Constraints:
- domain and status values match the main table's exact domains;
- action_code trimmed, 1..80 chars;
- actor/evidence hash nullable or lowercase SHA-256 hex;
- FK operation_id → external_operations(operation_id), ON DELETE RESTRICT, ON UPDATE RESTRICT.

Audit events are append-only. Ordinary UPDATE, DELETE and TRUNCATE must be blocked by PostgreSQL-native trigger enforcement and by the runtime role's missing mutation privileges.

### 3.4 external_operation_notifications

| Column | Proposed PostgreSQL type | Nullability |
|---|---|---|
| `notification_id` | UUID | NOT NULL, PK |
| `operation_id` | UUID | NOT NULL, FK |
| `notification_kind` | TEXT | NOT NULL |
| `recipient_ref_hash` | TEXT | NOT NULL |
| `template_key` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |
| `delivered_at` | TEXT | nullable |
| `delivery_unknown` | BOOLEAN | NOT NULL |

Constraints:
- notification_kind trimmed, 1..80 chars;
- recipient_ref_hash lowercase SHA-256 hex;
- template_key trimmed, 1..100 chars;
- UNIQUE(operation_id, notification_kind);
- FK operation_id → external_operations(operation_id), ON DELETE RESTRICT, ON UPDATE RESTRICT;
- delivered_at non-null implies delivery_unknown = FALSE.

SQLite stores `delivery_unknown` as INTEGER 0/1; PostgreSQL should use native BOOLEAN and the adapter must bind/read Python bool for this column.

## 4. Index mapping

The ten source indexes should be preserved exactly in key order and predicate:

| Index | Table | Key columns | Predicate |
|---|---|---|---|
| `idx_external_operations_status_lease_expires_at_updated_at_operation_id` | external_operations | status, lease_expires_at, updated_at, operation_id | none |
| `idx_external_operations_status_updated_at_operation_id` | external_operations | status, updated_at, operation_id | none |
| `idx_external_operations_domain_status_updated_at_operation_id` | external_operations | domain, status, updated_at, operation_id | none |
| `idx_external_operations_user_id_domain_created_at` | external_operations | user_id, domain, created_at | none |
| `idx_external_operations_workflow_id_where_workflow_id_not_null` | external_operations | workflow_id | workflow_id IS NOT NULL |
| `idx_external_operations_generation_id_domain_status_where_generation_id_not_null` | external_operations | generation_id, domain, status | generation_id IS NOT NULL |
| `idx_external_operation_identity_aliases_operation_id` | external_operation_identity_aliases | operation_id | none |
| `idx_external_operation_audit_events_operation_id_created_at_event_id` | external_operation_audit_events | operation_id, created_at, event_id | none |
| `idx_external_operation_audit_events_created_at_event_id` | external_operation_audit_events | created_at, event_id | none |
| `idx_external_operation_notifications_delivered_at_delivery_unknown_created_at` | external_operation_notifications | delivered_at, delivery_unknown, created_at | none |

The composite primary key on identity aliases and unique operation/kind notification constraint also create their own backing unique indexes. Do not count those as replacements for the ten query indexes.

No additional indexes are proposed until a query-plan review demonstrates a concrete need. Do not add speculative indexes.

## 5. Immutable audit enforcement

The SQLite artifact has BEFORE UPDATE and BEFORE DELETE row triggers for `external_operation_audit_events`. PostgreSQL implementation should preserve and strengthen the same immutability boundary:

- one PostgreSQL trigger function, SECURITY INVOKER (SECURITY DEFINER is not needed);
- fixed function search_path = pg_catalog;
- raise a stable SQLSTATE/domain-safe exception for mutation;
- BEFORE UPDATE OR DELETE FOR EACH ROW trigger;
- BEFORE TRUNCATE FOR EACH STATEMENT trigger (PostgreSQL-specific defense because TRUNCATE does not fire row-level DELETE triggers);
- exact function owner, ACL and trigger linkage included in structural/security manifest.

This yields three PostgreSQL trigger objects for audit immutability (one function + two triggers). It is intentionally not identical in object count to SQLite because PostgreSQL has a separate TRUNCATE operation.

The G376 ledger already has its own immutable trigger function and triggers. Do not reuse the ledger function for audit events without a separate reviewed design: different table-specific error semantics and fingerprint ownership should remain explicit.

Trigger protection is not a defense against table owner/superuser, who can alter/drop triggers. G381 least-privilege role separation is mandatory.

## 6. Foreign-key and deletion policy

The three dependent tables reference `external_operations` with RESTRICT on delete/update. Preserve this exact behavior:
- aliases cannot be silently orphaned or remapped;
- audit events cannot be deleted through parent cascade;
- notifications cannot be erased by operation deletion;
- operation IDs remain immutable.

Do not add a foreign key from `external_operations.user_id` to a user profile table. The current schema intentionally supports operational operations with nullable user_id and account lifecycle deletion while retaining external-operation evidence.

Do not add CASCADE. Any future archival/purge policy requires separate retention/legal review and owner approval.

## 7. Timestamp and UUID mapping risks

- Domain values are Python UUID objects; native PostgreSQL UUID columns are proposed for operation_id, generation_id, workflow_id, lease_token, event_id and notification_id.
- Adapter must convert database UUID values back to UUID domain objects consistently.
- Timestamps remain TEXT initially to match G372 and SQLite artifact representation. Domain layer already requires timezone-aware datetimes and serializes ExternalOperation timestamps to UTC with microseconds and `Z`.
- PostgreSQL adapter must use the exact same serializer/parser; no lexical ordering assumptions over mixed timezone strings.
- Do not silently convert TEXT timestamps to TIMESTAMPTZ in this migration. That would be a separate data/schema migration.
- BIGINT fields must map to Python int and preserve signed-64-bit bounds.

## 8. Structural fingerprint impact

G377-R2 v1 pins exactly two tables: `user_authorization_fences` and `schema_migrations`. It must remain unchanged for that two-object baseline.

The proposed ExternalOperation schema requires a new fingerprint scope/version that includes:
- 4 new tables and their ordered columns/types/nullability;
- all named PK/UNIQUE/CHECK/FK constraints and actions;
- 10 secondary indexes including exact predicates;
- audit trigger function source/config/owner/ACL;
- 3 audit trigger objects (UPDATE, DELETE, TRUNCATE);
- absence of unexpected triggers/indexes/constraints;
- schema identity and object ownership.

Do not expand the G377-R2 v1 inventory in place. Create a separate versioned contract and golden object inventory after the PostgreSQL DDL is authored and PostgreSQL 17 catalog deparse behavior is tested.

G381 security readiness remains separate: fingerprint match does not prove grants, ownership or role membership safety.

## 9. PostgreSQL 17 test matrix required before acceptance

### Table/constraint tests
- all four tables create with exact column order and types;
- UUID invalid text is rejected by native UUID type;
- all domain/status/hash/length/trim constraints reject invalid values;
- product/payment/operational user_id and generation_id combinations are exact;
- payment requires all external reference digest fields;
- claimed/running require all lease fields, other statuses forbid them;
- succeeded/completed_at coupling is exact;
- alias composite uniqueness prevents remapping;
- notification operation/kind uniqueness is exact;
- all three dependent FKs use RESTRICT and prevent parent delete/update.

### Index tests
- all ten indexes exist, valid and ready;
- key order and partial predicates match;
- no unexpected indexes exist within the fingerprint scope.

### Audit immutability tests
- UPDATE audit event fails;
- DELETE audit event fails;
- TRUNCATE audit table fails;
- normal operation insert succeeds;
- operation status transitions remain mutable through capability CAS;
- runtime role cannot alter/drop triggers or function.

### Repository semantics tests
- prepare-or-get idempotent for same identity and fingerprint;
- same identity + different fingerprint conflicts;
- aliases from multiple retained HMAC key versions resolve to one operation;
- alias cannot be remapped;
- claim/transition requires exact status + lease token + fencing version;
- rowcount mismatch fails and audit is not appended;
- operation state and audit append are atomic;
- expired CLAIMED requires proof provider call never started;
- expired RUNNING becomes UNKNOWN;
- reconciliation requires complete verifier-issued exact identity evidence;
- unresolved operation scans are bounded and deterministic;
- readiness fails closed on any missing or unexpected object.

### Security tests
- runtime cannot INSERT/UPDATE/DELETE/TRUNCATE audit events;
- runtime cannot CREATE/ALTER/DROP schema objects;
- runtime cannot mutate schema_migrations;
- no PUBLIC grants bypass intended restrictions;
- table/function owners are dedicated NOLOGIN owner, not runtime;
- no unexpected SECURITY DEFINER function.

Fake-driver tests are useful for adapter branching but do not replace PostgreSQL 17 integration tests.

## 10. Explicit unresolved decisions

- Exact target database, schema, role names and backup/recovery plan remain unapproved.
- Whether operation_id and related IDs use native UUID or TEXT requires final adapter compatibility review; UUID is the preferred design proposal.
- Exact named constraint inventory and CHECK expression golden values require PostgreSQL 17 DDL execution on an approved disposable target.
- Exact migration key and checksum cannot be assigned before executable immutable SQL bytes exist.
- Exact fingerprint v2 canonical serialization and digest vectors remain a separate G377 amendment.
- Exact owner/runtime/executor grants remain blocked on G381 plus complete runtime SQL matrix.
- Notification worker callsites and process/credential isolation require separate caller review.

## 11. Safety boundary

- No executable PostgreSQL DDL or migration was created.
- No SQLite artifact was changed.
- No migration key, checksum or receipt was assigned.
- No Neon/PostgreSQL connection or catalog inspection occurred.
- No database object, role, grant, seed, runtime setting, payment setting, merge, PR or deployment was changed.
- No tests or GitHub Actions were run.

## 12. Verdict and next step

The SQLite ExternalOperation schema has a coherent domain contract and a fixed object inventory. PostgreSQL can preserve it, but it requires a new PG-specific schema artifact and a new fingerprint scope; G374/G376 and G377-R2 v1 are insufficient on their own.

Next safe step G393: adversarially review this mapping against the backend-neutral repository contract and SQLite adapter SQL, focusing on type conversion, FK semantics, operation CAS, audit immutability and index completeness. G393 remains design review only; any DDL implementation still requires separate owner approval.
