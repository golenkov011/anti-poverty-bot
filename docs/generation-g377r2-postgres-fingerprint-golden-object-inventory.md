# G377-R2 — PostgreSQL fingerprint v1 golden object inventory

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G377 and G377-R1
Scope: source-derived design amendment only.

## 1. Status and authority

This amendment converts facts directly established by the immutable G374/G376 SQL artifacts into an explicit expected-object inventory. It corrects editorial ambiguity and narrows catalog matching rules.

This is not a complete implementation-ready fingerprint contract. The exact PostgreSQL major version and target schema remain owner decisions. Catalog-deparsed CHECK expression golden values cannot be responsibly pinned before the major version is selected and verified against that version. No implementation or target inspection is authorized.

G377-R2 supersedes conflicting descriptive wording in G377 for the inventory below. It does not change G374/G376 SQL bytes, checksums, manifest identities or approvals.

## 2. Exact table inventory

Only these two ordinary permanent tables are in v1 scope. The previous phrase "four approved tables" is incorrect and must be read as "two approved tables".

### 2.1 user_authorization_fences

Expected relation:
- qualified identity: `<approved_schema>.user_authorization_fences`;
- relation kind: ordinary table;
- persistence: permanent;
- row-level security enabled: false;
- row-level security forced: false;
- no inheritance or partitioning;
- no generated or identity columns;
- no column defaults;
- no explicit non-default collation.

Expected columns in ordinal order:

| Ordinal | Name | PostgreSQL type identity | NOT NULL |
|---:|---|---|---|
| 1 | user_id | pg_catalog.int8 | true |
| 2 | authorization_version | pg_catalog.int8 | true |
| 3 | dispatch_blocked | pg_catalog.bool | true |
| 4 | reason | pg_catalog.text | false |
| 5 | updated_at | pg_catalog.text | true |

Expected constraints:
- primary key `pk_user_authorization_fences`, columns [user_id];
- CHECK `ck_user_authorization_fences_user_id_positive`;
- CHECK `ck_user_authorization_fences_version_nonnegative`;
- CHECK `ck_user_authorization_fences_reason`;
- CHECK `ck_user_authorization_fences_initial_state`;
- CHECK `ck_user_authorization_fences_transition_state`;
- CHECK `ck_user_authorization_fences_reason_matches_block`.

Expected index:
- one unique, valid, ready btree primary-key index backing `pk_user_authorization_fences`, one key column `user_id`, no included columns, no predicate, no expression key.

No other index or trigger is expected on this table.

### 2.2 schema_migrations

Expected relation:
- qualified identity: `<approved_schema>.schema_migrations`;
- relation kind: ordinary table;
- persistence: permanent;
- row-level security enabled: false;
- row-level security forced: false;
- no inheritance or partitioning;
- no generated or identity columns;
- no column defaults;
- no explicit non-default collation.

Expected columns in ordinal order:

| Ordinal | Name | PostgreSQL type identity | NOT NULL |
|---:|---|---|---|
| 1 | migration_key | pg_catalog.text | true |
| 2 | checksum | pg_catalog.text | true |
| 3 | applied_at | pg_catalog.text | true |
| 4 | schema_version | pg_catalog.int8 | true |

Expected constraints:
- primary key `pk_schema_migrations`, columns [migration_key];
- unique constraint `uq_schema_migrations_schema_version`, columns [schema_version];
- CHECK `ck_schema_migrations_key`;
- CHECK `ck_schema_migrations_checksum`;
- CHECK `ck_schema_migrations_applied_at_utc`;
- CHECK `ck_schema_migrations_schema_version_positive`.

Expected indexes:
- one unique, valid, ready btree primary-key index backing `pk_schema_migrations`, one key column `migration_key`, no included columns, no predicate, no expression key;
- one unique, valid, ready btree index backing `uq_schema_migrations_schema_version`, one key column `schema_version`, no included columns, no predicate, no expression key.

No other index is expected.

## 3. Exact function and trigger inventory

Expected function identity:
- qualified name: `<approved_schema>.reject_schema_migrations_mutation()`;
- zero input arguments;
- language: `plpgsql`;
- return type: `pg_catalog.trigger`;
- security definer: false;
- strict: false;
- volatility: volatile;
- parallel safety: unsafe;
- function configuration contains exactly `search_path=pg_catalog`.

Expected function body source, with the line breaks shown inside the fenced block treated as significant:

```sql
BEGIN
    RAISE EXCEPTION 'schema_migrations receipts are immutable'
        USING ERRCODE = '55000';
END;
```

The future collector must compare the catalog function body to this exact expected body after defining and testing the catalog text decoding/newline convention for the selected PostgreSQL major version. Do not silently trim or normalize body whitespace.

Expected triggers on `schema_migrations`:
- `trg_schema_migrations_no_row_mutation`: BEFORE UPDATE OR DELETE, FOR EACH ROW, enabled, non-constraint trigger, no transition tables, executes the exact zero-argument function above.
- `trg_schema_migrations_no_truncate`: BEFORE TRUNCATE, FOR EACH STATEMENT, enabled, non-constraint trigger, no transition tables, executes the exact zero-argument function above.

No other triggers are expected on either table.

## 4. Constraint expression handling — still gated

The approved SQL artifacts establish the source expressions, but the actual catalog representation is PostgreSQL-version-dependent. G377's proposed lexer is not sufficiently specified to implement safely.

Until the owner selects the supported PostgreSQL major version, v1 must not claim that CHECK-expression fingerprinting is complete.

After version selection, the implementation contract must pin, for each named CHECK constraint:
1. exact catalog-deparsed definition returned by the selected server version;
2. a golden test fixture captured from that version;
3. a comparison rule that does not treat semantically different expressions as equivalent;
4. a fail-closed result for unknown formatting or unsupported catalog representation.

If catalog deparsing is used, compare the selected version's exact expected output; do not invent a cross-version normalization layer. A PostgreSQL major-version upgrade requires a separately reviewed fingerprint compatibility update.

## 5. Object resolution and unexpected structures

A complete v1 collection must reject:
- missing expected qualified objects;
- duplicate or ambiguous same-name objects;
- an expected table that is partitioned, foreign, temporary, inherited or has partition children;
- any additional constraint, index or trigger on either expected table;
- a same-named function overload or a trigger referencing any function other than the exact qualified zero-argument identity;
- an invalid or not-ready expected index;
- unexpected defaults, collations, generated/identity attributes, RLS state or relation persistence;
- catalog permission/query errors or partial results.

All catalog queries must filter by exact schema OID resolved from the approved schema name, then verify the schema name again in returned rows. OIDs may be used transiently to join catalog rows during one collection, but must never be serialized into the fingerprint.

## 6. Explicit exclusions and production dependency

The v1 fingerprint remains structural only. It does not establish:
- table/function ownership;
- grants, role memberships or default privileges;
- separation of migration-owner, runner and application-runtime roles;
- superuser restrictions;
- data-level bootstrap completeness or authorization-fence coverage.

A separate role/ownership/grants readiness contract is mandatory before production readiness. A STRUCTURE_MATCH result must never be presented as complete database security approval.

## 7. Remaining owner decisions and implementation gates

Still unresolved:
1. supported PostgreSQL major version for v1;
2. exact target schema name;
3. safe schema-selection/verification procedure compatible with the unqualified immutable G374/G376 CREATE statements;
4. role names and ownership/grant verification contract;
5. exact isolated disposable PostgreSQL target and its backup/recovery protocol.

No values may be inferred from a connection URL, ambient search_path, current Neon branch, or application environment.

After these decisions, a separate design revision must pin the selected server's CHECK constraint deparse golden values and canonical JSON examples/hash vectors. Only then can an implementation proposal be considered. Runner, collector, readiness, database access and migration execution continue to require their own explicit approvals.

## 8. Safety boundary

This amendment is derived from source-controlled SQL and manifest only. No PostgreSQL/Neon connection, catalog inspection, SQL execution, ledger bootstrap, migration, seed, source-code implementation, tests, runtime change, merge, PR or deployment was performed.
