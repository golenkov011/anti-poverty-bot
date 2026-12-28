# G396 — PostgreSQL 17 structural fingerprint v2 contract

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G377, G377-R1/R2/R3, G378, G381 and G395
Scope: source-derived design contract only; no database access, implementation or execution.

## 1. Purpose and status

G396 replaces the incomplete two-table G377 fingerprint proposal with a versioned contract covering the exact immutable migration artifacts currently present in the approved source chain:

- G374: `user_authorization_fences`;
- G376: `schema_migrations` and `reject_schema_migrations_mutation()`;
- G395: four ExternalOperation tables and `reject_external_operation_audit_event_mutation()`.

The supported server major is PostgreSQL 17, owner-approved in G377-R3. This contract does not select a target database, schema, provider, host, role name or disposable instance.

**Status: DESIGN_CONTRACT_ONLY — NOT IMPLEMENTED — NOT AUTHORIZED FOR DATABASE ACCESS OR EXECUTION.**

G396 resolves the source-level contract gaps around scope, canonical serialization, object identity, inventory, typed errors and comparison. It deliberately does not fabricate PostgreSQL 17 catalog-deparsed CHECK-expression golden values. Those values require a separately approved disposable PostgreSQL 17 target and are an explicit implementation gate.

G377-R2 remains the historical v1 two-table inventory. G396 v2 is a new format and must not silently reinterpret or mutate v1 fingerprints.

## 2. Normative source artifacts and immutable identities

The collector's expected schema is derived from these exact files, not from an application connection or an assumed live database:

| Generation | Artifact | Expected identity |
|---|---|---|
| G374 | `migrations/postgres_user_authorization_fence_v1.sql` | key `g374_user_authorization_fence`, schema version 1 |
| G376 | `migrations/postgres_schema_migrations_ledger_v1.sql` | bootstrap ledger at baseline version 0 |
| G395 | `migrations/postgres_external_operation_schema_v2.sql` | key `g395_external_operation_schema`, predecessor 1, schema version 2 |
| G395 | `migrations/postgres_migration_manifest_v2.json` | manifest chain 0 → 1 → 2 |

Expected raw-byte SHA-256 values:

- G374 SQL: `e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f`.
- G376 ledger SQL: `ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57`.
- G395 SQL: `d907fe6047d8675c00432944f5f305278232a98c2b0ac1faf1d343b0b8145e3a`.
- G395 manifest v2: `c9ac79cf340de4443742f8e9b1c41d73f9fa9aa063bd24463a8646a970be5509`.

These hashes identify source artifacts. They are not hashes of a live database fingerprint and do not prove that any migration was executed.

## 3. Exact v2 scope

### 3.1 Object inventory

The v2 collector covers exactly the following migration-managed objects:

- 6 ordinary permanent tables;
- 57 named table constraints;
- 18 indexes total, including constraint-backed indexes;
- 2 zero-argument PL/pgSQL trigger functions;
- 4 triggers.

The count is a contract cross-check: G374 contributes 1 table and 7 constraints; G376 contributes 1 table and 6 constraints; G395 contributes 4 tables and 44 constraints. G395 contributes 10 secondary indexes. The complete constraint-backed index inventory contributes 8 indexes, for 18 total.

This is a scoped inventory, not a claim that the entire approved schema contains only six tables. Unrelated application objects are outside this fingerprint version unless a later approved generation adds them. However, an unexpected object attached to one of the six fingerprinted tables, or an ambiguous same-name function/trigger target, is a mismatch.

### 3.2 Tables and ordered columns

All relations must be ordinary permanent tables, not partitioned, foreign, temporary or unlogged. RLS enabled and forced must both be false. No inheritance or partition children are permitted. No column may have a default, generated/identity attribute or explicit non-default collation unless a later version explicitly adds one.

Type identities below are PostgreSQL catalog identities, not user-supplied type spelling: BIGINT = `pg_catalog.int8`, BOOLEAN = `pg_catalog.bool`, TEXT = `pg_catalog.text`, UUID = `pg_catalog.uuid`.

#### `user_authorization_fences` (G374)

| Ordinal | Column | Type | NOT NULL |
|---:|---|---|---|
| 1 | user_id | pg_catalog.int8 | yes |
| 2 | authorization_version | pg_catalog.int8 | yes |
| 3 | dispatch_blocked | pg_catalog.bool | yes |
| 4 | reason | pg_catalog.text | no |
| 5 | updated_at | pg_catalog.text | yes |

Constraints:
- PK: `pk_user_authorization_fences` on `(user_id)`.
- CHECK: `ck_user_authorization_fences_user_id_positive`.
- CHECK: `ck_user_authorization_fences_version_nonnegative`.
- CHECK: `ck_user_authorization_fences_reason`.
- CHECK: `ck_user_authorization_fences_initial_state`.
- CHECK: `ck_user_authorization_fences_transition_state`.
- CHECK: `ck_user_authorization_fences_reason_matches_block`.

Expected index: unique valid/ready btree primary-key index backing `pk_user_authorization_fences`, key `user_id`, no INCLUDE, predicate or expression.

#### `schema_migrations` (G376)

| Ordinal | Column | Type | NOT NULL |
|---:|---|---|---|
| 1 | migration_key | pg_catalog.text | yes |
| 2 | checksum | pg_catalog.text | yes |
| 3 | applied_at | pg_catalog.text | yes |
| 4 | schema_version | pg_catalog.int8 | yes |

Constraints:
- PK: `pk_schema_migrations` on `(migration_key)`.
- UNIQUE: `uq_schema_migrations_schema_version` on `(schema_version)`.
- CHECK: `ck_schema_migrations_key`.
- CHECK: `ck_schema_migrations_checksum`.
- CHECK: `ck_schema_migrations_applied_at_utc`.
- CHECK: `ck_schema_migrations_schema_version_positive`.

Expected indexes: unique valid/ready btree PK index backing `pk_schema_migrations`, key `migration_key`; and unique valid/ready btree index backing `uq_schema_migrations_schema_version`, key `schema_version`. Neither may have INCLUDE columns, predicates or expression keys.

#### `external_operations` (G395)

| Ordinal | Column | Type | NOT NULL |
|---:|---|---|---|
| 1 | operation_id | pg_catalog.uuid | yes |
| 2 | domain | pg_catalog.text | yes |
| 3 | operation_type | pg_catalog.text | yes |
| 4 | provider | pg_catalog.text | yes |
| 5 | user_id | pg_catalog.int8 | no |
| 6 | generation_id | pg_catalog.uuid | no |
| 7 | external_reference_hash | pg_catalog.text | no |
| 8 | reference_algorithm_version | pg_catalog.text | no |
| 9 | reference_key_version | pg_catalog.text | no |
| 10 | fingerprint_hash | pg_catalog.text | yes |
| 11 | fingerprint_schema_version | pg_catalog.int8 | yes |
| 12 | workflow_id | pg_catalog.uuid | no |
| 13 | status | pg_catalog.text | yes |
| 14 | attempt_count | pg_catalog.int8 | yes |
| 15 | fencing_version | pg_catalog.int8 | yes |
| 16 | lease_owner | pg_catalog.text | no |
| 17 | lease_token | pg_catalog.uuid | no |
| 18 | lease_expires_at | pg_catalog.text | no |
| 19 | created_at | pg_catalog.text | yes |
| 20 | envelope_created_at | pg_catalog.text | yes |
| 21 | updated_at | pg_catalog.text | yes |
| 22 | completed_at | pg_catalog.text | no |

Constraints:
- PK: `pk_external_operations` on `(operation_id)`.
- CHECK: `ck_external_operations_domain`.
- CHECK: `ck_external_operations_operation_type`.
- CHECK: `ck_external_operations_provider`.
- CHECK: `ck_external_operations_user_id_positive`.
- CHECK: `ck_external_operations_fingerprint_hash`.
- CHECK: `ck_external_operations_fingerprint_schema_version`.
- CHECK: `ck_external_operations_external_reference_hash`.
- CHECK: `ck_external_operations_reference_algorithm_version`.
- CHECK: `ck_external_operations_reference_key_version`.
- CHECK: `ck_external_operations_status`.
- CHECK: `ck_external_operations_attempt_count`.
- CHECK: `ck_external_operations_fencing_version`.
- CHECK: `ck_external_operations_lease_owner`.
- CHECK: `ck_external_operations_domain_user`.
- CHECK: `ck_external_operations_domain_generation`.
- CHECK: `ck_external_operations_reference_identity_all_or_none`.
- CHECK: `ck_external_operations_payment_reference_required`.
- CHECK: `ck_external_operations_lease_state`.
- CHECK: `ck_external_operations_completed_at`.

#### `external_operation_identity_aliases` (G395)

| Ordinal | Column | Type | NOT NULL |
|---:|---|---|---|
| 1 | domain | pg_catalog.text | yes |
| 2 | user_id | pg_catalog.int8 | yes |
| 3 | provider | pg_catalog.text | yes |
| 4 | operation_type | pg_catalog.text | yes |
| 5 | external_reference_hash | pg_catalog.text | yes |
| 6 | reference_algorithm_version | pg_catalog.text | yes |
| 7 | reference_key_version | pg_catalog.text | yes |
| 8 | operation_id | pg_catalog.uuid | yes |
| 9 | created_at | pg_catalog.text | yes |

Constraints:
- PK: `pk_external_operation_identity_aliases` on ordered key `(domain, user_id, provider, operation_type, external_reference_hash, reference_algorithm_version, reference_key_version)`.
- CHECK: `ck_external_operation_identity_aliases_domain`.
- CHECK: `ck_external_operation_identity_aliases_user_id_positive`.
- CHECK: `ck_external_operation_identity_aliases_provider`.
- CHECK: `ck_external_operation_identity_aliases_operation_type`.
- CHECK: `ck_external_operation_identity_aliases_reference_hash`.
- CHECK: `ck_external_operation_identity_aliases_algorithm_version`.
- CHECK: `ck_external_operation_identity_aliases_key_version`.
- FK: `fk_external_operation_identity_aliases_operation`, ordered local column `operation_id` references `external_operations(operation_id)`, ON DELETE RESTRICT, ON UPDATE RESTRICT.

#### `external_operation_audit_events` (G395)

| Ordinal | Column | Type | NOT NULL |
|---:|---|---|---|
| 1 | event_id | pg_catalog.uuid | yes |
| 2 | operation_id | pg_catalog.uuid | yes |
| 3 | domain | pg_catalog.text | yes |
| 4 | action_code | pg_catalog.text | yes |
| 5 | prior_status | pg_catalog.text | no |
| 6 | resulting_status | pg_catalog.text | yes |
| 7 | actor_ref_hash | pg_catalog.text | no |
| 8 | evidence_ref_hash | pg_catalog.text | no |
| 9 | created_at | pg_catalog.text | yes |

Constraints:
- PK: `pk_external_operation_audit_events` on `(event_id)`.
- CHECK: `ck_external_operation_audit_events_domain`.
- CHECK: `ck_external_operation_audit_events_action_code`.
- CHECK: `ck_external_operation_audit_events_prior_status`.
- CHECK: `ck_external_operation_audit_events_resulting_status`.
- CHECK: `ck_external_operation_audit_events_actor_ref_hash`.
- CHECK: `ck_external_operation_audit_events_evidence_ref_hash`.
- FK: `fk_external_operation_audit_events_operation`, ordered local column `operation_id` references `external_operations(operation_id)`, ON DELETE RESTRICT, ON UPDATE RESTRICT.

#### `external_operation_notifications` (G395)

| Ordinal | Column | Type | NOT NULL |
|---:|---|---|---|
| 1 | notification_id | pg_catalog.uuid | yes |
| 2 | operation_id | pg_catalog.uuid | yes |
| 3 | notification_kind | pg_catalog.text | yes |
| 4 | recipient_ref_hash | pg_catalog.text | yes |
| 5 | template_key | pg_catalog.text | yes |
| 6 | created_at | pg_catalog.text | yes |
| 7 | delivered_at | pg_catalog.text | no |
| 8 | delivery_unknown | pg_catalog.bool | yes |

Constraints:
- PK: `pk_external_operation_notifications` on `(notification_id)`.
- CHECK: `ck_external_operation_notifications_kind`.
- CHECK: `ck_external_operation_notifications_recipient_hash`.
- CHECK: `ck_external_operation_notifications_template_key`.
- UNIQUE: `uq_external_operation_notifications_operation_kind` on ordered key `(operation_id, notification_kind)`.
- FK: `fk_external_operation_notifications_operation`, ordered local column `operation_id` references `external_operations(operation_id)`, ON DELETE RESTRICT, ON UPDATE RESTRICT.
- CHECK: `ck_external_operation_notifications_delivery_state`.

### 3.3 Exact G395 secondary index inventory

All are ordinary btree indexes, valid and ready, non-unique, non-primary, with no INCLUDE columns. Key order is significant.

| Index | Table | Ordered key columns | Predicate |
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

Additionally, the eight constraint-backed indexes are: `pk_user_authorization_fences`; `pk_schema_migrations`; `uq_schema_migrations_schema_version`; `pk_external_operations`; `pk_external_operation_identity_aliases`; `pk_external_operation_audit_events`; `pk_external_operation_notifications`; and `uq_external_operation_notifications_operation_kind`. Each is unique, valid and ready, uses btree, has the exact ordered key columns declared by its owning constraint, and has no INCLUDE columns, predicate or expression key. The index name must match the backing constraint name exactly. They are not interchangeable with standalone indexes.

For every index, capture access method, unique/primary flags, validity/readiness, ordered key attributes, key-vs-INCLUDE boundary, per-key collation/opclass/order/null-order metadata, expression slots and predicate. Unexpected expression keys, INCLUDE columns, predicates, invalid/not-ready state, or extra indexes on any of the six tables are a mismatch.

### 3.4 Foreign keys

Exactly three G395 foreign keys are expected, all referencing `external_operations(operation_id)` in the same approved schema, with ON DELETE RESTRICT and ON UPDATE RESTRICT. Match ordered local and referenced columns, match type, validation, deferrability and initial-deferred flags. No other FK is expected on the six tables.

### 3.5 Functions and triggers

Exactly two expected function identities, each zero-argument, PL/pgSQL, return type `pg_catalog.trigger`, SECURITY INVOKER, non-strict, volatile, parallel unsafe, with exactly one function configuration entry `search_path=pg_catalog`:

1. `<approved_schema>.reject_schema_migrations_mutation()`
   - source body:
     ```sql
     BEGIN
         RAISE EXCEPTION 'schema_migrations receipts are immutable'
             USING ERRCODE = '55000';
     END;
     ```
   - triggers on `schema_migrations`:
     - `trg_schema_migrations_no_row_mutation`: BEFORE UPDATE OR DELETE, FOR EACH ROW;
     - `trg_schema_migrations_no_truncate`: BEFORE TRUNCATE, FOR EACH STATEMENT.

2. `<approved_schema>.reject_external_operation_audit_event_mutation()`
   - source body:
     ```sql
     BEGIN
         RAISE EXCEPTION 'external_operation_audit_events are immutable'
             USING ERRCODE = '55000';
     END;
     ```
   - triggers on `external_operation_audit_events`:
     - `trg_external_operation_audit_events_no_row_mutation`: BEFORE UPDATE OR DELETE, FOR EACH ROW;
     - `trg_external_operation_audit_events_no_truncate`: BEFORE TRUNCATE, FOR EACH STATEMENT.

For both functions, compare exact catalog source text after the PostgreSQL 17 extraction convention is proven. Do not trim or normalize body whitespace. Triggers must have `tgenabled = 'O'` (enabled for origin/local sessions), be non-constraint triggers, have no transition tables, and reference the exact schema-qualified zero-argument function identity. Replica-only (`'R'`), always (`'A'`) and disabled (`'D'`) states are mismatches. No other trigger is expected on the six tables.

## 4. CHECK constraint golden-value gate

There are 6 + 4 + 20 + 8 + 8 + 7 = 46 CHECK constraints in the six-table inventory. The source SQL establishes each original expression, but it does not establish the exact PostgreSQL 17 catalog-deparsed text. PostgreSQL may normalize casts, qualification, parentheses and expression formatting.

Therefore:

1. G396 does **not** invent or hand-normalize catalog expression strings.
2. Before implementation can return `STRUCTURE_MATCH`, a separately approved disposable PostgreSQL 17 target must be populated with the exact approved immutable artifacts under the separately approved schema-selection procedure.
3. Capture `pg_get_constraintdef` (or the final specifically approved catalog representation) for every named CHECK constraint from that PostgreSQL 17 server.
4. Store the complete expected expression set as a reviewed golden fixture, keyed by exact schema-qualified table and constraint identity, with source artifact hash, PostgreSQL major/minor, capture tool/version and fixture hash.
5. The same reviewed golden bundle must also pin the two catalog-deparsed partial-index predicates (`workflow_id IS NOT NULL` and `generation_id IS NOT NULL`) and the exact catalog-extracted source bodies of both trigger functions. The fixture must be reviewed against each original SQL artifact. No semantic rewrite, commutative reordering, whitespace stripping, token equivalence or expression simplification is permitted unless a separately versioned contract explicitly defines it.
6. If the server's catalog representation differs from the fixture, the result is `STRUCTURE_MISMATCH`; if the fixture is absent, untrusted or from another major version, the result is `STRUCTURE_GOLDEN_UNAVAILABLE` or `STRUCTURE_UNAVAILABLE`, never a match.

The target required for golden capture has not been selected or approved. G396 does not authorize creating, connecting to or inspecting one.

## 5. Canonical fingerprint serialization

### 5.1 Canonical document shape

Use a positional JSON array format to avoid underspecified nested-object key ordering. The top-level document is exactly:

```json
[
  "postgresql-structural-fingerprint",
  2,
  ["postgresql-major", 17],
  ["schema", "<approved_schema>"],
  ["scope", "G374+G376+G395"],
  ["objects", []]
]
```

This is a shape illustration, not a golden fingerprint or a valid target identity. Each object in the final `objects` array is a fixed-position array whose schema is defined below. Every record has an exact arity; missing, extra or wrong-typed positions are rejected.

- Table: `["table", schema, name, relkind, persistence, rls_enabled, rls_forced, columns]`.
- Column: `[ordinal, name, type_identity, not_null, generated_kind, identity_kind, collation_identity_or_null, default_expression_or_null]`.
- Constraint: `["constraint", schema, table, name, contype, validated, deferrable, initially_deferred, ordered_local_columns, referenced_schema_or_null, referenced_table_or_null, ordered_referenced_columns, match_type_or_null, on_update_or_null, on_delete_or_null, check_definition_or_null]`.
- Index: `["index", schema, table, name, access_method, unique, primary, valid, ready, ordered_key_attributes, ordered_include_attributes, predicate_or_null]`.
- Index key attribute: `[position, attribute_name_or_null, expression_or_null, collation_identity_or_null, opclass_identity, descending, nulls_first]`.
- Function: `["function", schema, name, identity_arguments, language, return_type, volatility, strict, security_definer, parallel_safety, ordered_config, exact_source]`.
- Trigger: `["trigger", schema, table, name, timing, event_set, level, enabled_state, is_constraint, has_transition_tables, function_schema, function_name, function_identity_arguments]`.

The collector must not emit catalog OIDs, relfilenodes, transaction IDs, xmin/xmax, timestamps, row counts, estimates, physical sizes, planner statistics, database secrets, role credentials or user/payment data in the structural document.

### 5.2 Ordering rules

- Top-level positions are fixed as shown.
- `objects` is sorted by the tuple (kind, schema, name, identity_arguments); compare strings by UTF-8 byte sequence, with null ordered before non-null.
- Columns are ordered by ordinal.
- Constraints, indexes and triggers are ordered by exact name, then identity if required.
- Constraint local/referenced columns preserve catalog key order; never alphabetize them.
- Index key and INCLUDE columns preserve their independent catalog order.
- Function configuration entries are sorted by setting name.
- Trigger event sets use the fixed order `INSERT, UPDATE, DELETE, TRUNCATE`; timing and level use the exact enum spellings specified above.
- Duplicate object identities are a collection error, not deduplicated.

### 5.3 Byte encoding and digest

Serialize the positional document as compact JSON:
- UTF-8, no BOM;
- no insignificant whitespace;
- no trailing newline in the byte sequence being hashed;
- emit Unicode scalar values directly as UTF-8; escape quotation mark, reverse solidus and control characters according to RFC 8259; do not escape solidus;
- JSON numbers are base-10 integers only; no floats, NaN or Infinity;
- booleans and null use exact JSON literals;
- reject invalid Unicode/surrogate input rather than replacing it.

Compute SHA-256 over these exact serialized bytes. The digest is lowercase 64-character hexadecimal. The implementation must include independently verified golden serialization/hash vectors before it can be approved. A hash of a partially collected object set is forbidden.

### 5.4 Comparison policy

Comparison is exact byte/digest equality against the expected PostgreSQL 17 golden document generated from the approved immutable artifact set and the approved target schema. Do not normalize semantic differences.

A canonical hash is only a compact equality check. The implementation must retain a safe structured diff identifying object kind and field path without exposing secrets or user data.

## 6. Catalog collection contract

All catalog reads are read-only and explicitly schema-qualified by the approved schema OID resolved from the exact approved schema name. Re-verify the schema name in every result set. OIDs may be used transiently for joins within one collection but are never serialized.

The collector must:
- verify server major version is exactly 17;
- verify exact database/instance identity through a separately approved target contract;
- verify the approved schema exists, is non-system, and has exactly one identity;
- collect complete expected relations, columns, constraints, indexes, functions and triggers;
- detect missing, extra, duplicate, ambiguous, malformed and partially readable expected objects;
- validate every expected relation's kind, persistence, inheritance/partitioning and RLS attributes;
- verify all index validity/readiness and complete key/INCLUDE/predicate metadata;
- verify exact function identity, properties, configuration and source;
- verify exact trigger event/timing/level/enabled/function properties;
- fail closed on catalog permission errors, unsupported catalog representation, query failure or incomplete results;
- perform no writes, DDL, repair, cleanup, migration, seed, ledger bootstrap or data mutation.

Do not trust ambient `search_path`. The unresolved G378 schema-selection procedure for immutable unqualified CREATE artifacts remains a separate gate; G396's read-only collector must use explicit schema qualification regardless.

## 7. Typed result semantics

The collector/comparator must return one of these explicit outcomes:

- `STRUCTURE_MATCH`: complete catalog collection, all required PostgreSQL 17 golden fixtures available, exact target/schema match, and canonical bytes/digest exactly match.
- `STRUCTURE_MISMATCH`: complete collection proves a missing, extra, duplicate, malformed or different expected structural fact.
- `STRUCTURE_UNAVAILABLE`: catalog permission/query failure, incomplete collection, unsupported server/catalog behavior, wrong server major, wrong/ambiguous target or schema, or inability to prove the complete snapshot.
- `STRUCTURE_GOLDEN_UNAVAILABLE`: the required reviewed PostgreSQL 17 CHECK/function/index golden fixture or canonical hash vector is absent, invalid or not tied to the exact approved artifact checksums.
- `STRUCTURE_MANIFEST_MISMATCH`: source manifest, migration chain, artifact hash, predecessor or resulting version differs from the approved immutable chain.

Only `STRUCTURE_MATCH` is positive for structural readiness. None of these outcomes implies role/ownership/security readiness.

## 8. Separate mandatory security and namespace dependencies

G396 remains structurally scoped. Before production readiness, it must be combined with:

- G378's separately approved exact target/schema and transaction-local namespace proof;
- G381's independent role, ownership, effective privileges, membership closure, default privileges and PUBLIC ACL verification;
- migration ledger receipt and exact artifact reconciliation;
- authorization-fence bootstrap/coverage proof;
- separate application runtime privilege inventory and review.

A structural match must never be reported as `SECURITY_MATCH`, migration success, data bootstrap success or production readiness. Do not repair roles or grants automatically.

The application startup DDL/backfill findings in G382 remain a separate production blocker: runtime cannot be granted broad schema-owner privileges to compensate for startup initialization that currently performs DDL and data backfills.

## 9. Required tests before implementation approval

Source-level/fake-catalog tests must cover at least:

1. exact top-level positional shape, record arity and JSON types;
2. deterministic serialization and hash vectors, including Unicode, quotes, backslashes, control characters, nulls and integer boundaries;
3. stable sorting under shuffled catalog row order;
4. duplicate identity and incomplete collection rejection;
5. all six exact tables and ordered column/type/nullability inventory;
6. all 57 named constraints and ordered key/FK relationships;
7. all 18 indexes, including key order, INCLUDE boundary, flags, predicates and constraint ownership;
8. all 46 CHECK constraints require the reviewed PG17 golden fixture;
9. both exact trigger function bodies/properties/configuration;
10. all four triggers' timing/events/level/enabled/function target;
11. wrong schema, ambiguous schema, wrong database identity and unsupported PostgreSQL major;
12. no OIDs or cluster-local values in canonical output;
13. fail-closed catalog permission/query/partial-result handling;
14. no writes or side effects during collection;
15. manifest/artifact hash and 0→1→2 chain reconciliation;
16. no secret, user ID, payment ID or provider reference in diagnostics.

A separately approved disposable PostgreSQL 17 integration target is required to prove catalog extraction, CHECK deparsing, function-source decoding, namespace resolution and actual index/trigger metadata. Fake-driver tests cannot prove these server behaviors.

## 10. Unresolved decisions and explicit approval gates

Still unresolved and not inferred:

1. exact PostgreSQL provider/instance and database identity;
2. exact target schema name and approved safe schema-selection procedure;
3. exact role names, ownership and grant manifest;
4. approved disposable PostgreSQL 17 target, backup/snapshot, restore and cleanup plan;
5. PostgreSQL 17 golden CHECK deparse fixture capture and independent review;
6. golden canonical JSON examples and SHA-256 vectors;
7. separate implementation scope for collector/comparator and fake-catalog tests.

G377-R3 approves PostgreSQL 17 only. It does not approve any database target or schema. G395 approval covers only its immutable source artifacts and static structural tests.

## 11. Explicit non-actions

This G396 document does not authorize or perform:
- Neon or PostgreSQL connection, catalog inspection or target selection;
- schema or role creation, grants or ownership changes;
- ledger bootstrap, Authorization Fence seed, DDL or migration execution;
- migration runner, collector, readiness implementation or runtime wiring;
- PostgreSQL USER_DATA/payment adapters;
- pytest, GitHub Actions or live integration tests;
- production configuration, payment enablement, merge, PR or deployment.

## 12. Next sequence

1. Owner review of this G396 contract and explicit decision on the remaining target/schema/security gates.
2. Separately approve a disposable PostgreSQL 17 target and recovery procedure.
3. Capture and review PostgreSQL 17 golden catalog fixtures; do not guess them.
4. Produce a bounded implementation proposal for a read-only collector/comparator and fake-catalog tests.
5. Implement and verify the collector only after its own explicit approval.
6. Keep migration runner, execution, PostgreSQL adapters, runtime switch and production deployment as separate approvals.
