# G379 — PostgreSQL 17 catalog collector and canonical fingerprint contract

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: bd145087816e1884cbd93c4c667f785ff4e2aa31
Scope: design/specification only. No collector implementation, SQL execution, database connection, target inspection or migration authorization.

## 1. Purpose and status

G379 advances G377 by specifying:
- the PostgreSQL 17 system-catalog inventory from which the fingerprint is collected;
- the exact record envelope and deterministic nested serialization;
- the stable identities and ordering rules for records;
- the catalog consistency and fail-closed behavior;
- a canonical serialization test vector.

This document does not supply the actual CHECK-expression golden values. Those must be captured from an explicitly approved disposable PostgreSQL 17 target. It also does not select a schema name, target database, provider, role names or test instance.

The fingerprint remains structural-only. It is not proof of ownership, grants, role separation, authorization-fence data completeness, backup quality or application behavior.

## 2. PostgreSQL 17 catalog inventory

The collector must use schema-qualified catalog joins and an exact schema OID resolved from the owner-approved schema identifier. OIDs are transient join keys only and must never enter canonical JSON.

The PostgreSQL 17 system catalogs are the authoritative metadata sources for relations, attributes, constraints, indexes, routines, triggers, namespaces and dependencies. See the PostgreSQL 17 catalog overview and the individual catalog references in section 10.

### 2.1 Target and server identity

Read, before collecting objects:
- `current_database()`;
- `current_user` and `session_user`;
- `current_setting('server_version_num')`;
- `current_schema()`;
- `current_schemas(true)`;
- the exact approved schema row from `pg_catalog.pg_namespace`.

Require server major version 17. The server version number must be parsed numerically, not by string prefix. The connected database and schema must match a separately approved target contract. G379 does not define those values.

Reject an empty or ambiguous namespace resolution, system schemas, temporary schemas, or a mismatch between configured schema name and catalog-returned schema name. Search-path validation follows G378; catalog collection itself must qualify all catalog references with `pg_catalog` and filter objects using the resolved schema OID.

### 2.2 Relations and columns

**Relations:** `pg_catalog.pg_class` joined to `pg_catalog.pg_namespace`.

For the two expected tables, collect and validate:
- exact relation name and schema;
- `relkind` = ordinary table;
- `relpersistence` = permanent;
- `relispartition` = false;
- `relrowsecurity` = false;
- `relforcerowsecurity` = false;
- no inheritance parent or child in `pg_catalog.pg_inherits`;
- no unexpected partition children;
- no unexpected table-level triggers or policies.

Do not serialize relation OIDs, relfilenodes, tablespace OIDs, statistics or physical-size information.

**Columns:** `pg_catalog.pg_attribute`, joined to `pg_catalog.pg_type`, `pg_catalog.pg_namespace`, `pg_catalog.pg_collation` and, when a default exists, `pg_catalog.pg_attrdef`.

Collect user columns in ascending `attnum`, including detection of dropped-column rows. A dropped column is a mismatch; it must not disappear merely because it is excluded from ordinary visible-column output.

For every column collect:
- ordinal;
- exact name;
- type identity as qualified type name plus type modifier;
- NOT NULL;
- generated kind;
- identity kind;
- collation identity or null;
- default expression or null;
- dropped flag.

Expected type identities are:
- `pg_catalog.int8` for BIGINT columns;
- `pg_catalog.bool` for BOOLEAN;
- `pg_catalog.text` for TEXT.

Do not compare SQL input aliases such as `BIGINT` against catalog output text. Resolve the type OID to its qualified catalog type identity. Type modifiers must be retained explicitly; no modifier is expected for the current G374/G376 columns.

The exact column inventory and nullability are inherited from G377-R2. All defaults must be absent; generated and identity markers must be empty; dropped must be false; explicit non-default collations are not allowed.

### 2.3 Constraints

Use `pg_catalog.pg_constraint` joined to the exact table relation and, for key constraints, to the supporting index relation.

Collect every constraint attached to either expected table, not just constraints with expected names. This is necessary to detect additional constraints.

For each constraint collect:
- exact name;
- type code;
- validated flag;
- deferrable flag;
- initially-deferred flag;
- local/inherited flags and inheritance count;
- no-inherit flag;
- ordered constrained column names derived from `conkey`;
- referenced relation and ordered referenced columns where applicable;
- supporting index identity where applicable;
- CHECK definition from `pg_catalog.pg_get_constraintdef(oid, false)`.

Reject unknown constraint types, extra constraints, missing constraints, duplicate names, unvalidated constraints, inherited/partition constraints, and any unexpected deferrability.

Expected CHECK definitions are version-specific golden values and remain unset in G379. Until captured and reviewed on PostgreSQL 17, the collector must return `GOLDEN_FIXTURE_MISSING`, not STRUCTURE_MATCH.

Never fingerprint the internal `conbin` node-tree text as a stable cross-server representation. PostgreSQL recommends `pg_get_constraintdef()` for extracting a CHECK definition; the exact PostgreSQL 17 result must be pinned in a fixture.

### 2.4 Indexes

Use `pg_catalog.pg_index` joined to index and table rows in `pg_catalog.pg_class`, plus `pg_catalog.pg_am`, `pg_catalog.pg_opclass`, `pg_catalog.pg_collation` as required.

Collect all indexes attached to the two expected tables. For every index collect:
- exact index name;
- access method name;
- unique, primary, exclusion and immediate flags;
- valid, ready and live flags;
- nulls-not-distinct flag;
- key-column count and total attribute count;
- ordered key attributes and included attributes;
- operator-class identities;
- collation identities;
- per-key ordering and NULL-order flags;
- expression and predicate definitions, or null.

A zero entry in `indkey` denotes an expression key and must be rejected for this inventory. A non-null predicate must also be rejected. Included columns are not expected. Require valid, ready and live indexes.

The expected set is exactly:
- `pk_user_authorization_fences` on `user_id`;
- `pk_schema_migrations` on `migration_key`;
- `uq_schema_migrations_schema_version` on `schema_version`.

Each index must be linked to the corresponding primary-key or unique constraint through the constraint's supporting-index identity. No other index is allowed. OIDs are used only to establish this relationship and are replaced with stable qualified names in the serialized record.

Do not serialize mutable physical statistics or cluster-local identifiers.

### 2.5 Function

Use `pg_catalog.pg_proc` joined to `pg_catalog.pg_namespace`, `pg_catalog.pg_language`, and `pg_catalog.pg_type`.

Resolve exactly one function with:
- exact approved schema;
- name `reject_schema_migrations_mutation`;
- zero input arguments;
- normal function kind, not procedure/aggregate/window function.

Collect:
- qualified identity and zero-argument signature;
- language name;
- return type identity;
- security-definer flag;
- strict flag;
- set-returning flag;
- volatility;
- parallel-safety;
- variadic type identity or null;
- default-argument count;
- function configuration array;
- source body (`prosrc`).

Expected values from G376/R2:
- language `plpgsql`;
- return type `pg_catalog.trigger`;
- security definer false;
- strict false;
- set-returning false;
- volatile;
- parallel unsafe;
- no variadic argument;
- no default arguments;
- configuration exactly one entry: `search_path=pg_catalog`.

**Function-body golden is not yet pinned.** The G376 SQL artifact places a newline immediately after the opening `$function# G379 — PostgreSQL 17 catalog collector and canonical fingerprint contract

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: bd145087816e1884cbd93c4c667f785ff4e2aa31
Scope: design/specification only. No collector implementation, SQL execution, database connection, target inspection or migration authorization.

## 1. Purpose and status

G379 advances G377 by specifying:
- the PostgreSQL 17 system-catalog inventory from which the fingerprint is collected;
- the exact record envelope and deterministic nested serialization;
- the stable identities and ordering rules for records;
- the catalog consistency and fail-closed behavior;
- a canonical serialization test vector.

This document does not supply the actual CHECK-expression golden values. Those must be captured from an explicitly approved disposable PostgreSQL 17 target. It also does not select a schema name, target database, provider, role names or test instance.

The fingerprint remains structural-only. It is not proof of ownership, grants, role separation, authorization-fence data completeness, backup quality or application behavior.

## 2. PostgreSQL 17 catalog inventory

The collector must use schema-qualified catalog joins and an exact schema OID resolved from the owner-approved schema identifier. OIDs are transient join keys only and must never enter canonical JSON.

The PostgreSQL 17 system catalogs are the authoritative metadata sources for relations, attributes, constraints, indexes, routines, triggers, namespaces and dependencies. See the PostgreSQL 17 catalog overview and the individual catalog references in section 10.

### 2.1 Target and server identity

Read, before collecting objects:
- `current_database()`;
- `current_user` and `session_user`;
- `current_setting('server_version_num')`;
- `current_schema()`;
- `current_schemas(true)`;
- the exact approved schema row from `pg_catalog.pg_namespace`.

Require server major version 17. The server version number must be parsed numerically, not by string prefix. The connected database and schema must match a separately approved target contract. G379 does not define those values.

Reject an empty or ambiguous namespace resolution, system schemas, temporary schemas, or a mismatch between configured schema name and catalog-returned schema name. Search-path validation follows G378; catalog collection itself must qualify all catalog references with `pg_catalog` and filter objects using the resolved schema OID.

### 2.2 Relations and columns

**Relations:** `pg_catalog.pg_class` joined to `pg_catalog.pg_namespace`.

For the two expected tables, collect and validate:
- exact relation name and schema;
- `relkind` = ordinary table;
- `relpersistence` = permanent;
- `relispartition` = false;
- `relrowsecurity` = false;
- `relforcerowsecurity` = false;
- no inheritance parent or child in `pg_catalog.pg_inherits`;
- no unexpected partition children;
- no unexpected table-level triggers or policies.

Do not serialize relation OIDs, relfilenodes, tablespace OIDs, statistics or physical-size information.

**Columns:** `pg_catalog.pg_attribute`, joined to `pg_catalog.pg_type`, `pg_catalog.pg_namespace`, `pg_catalog.pg_collation` and, when a default exists, `pg_catalog.pg_attrdef`.

Collect user columns in ascending `attnum`, including detection of dropped-column rows. A dropped column is a mismatch; it must not disappear merely because it is excluded from ordinary visible-column output.

For every column collect:
- ordinal;
- exact name;
- type identity as qualified type name plus type modifier;
- NOT NULL;
- generated kind;
- identity kind;
- collation identity or null;
- default expression or null;
- dropped flag.

Expected type identities are:
- `pg_catalog.int8` for BIGINT columns;
- `pg_catalog.bool` for BOOLEAN;
- `pg_catalog.text` for TEXT.

Do not compare SQL input aliases such as `BIGINT` against catalog output text. Resolve the type OID to its qualified catalog type identity. Type modifiers must be retained explicitly; no modifier is expected for the current G374/G376 columns.

The exact column inventory and nullability are inherited from G377-R2. All defaults must be absent; generated and identity markers must be empty; dropped must be false; explicit non-default collations are not allowed.

### 2.3 Constraints

Use `pg_catalog.pg_constraint` joined to the exact table relation and, for key constraints, to the supporting index relation.

Collect every constraint attached to either expected table, not just constraints with expected names. This is necessary to detect additional constraints.

For each constraint collect:
- exact name;
- type code;
- validated flag;
- deferrable flag;
- initially-deferred flag;
- local/inherited flags and inheritance count;
- no-inherit flag;
- ordered constrained column names derived from `conkey`;
- referenced relation and ordered referenced columns where applicable;
- supporting index identity where applicable;
- CHECK definition from `pg_catalog.pg_get_constraintdef(oid, false)`.

Reject unknown constraint types, extra constraints, missing constraints, duplicate names, unvalidated constraints, inherited/partition constraints, and any unexpected deferrability.

Expected CHECK definitions are version-specific golden values and remain unset in G379. Until captured and reviewed on PostgreSQL 17, the collector must return `GOLDEN_FIXTURE_MISSING`, not STRUCTURE_MATCH.

Never fingerprint the internal `conbin` node-tree text as a stable cross-server representation. PostgreSQL recommends `pg_get_constraintdef()` for extracting a CHECK definition; the exact PostgreSQL 17 result must be pinned in a fixture.

### 2.4 Indexes

Use `pg_catalog.pg_index` joined to index and table rows in `pg_catalog.pg_class`, plus `pg_catalog.pg_am`, `pg_catalog.pg_opclass`, `pg_catalog.pg_collation` as required.

Collect all indexes attached to the two expected tables. For every index collect:
- exact index name;
- access method name;
- unique, primary, exclusion and immediate flags;
- valid, ready and live flags;
- nulls-not-distinct flag;
- key-column count and total attribute count;
- ordered key attributes and included attributes;
- operator-class identities;
- collation identities;
- per-key ordering and NULL-order flags;
- expression and predicate definitions, or null.

A zero entry in `indkey` denotes an expression key and must be rejected for this inventory. A non-null predicate must also be rejected. Included columns are not expected. Require valid, ready and live indexes.

The expected set is exactly:
- `pk_user_authorization_fences` on `user_id`;
- `pk_schema_migrations` on `migration_key`;
- `uq_schema_migrations_schema_version` on `schema_version`.

Each index must be linked to the corresponding primary-key or unique constraint through the constraint's supporting-index identity. No other index is allowed. OIDs are used only to establish this relationship and are replaced with stable qualified names in the serialized record.

Do not serialize mutable physical statistics or cluster-local identifiers.

### 2.5 Function

Use `pg_catalog.pg_proc` joined to `pg_catalog.pg_namespace`, `pg_catalog.pg_language`, and `pg_catalog.pg_type`.

Resolve exactly one function with:
- exact approved schema;
- name `reject_schema_migrations_mutation`;
- zero input arguments;
- normal function kind, not procedure/aggregate/window function.

Collect:
- qualified identity and zero-argument signature;
- language name;
- return type identity;
- security-definer flag;
- strict flag;
- set-returning flag;
- volatility;
- parallel-safety;
- variadic type identity or null;
- default-argument count;
- function configuration array;
- source body (`prosrc`).

 delimiter and another newline before the closing delimiter. The code block in G377-R2 does not visibly include those boundary newlines. Therefore, do not treat the R2 display block as the exact `prosrc` byte/string golden. G380 must capture the actual PostgreSQL 17 catalog value from an approved disposable target and reconcile it with the immutable source artifact. Until that is done, return `GOLDEN_FIXTURE_MISSING`.

Reject overloads or ambiguous candidates. Compare `prosrc` exactly to the captured and approved PostgreSQL 17 golden value. Do not trim whitespace or normalize line endings.

Function ownership and ACLs are deliberately excluded from this structural record and must be checked by the separate G378 security-readiness contract.

### 2.6 Triggers

Use `pg_catalog.pg_trigger` joined to the exact table and function rows.

Collect every trigger attached to either expected table. For each trigger collect:
- exact name;
- trigger timing;
- event set;
- row/statement level;
- enabled state;
- internal flag;
- constraint-trigger identity/state;
- function qualified identity and signature;
- argument count and argument bytes decoded as the documented NULL-terminated sequence;
- update-column list;
- WHEN expression or null;
- transition-table names or null;
- parent-trigger identity or null.

Expected triggers:
- `trg_schema_migrations_no_row_mutation`: BEFORE UPDATE OR DELETE, FOR EACH ROW;
- `trg_schema_migrations_no_truncate`: BEFORE TRUNCATE, FOR EACH STATEMENT.

Both must call the exact zero-argument function from section 2.5. Both are ordinary non-constraint triggers, enabled in origin mode, have no arguments, no WHEN condition, no transition tables, and no parent trigger.

Reject every extra trigger, including disabled triggers. A disabled protection trigger is not equivalent to an absent or healthy trigger.

### 2.7 Dependencies and unexpected objects

Use `pg_catalog.pg_depend` and `pg_catalog.pg_extension` only to detect relevant unexpected ownership/dependency cases, such as an expected object being extension-owned or having an unexpected extension dependency.

The collector must not turn this into a full-database dependency graph. Its bounded scope is the exact expected objects and dependencies that can change their identity or semantics.

Reject:
- missing or duplicate expected qualified objects;
- additional constraints, indexes or triggers on the expected tables;
- same-named function overloads in the approved schema;
- unexpected partition/inheritance relationships;
- extension-owned expected objects;
- catalog permission errors, incomplete result sets or contradictory catalog rows.

Objects with the same unqualified name in unrelated schemas do not satisfy or replace an expected object. They must not be silently selected through search_path.

## 3. Canonical JSON record format

### 3.1 Envelope

The top-level JSON object has exactly these keys, in this order:

1. `format`
2. `postgres_major_version`
3. `schema_name`
4. `objects`

The values are:
- `format`: exact string `postgres-schema-fingerprint/v1`;
- `postgres_major_version`: integer 17;
- `schema_name`: exact approved schema name;
- `objects`: array of records.

No additional top-level fields are permitted in v1.

### 3.2 Object record

Every object record has exactly these keys, in this order:

1. `kind`
2. `name`
3. `identity`
4. `attributes`

`attributes` is an array of two-element arrays: `[attribute_name, typed_value]`. This avoids unspecified nested-object key order and makes the attribute order explicit.

Values are JSON strings, integers, booleans, null, or arrays of those values. Floating-point values and objects nested inside attribute values are prohibited. Where a nested structure is needed, encode it as an ordered array with a schema defined below.

Stable record kinds:
- `table`
- `column`
- `constraint`
- `index`
- `function`
- `trigger`

For every record, `name` is the exact local catalog object name without SQL identifier quoting: relation name for table, column name for column, constraint name for constraint, index relation name for index, routine name for function, and trigger name for trigger. It is not a display label or a formatted SQL fragment.

Stable identity formats:
- table: `<schema>.<table>`;
- column: `<schema>.<table>.<column>`;
- constraint: `<schema>.<table>#constraint:<constraint_name>`;
- index: `<schema>.<index_name>`;
- function: `<schema>.<function_name>()`;
- trigger: `<schema>.<table>#trigger:<trigger_name>`.

The schema name is the exact approved identifier, not a quoted SQL rendering. No OID or other database-local identifier appears in identity.

### 3.3 Attribute schemas and order

Each kind uses exactly the following attribute names in the order shown. An absent optional value is represented by JSON null; it is never omitted. For columns, `type_modifier` is the integer `atttypmod` value (expected `-1` for the current types). `generated_kind` and `identity_kind` are null when their corresponding catalog markers are empty. `collation_identity` is null when `attcollation` equals the type's default collation; a non-default explicit collation is a mismatch. This distinguishes the absence of an explicit collation from the database's normal default collation without embedding a cluster-local OID.

**table**
1. relation_kind
2. persistence
3. row_security
4. force_row_security
5. is_partition
6. has_inheritance_parent
7. has_inheritance_children

**column**
1. ordinal
2. type_identity
3. type_modifier
4. not_null
5. generated_kind
6. identity_kind
7. collation_identity
8. default_expression
9. is_dropped

**constraint**
1. constraint_type
2. validated
3. deferrable
4. initially_deferred
5. is_local
6. inheritance_count
7. no_inherit
8. columns
9. referenced_relation
10. referenced_columns
11. supporting_index
12. check_definition

**index**
1. access_method
2. unique
3. primary
4. exclusion
5. immediate
6. valid
7. ready
8. live
9. nulls_not_distinct
10. key_attribute_count
11. total_attribute_count
12. key_attributes
13. included_attributes
14. operator_classes
15. collations
16. ordering_flags
17. expression_definitions
18. predicate_definition

**function**
1. signature
2. language
3. return_type
4. security_definer
5. strict
6. returns_set
7. volatility
8. parallel_safety
9. variadic_type
10. default_argument_count
11. configuration
12. source_body

**trigger**
1. timing
2. events
3. level
4. enabled_mode
5. internal
6. is_constraint_trigger
7. function_identity
8. argument_count
9. arguments
10. update_columns
11. when_expression
12. old_transition_table
13. new_transition_table
14. parent_trigger_identity

Nested arrays:
- `columns`, `referenced_columns`, `key_attributes`, `included_attributes`, `operator_classes`, `collations`, `expression_definitions`, `configuration`, `events`, `arguments`, and `update_columns` preserve source ordinal/order.
- `ordering_flags` is an array of two-element arrays `[sort_direction, nulls_order]`, one per key attribute; values are `ASC` or `DESC`, and `FIRST` or `LAST` respectively.
- `events` uses only the uppercase values INSERT, UPDATE, DELETE, TRUNCATE and is sorted in this fixed order: INSERT, UPDATE, DELETE, TRUNCATE.
- `columns`, `referenced_columns`, `key_attributes`, `included_attributes`, `operator_classes`, `collations`, `expression_definitions`, `configuration`, `events`, `arguments`, and `update_columns` are arrays of strings. `ordering_flags` is the only array-of-pairs field in this v1 contract.
- `arguments` is an array of strings after strict decoding of PostgreSQL's NULL-terminated argument representation; invalid byte sequences are a collection error.
- `configuration` is sorted bytewise by UTF-8. For the expected function it contains one string only.
- An empty array is `[]`, not null. Null means the catalog attribute is not applicable or absent.

### 3.4 Record ordering

Sort `objects` by:
1. `kind`;
2. `name`;
3. `identity`;

Each comparison is bytewise over UTF-8 encoded strings. Do not use locale-sensitive sorting, case folding, Unicode normalization, or database collation for canonical ordering.

For attributes, do not sort: use the fixed kind-specific order in section 3.3.

Duplicate `(kind, name, identity)` tuples are a hard collection error.

### 3.5 Byte serialization

Canonical bytes are UTF-8 with:
- no BOM;
- no trailing newline;
- no insignificant whitespace;
- compact JSON separators (comma and colon, no following spaces);
- exact top-level and attribute ordering above;
- JSON string escaping only as required by JSON;
- no Unicode normalization;
- integers in base 10 without leading zeroes;
- JSON literals `true`, `false`, `null`;
- no floating-point numbers.

The digest is lowercase hexadecimal SHA-256 over the exact canonical byte sequence. Retain both the canonical JSON and digest in diagnostic evidence. The digest alone is insufficient for review.

### 3.6 Expected record cardinality

For the exact G374/G376 object inventory, a complete fingerprint contains exactly 30 records:
- 2 table records;
- 9 column records (5 for `user_authorization_fences`, 4 for `schema_migrations`);
- 13 constraint records (7 for `user_authorization_fences`, 6 for `schema_migrations`);
- 3 index records;
- 1 function record;
- 2 trigger records.

This cardinality is a consistency check, not a substitute for checking each exact stable identity and attribute. Any different count is a mismatch or incomplete collection.

## 4. Canonical serialization test vector

This is a serializer unit-test vector only. It is not a valid live-schema assertion and must not be interpreted as a STRUCTURE_MATCH result.

Canonical JSON (one line, no final newline):

```json
{"format":"postgres-schema-fingerprint/v1","postgres_major_version":17,"schema_name":"antibednost","objects":[]}
```

UTF-8 byte length: 112

SHA-256:
`275b5276faa1ec456638a4cc35501e4e8d9403db6202b435b9523188f30c537f`

The fixture uses a placeholder schema string solely to test deterministic encoding. It does not approve the schema name `antibednost`.

## 5. Consistent snapshot and collection protocol

All catalog reads for one fingerprint must observe one consistent PostgreSQL snapshot.

Proposed protocol for a future approved collector:
1. begin a read-only REPEATABLE READ transaction;
2. verify PostgreSQL major version and exact target identity;
3. resolve the approved schema exactly once;
4. run bounded catalog queries using that schema OID and explicit `pg_catalog` qualification;
5. require every query to complete successfully and every expected object set to be complete;
6. construct typed in-memory records;
7. validate the exact object inventory before serialization;
8. serialize canonical JSON and calculate SHA-256;
9. return evidence and end the read-only transaction.

Do not issue writes, DDL, SET ROLE, bootstrap or repair from the collector. No partial fingerprint may be returned after a query error. A retry, if later authorized, must begin a new transaction and collect a new complete snapshot.

The exact transaction isolation and catalog permission behavior must be integration-tested on an approved disposable PostgreSQL 17 instance before implementation approval. This document does not authorize that test.

## 6. Typed outcomes and fail-closed semantics

The collector returns exactly one terminal outcome:

- `STRUCTURE_MATCH`: complete inventory and all expected attributes match pinned PostgreSQL 17 fixtures.
- `STRUCTURE_MISMATCH`: complete collection, but at least one object or attribute differs or an unexpected object exists.
- `TARGET_MISMATCH`: database/server/schema identity differs from the approved target contract.
- `COLLECTOR_UNAVAILABLE`: catalog query denied, query failed, decoding failed, snapshot incomplete, or a required catalog fact cannot be read.
- `GOLDEN_FIXTURE_MISSING`: required PostgreSQL 17 golden values, including CHECK definitions, are not yet approved and pinned.

Only STRUCTURE_MATCH is a positive structural result. None of these outcomes means SECURITY_MATCH. Security readiness is separate under G378.

Never downgrade COLLECTOR_UNAVAILABLE or GOLDEN_FIXTURE_MISSING to a warning, partial match, or success. Never auto-repair a mismatch.

## 7. Required test plan before implementation approval

Source-level serializer tests:
1. exact top-level key order and no additional keys;
2. exact kind-specific attribute order;
3. bytewise UTF-8 ordering independent of locale;
4. no trailing newline or BOM;
5. exact 112-byte vector and SHA-256 above;
6. null versus empty-array distinction;
7. reject floating point and unsupported nested object values;
8. reject duplicate object identities;
9. reject OID, relfilenode and transaction-id fields from canonical data;
10. stable output across repeated runs with equivalent typed input.

PostgreSQL 17 catalog integration tests on a separately approved disposable instance:
1. expected relation/column inventory;
2. dropped column detection;
3. unexpected default/generated/identity/collation detection;
4. unexpected CHECK/PK/UNIQUE constraint detection;
5. unvalidated or inherited constraint detection;
6. extra/invalid/not-ready/not-live index detection;
7. expression/partial/included-column index rejection;
8. wrong supporting-index linkage rejection;
9. function overload and wrong function-attribute rejection;
10. function-body newline/whitespace mismatch rejection;
11. missing, extra, disabled or misdirected trigger rejection;
12. trigger event/timing/level mismatch rejection;
13. unexpected inheritance/partition/extension dependency rejection;
14. query permission denial and partial collection fail closed;
15. DDL concurrent with collection does not yield a mixed snapshot;
16. same-named objects in other schemas do not satisfy the target;
17. PostgreSQL major version other than 17 returns TARGET_MISMATCH.

Do not claim these tests exist or pass until separately authorized, authored, and executed.

## 8. Open gates

G379 does not resolve:
1. exact approved schema name;
2. exact target provider, database and disposable PostgreSQL 17 instance;
3. owner-approved role names, ownership and grant contract;
4. PostgreSQL 17 CHECK-expression golden values;
5. exact role and catalog permissions required for the read-only collector;
6. backup/snapshot and restore procedure.

The next safe source-only task is to prepare the PostgreSQL 17 golden-fixture capture worksheet and a focused review of the proposed catalog inventory. Actual golden values cannot be fabricated from source SQL or documentation.

## 9. Safety boundary

G379 is a design/specification artifact only.

No Python source, executable collector, test code, SQL migration, database connection, Neon access, catalog inspection, SQL execution, ledger bootstrap, authorization-fence seed, role/grant change, runtime backend change, payment enablement, merge, PR or deployment was performed.

## 10. PostgreSQL 17 references

- System catalog overview: https://www.postgresql.org/docs/17/catalogs-overview.html
- `pg_class`: https://www.postgresql.org/docs/17/catalog-pg-class.html
- `pg_attribute`: https://www.postgresql.org/docs/17/catalog-pg-attribute.html
- `pg_constraint`: https://www.postgresql.org/docs/17/catalog-pg-constraint.html
- `pg_index`: https://www.postgresql.org/docs/17/catalog-pg-index.html
- `pg_proc`: https://www.postgresql.org/docs/17/catalog-pg-proc.html
- `pg_trigger`: https://www.postgresql.org/docs/17/catalog-pg-trigger.html
- System information and schema functions: https://www.postgresql.org/docs/17/functions-info.html
