# G377 — PostgreSQL schema structural fingerprint v1 contract

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Design baseline: c8e62e5962b5775bd74a3be6eaa80e99524a2fc3
Scope: design contract only; no implementation or database access.

## 1. Purpose and authority

G377 fixes a deterministic, versioned representation for comparing the PostgreSQL catalog state with the approved schema artifacts. It supplies the missing contract identified by G375 and is intended to be consumed later by migration reconciliation and read-only startup readiness.

This document does not authorize implementation of the runner or readiness code, target inspection, ledger bootstrap, migration execution, PostgreSQL connection, schema changes, seeding, role changes, merge, PR or deployment. G376 approval remains design/source-artifact approval only.

The fingerprint is evidence of schema structure, not proof of data correctness, migration provenance, role security, backup quality or application-level behavior. A matching fingerprint never substitutes for the immutable migration receipt and exact target identity checks.

## 2. Versioned envelope and canonical serialization

Fingerprint format identifier: `postgres-schema-fingerprint/v1`.

The logical document is a UTF-8 JSON object with exactly these top-level fields, in this serialization order:

1. `format`
2. `postgres_major_version`
3. `schema_name`
4. `objects`

`format` is the exact string above. `postgres_major_version` is the server major version as an integer. `schema_name` is the exact approved schema identifier, not a display alias.

Canonical JSON rules:
- UTF-8, no BOM, no trailing newline;
- object keys emitted in the specified order above; nested object keys use the field order defined in this contract;
- arrays sorted by their explicit stable identity keys, bytewise by UTF-8;
- strings use JSON escaping only where required; no Unicode normalization;
- integers are base-10 with no leading zero; booleans and null use JSON literals;
- no floating-point values;
- no insignificant whitespace;
- absent optional values are represented as JSON null, never omitted;
- duplicate object identities are a hard error.

The digest is lowercase hexadecimal SHA-256 over the exact canonical JSON bytes. The JSON document and digest are both retained in the diagnostic result. The digest alone is not sufficient for review.

The schema identifier is supplied from an explicit approved target contract. It must not be inferred from an arbitrary connection URL or silently selected through a mutable search_path.

## 3. Catalog scope

Version 1 fingerprints only the objects required by the approved G376 ledger and G374 Authorization Fence artifacts:

- table `schema_migrations`;
- table `user_authorization_fences`;
- the named constraints and indexes on those tables;
- function `reject_schema_migrations_mutation()`;
- triggers `trg_schema_migrations_no_row_mutation` and `trg_schema_migrations_no_truncate`.

All objects must resolve to the one explicitly configured schema. Unexpected same-named objects in another schema do not satisfy the contract. Unexpected additional indexes, constraints or triggers attached to these two tables are reported as unexpected structure and cause a mismatch unless a later fingerprint version explicitly permits them.

Version 1 does not fingerprint unrelated application tables, table data, sequences, views, extensions, grants, owners, default privileges, RLS policies or database-wide settings. Those require separate readiness/security contracts. It does include the PostgreSQL major version because catalog deparsing and behavior can differ across major versions.

## 4. Canonical object records

The `objects` array contains records sorted by `kind`, then `name`, then `identity`. Every record has the fields `kind`, `name`, `identity`, and `attributes`. No OIDs, relfilenodes, transaction IDs, timestamps, estimates, physical sizes or other cluster-local identifiers may appear.

### 4.1 Tables and columns

Each table record includes:
- schema-qualified name;
- relation kind (ordinary table only);
- persistence;
- row-level security enabled/forced flags;
- ordered column records.

Each column record includes ordinal position, exact name, formatted PostgreSQL type identity, NOT NULL flag, generated/identity kind, collation identity or null, and default expression or null. Version 1 expects no generated/identity columns and no defaults for the four approved tables. A different value is a mismatch.

Column order is significant. Type identity must be canonicalized as schema-qualified type name plus type modifiers where applicable; aliases such as `int8` and `bigint` must resolve to the same catalog type identity, not be compared as input spelling.

### 4.2 Constraints

Constraint records include name, type, validated flag, deferrable flag, initially-deferred flag, ordered constrained-column names, referenced relation/columns where applicable, and canonical expression for CHECK constraints.

Version 1 expects:
- `schema_migrations`: primary key on `migration_key`; unique constraint on `schema_version`; CHECK constraints `ck_schema_migrations_key`, `ck_schema_migrations_checksum`, `ck_schema_migrations_applied_at_utc`, `ck_schema_migrations_schema_version_positive`.
- `user_authorization_fences`: primary key on `user_id`; CHECK constraints `ck_user_authorization_fences_user_id_positive`, `ck_user_authorization_fences_version_nonnegative`, `ck_user_authorization_fences_reason`, `ck_user_authorization_fences_initial_state`, `ck_user_authorization_fences_transition_state`, `ck_user_authorization_fences_reason_matches_block`.

CHECK expressions are read from PostgreSQL catalogs and converted to a token stream by a SQL-aware lexer. The lexer removes comments and insignificant whitespace outside quoted identifiers/string literals, preserves literal contents and operators, and rejects unsupported lexical constructs rather than guessing. It does not rewrite or reorder boolean expressions. The resulting token sequence is serialized as an array of strings. This deliberately favors a safe false mismatch over an unsafe equivalence guess.

Version 1 supports only the PostgreSQL major version explicitly recorded in the fingerprint. A major-version change requires a new fingerprint format or a separately reviewed compatibility mapping; it must not be silently normalized.

### 4.3 Indexes

Index records include name, access method, uniqueness, primary flag, validity, readiness, ordered key-column/expression identities, included columns, per-key sort/null-order flags, and predicate expression or null.

Version 1 expects only the primary-key indexes and the unique schema-version index implied by the listed constraints. No additional standalone index is expected. Indexes backing constraints must be linked to their owning constraint in the record. Invalid, not-ready, partial, expression-based or unexpected indexes cause mismatch.

### 4.4 Function

The function record includes:
- exact schema-qualified identity and argument signature;
- language;
- return type;
- volatility, strictness, security-definer flag;
- parallel-safety classification;
- function configuration settings;
- exact function source body from the catalog.

For `reject_schema_migrations_mutation()`, the expected language is PL/pgSQL, return type is trigger, security definer is false, and function configuration pins `search_path=pg_catalog`. Function source is compared exactly after decoding the catalog text as UTF-8; it is not whitespace-normalized. A source change is a structural mismatch requiring review.

### 4.5 Triggers

Each trigger record includes name, owning table, timing, event bitset, row/statement level, enabled state, constraint-trigger flag, transition-table presence, and exact referenced function identity.

Version 1 expects:
- `trg_schema_migrations_no_row_mutation`: BEFORE, UPDATE and DELETE, FOR EACH ROW, enabled, calls the exact function above.
- `trg_schema_migrations_no_truncate`: BEFORE, TRUNCATE, FOR EACH STATEMENT, enabled, calls the exact function above.

Any additional trigger on either fingerprinted table is unexpected and fails the comparison.

## 5. Target and namespace resolution

Before catalog collection, a future implementation must verify all of the following without writing:
1. the connected server reports the expected PostgreSQL major version;
2. the configured schema exists and its exact identifier matches the approved target contract;
3. the current schema resolution used by the migration artifacts is exactly that configured schema;
4. the catalog queries are explicitly schema-qualified and do not depend on ambient search_path;
5. the target identity has already passed the separate exact-target allowlist.

The current G374/G376 SQL artifacts use unqualified CREATE statements. Therefore, before any future execution protocol is designed, the owner must approve how the exact target schema is selected and verified for those artifacts. G377 does not retrofit or edit the already approved immutable artifacts.

## 6. Comparison and result semantics

The collector must return either a complete fingerprint or a typed collection error. Partial catalog results must never be hashed as if complete.

Comparison is exact:
- exact canonical bytes and digest match the expected contract: STRUCTURE_MATCH;
- missing, extra, duplicate, malformed or different object facts: STRUCTURE_MISMATCH;
- catalog permission failure, unsupported server version, ambiguous schema resolution, query failure or incomplete result: STRUCTURE_UNAVAILABLE.

No automatic repair, DDL, cleanup, bootstrap, seeding or migration replay is permitted for any mismatch or unavailable state.

Migration reconciliation must combine:
- exact approved target identity;
- immutable receipt key/checksum/schema version;
- expected predecessor/resulting version;
- complete structural fingerprint.

A receipt without matching structure is NEEDS_REVIEW. Structure without the exact receipt is also NEEDS_REVIEW unless the full exact predecessor state is proven by a separate reconciliation contract. Absence of a receipt alone never proves that a migration did not run.

Startup readiness is read-only and fail-closed. It may report the safe result category and non-secret diagnostic identifiers; it must not expose connection strings, credentials, raw SQL parameter values, user identifiers, payment data or provider references.

## 7. Required verification before implementation approval

A future implementation proposal must include tests for:
1. byte-for-byte deterministic canonical serialization across repeated catalog reads;
2. stable ordering independent of catalog row order;
3. correct UTF-8/JSON escaping and null handling;
4. rejection of duplicate identities and incomplete catalog responses;
5. column order/type/nullability/default changes;
6. missing, extra and altered constraints;
7. CHECK-expression lexer behavior for quoted identifiers, strings, comments and operators;
8. index key order, uniqueness, validity, included columns and predicates;
9. function body, language, security and configuration changes;
10. trigger timing/events/level/enabled/function changes;
11. wrong schema, ambiguous schema resolution and unsupported PostgreSQL major version;
12. no OIDs or other cluster-local values in the canonical output;
13. fail-closed behavior on catalog permission/query errors;
14. no writes or side effects during fingerprint collection;
15. known canonical-document SHA-256 test vectors.

Static/fake catalog tests can validate serialization and comparison logic. A disposable PostgreSQL integration target is required to validate real catalog extraction and deparsing. That target must be separately named and approved before connection; G377 grants no such approval.

## 8. Open decisions retained for later approval

The following are intentionally not silently decided here:
- exact PostgreSQL major version supported by the first runtime;
- exact target schema name and approved schema-selection procedure for the unqualified G374/G376 artifacts;
- role/ownership/grant verification contract;
- whether later application tables are added to this fingerprint or represented by separate versioned contracts;
- the disposable PostgreSQL target and its backup/recovery procedure.

These decisions must be resolved before implementing a production-capable collector or migration runner.

## 9. G377 completion boundary

G377 defines the v1 structural fingerprint envelope, catalog scope, canonical facts, comparison semantics and verification matrix. It is design-only.

No Python source, tests, SQL, migration manifest, database connection, Neon access, ledger bootstrap, migration execution, runtime readiness wiring, production configuration, merge, PR or deployment is included or authorized by this generation.

Next logical work is a read-only design review of G377 against the exact G374/G376 artifacts, followed by a separate owner decision on the open target/schema/version questions. Runner and readiness implementation remain separately gated.
