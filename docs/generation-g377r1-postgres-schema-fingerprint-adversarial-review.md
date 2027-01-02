# G377-R1 — Adversarial review of PostgreSQL schema fingerprint v1

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Reviewed contract: docs/generation-g377-postgres-schema-structural-fingerprint-v1-contract.md
Compared artifacts:
- migrations/postgres_user_authorization_fence_v1.sql (G374)
- migrations/postgres_schema_migrations_ledger_v1.sql (G376)
- migrations/postgres_migration_manifest_v1.json (G376)
Scope: read-only source review; no database or runtime access.

## 1. Verdict

G377 is a useful architectural direction, but it is not yet a sufficiently deterministic implementation contract. Several structural details are described in prose without a complete canonical schema, and some expected values are not pinned to the approved SQL artifacts. Implementing a collector from this version would require engineers to make consequential choices independently, creating a risk that different implementations produce different fingerprints or accept a structurally altered database.

Recommendation: keep G377 as a design draft and prepare a narrow G377-R2 contract amendment before authorizing collector or runner implementation. Do not execute migrations or inspect a database as part of this correction.

## 2. Findings

### F1 — Canonical nested serialization is incomplete (BLOCKER)

G377 fixes the top-level JSON field order, but says nested objects use field order "defined in this contract" without actually defining a complete ordered schema for every nested record and attribute object.

It also does not define whether each object record's attributes are represented as a fixed ordered object, a typed array of name/value pairs, or another exact shape. Without this, byte-for-byte serialization is not reproducible.

Required correction:
- publish the complete JSON shape for every record kind;
- specify exact field order, types, nullability and enum spellings for every nested field;
- define the exact ordering key and tie-breaker for every nested array;
- include at least one complete canonical example and its independently verifiable SHA-256 vector.

### F2 — Expected table column contract is not enumerated (BLOCKER)

G377 says the tables have ordered columns and refers to "the four approved tables", while the reviewed G374/G376 artifacts create two tables. It does not list the exact expected columns, ordinals, PostgreSQL types, nullability, defaults, collation, or expected persistence/RLS values for either table.

The phrase "four approved tables" is inconsistent with the two artifacts in scope and appears to be an editorial error.

Required correction:
- explicitly enumerate all columns from both immutable SQL artifacts;
- correct "four approved tables" to "two approved tables";
- pin each column's ordinal, name, catalog type identity, NOT NULL, default, generated/identity and collation expectations;
- define the expected relation kind, persistence and RLS flags.

### F3 — Index expectations are not exact enough (BLOCKER)

G377 expects primary-key indexes and the unique schema-version index but does not pin exact index names, constraint ownership links, access method, key attributes and expected index flags. A future implementation may accidentally normalize distinct indexes into the same representation.

Required correction:
- list the expected index identity for each named constraint;
- define exact key columns/order and all flags for each index;
- explicitly reject all extra indexes, including invalid or not-ready indexes.

### F4 — CHECK expression canonicalization is underspecified (BLOCKER)

The contract proposes a SQL-aware lexer over catalog-deparsed CHECK expressions, but does not define a grammar, token categories, escape handling, dollar-quoted strings, Unicode identifiers, operator tokenization, or how PostgreSQL's inserted casts/parentheses/schema qualifications are handled. "Reject unsupported lexical constructs" is not testable until supported constructs are enumerated.

There is also a semantic distinction between hashing the original source expression and parsing PostgreSQL's normalized catalog representation. The implementation must not accidentally compare one representation to the other.

Required correction:
- choose one source of truth: exact expected catalog-deparsed expression for the pinned PostgreSQL major, or a formally specified lexer/token grammar;
- pin expected normalized expressions for all ten CHECK constraints;
- reject any catalog expression not matching the expected token sequence;
- add golden tests for quoted strings, escaped quotes, regexes, parentheses, casts and operators actually present in G374/G376.

### F5 — Function body is not pinned to an expected value (BLOCKER)

G377 says to compare the catalog function source body exactly, but it does not state the exact expected `prosrc` body derived from the immutable G376 SQL artifact. Merely requiring exact comparison does not define what the expected bytes are.

Required correction:
- specify the exact expected function source body, including newline policy;
- pin expected language, return type, volatility, strictness, security, parallel safety and function configuration values;
- clarify whether the function source is extracted from the approved artifact or stored as a literal golden value in the contract.

### F6 — PostgreSQL major version and target schema remain open (IMPLEMENTATION GATE)

G377 correctly leaves the first supported PostgreSQL major version and schema-selection procedure unresolved. This is a legitimate approval gate, not a defect to guess around.

The approved G374/G376 files use unqualified CREATE statements. A future execution process must establish exactly which schema receives those objects, without modifying the already-approved immutable artifacts or trusting ambient search_path.

Required correction:
- retain the implementation block until owner selects a supported PostgreSQL major version and exact target schema/selection procedure;
- define a safe transaction-local schema selection mechanism compatible with the unqualified artifacts, then verify actual created object namespace;
- do not alter the approved SQL bytes or manifest checksums.

### F7 — Fingerprint v1 omits security/ownership facts by design (ACCEPTED TRADE-OFF, BUT SEPARATE GATE)

G377 excludes owners, grants, default privileges and role attributes. This is acceptable only if the fingerprint is explicitly described as a structural-only fingerprint and a separate role/privilege readiness contract is mandatory before production.

The immutable ledger triggers do not protect against table/function owners or superusers. Therefore, a matching structural fingerprint cannot establish immutability against privileged roles.

Required correction:
- retain the exclusion but add an explicit dependency on a separate role/ownership/grants verification contract before production readiness;
- never label STRUCTURE_MATCH as full database security readiness.

### F8 — Scope phrase and expected catalog inventory need reconciliation (EDITORIAL / CONTRACT)

G377 includes tables, constraints, indexes, one function and two triggers. It excludes unrelated objects, but does not fully specify how same-named objects, partitioning, inherited tables, temporary objects, extension-owned dependencies, or multiple matching function overloads are handled.

Required correction:
- require exactly one object for each expected qualified identity;
- reject partitioned/foreign/temporary relations and inheritance/partition children for these expected ordinary tables;
- reject overloaded same-named function candidates unless the exact zero-argument identity resolves uniquely;
- reject unexpected dependencies that change the expected function or trigger target.

## 3. Reconciliation against G374/G376

The following artifact facts are visible in the reviewed SQL and should become explicit golden expectations in G377-R2:

G374 table `user_authorization_fences`:
- `user_id BIGINT NOT NULL`
- `authorization_version BIGINT NOT NULL`
- `dispatch_blocked BOOLEAN NOT NULL`
- `reason TEXT NULL`
- `updated_at TEXT NOT NULL`
- one primary key on `user_id`;
- six named CHECK constraints.

G376 table `schema_migrations`:
- `migration_key TEXT NOT NULL`
- `checksum TEXT NOT NULL`
- `applied_at TEXT NOT NULL`
- `schema_version BIGINT NOT NULL`
- primary key on `migration_key`;
- unique constraint on `schema_version`;
- four named CHECK constraints.

G376 function:
- zero-argument PL/pgSQL trigger function `reject_schema_migrations_mutation()`;
- `search_path` pinned to `pg_catalog`;
- raises exception with SQLSTATE `55000`.

G376 triggers:
- BEFORE UPDATE OR DELETE, row-level on `schema_migrations`;
- BEFORE TRUNCATE, statement-level on `schema_migrations`;
- both execute the function above.

The contract should not infer more than the SQL artifacts establish. In particular, owner/grant privileges and actual PostgreSQL catalog normalization remain separate facts to be verified against a chosen major version and target.

## 4. Safety boundary retained

This review performed source-only reads. It did not:
- connect to PostgreSQL or Neon;
- inspect any target schema or data;
- execute SQL or bootstrap the ledger;
- implement a migration runner, collector or readiness check;
- create tests or run pytest/compile/Actions;
- change runtime configuration, merge, open a PR or deploy.

G376's owner approval remains design/source-artifact approval only. G377 does not authorize implementation, target inspection, bootstrap or migration execution.

## 5. Recommended next step

Prepare G377-R2 as a design-only amendment resolving F1-F5 and F8 with exact golden catalog expectations. Keep F6 as a named owner decision gate. Carry F7 as a mandatory separate production-readiness dependency.

After G377-R2, ask for a focused owner decision only on the unresolved target/schema/version and security-role boundaries. Do not jump directly to runner implementation.
