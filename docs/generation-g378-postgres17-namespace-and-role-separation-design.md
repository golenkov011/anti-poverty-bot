# G378 — PostgreSQL 17 schema namespace and role-separation design

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: eeb316f0468694d502c1e82462088762fa758d78
Scope: source-derived design only; no target selection, database access, implementation or execution.

## 1. Purpose

G378 closes two design gaps carried forward by G377-R2:
- how the immutable, unqualified G374/G376 SQL artifacts can be applied to one exact approved schema without editing their bytes;
- what ownership and privilege separation must be proven independently of the structural fingerprint.

The owner has approved PostgreSQL 17 as the target major version (G377-R3). The exact schema name, target database, target host, role names and disposable instance remain unapproved and are deliberately not inferred.

This document is a proposal for a future target contract. It does not authorize implementation, target inspection, connection, bootstrap, migration execution, grants, role creation, or runtime changes.

## 2. Schema selection for immutable unqualified artifacts

### 2.1 Required invariant

Both approved artifacts contain unqualified CREATE statements. Their bytes and G376 manifest checksums are immutable. Therefore, a future runner must establish a transaction-local namespace in which:
- `current_schema()` is exactly the owner-approved schema identifier;
- the G374/G376 CREATE statements create objects in that schema;
- function and trigger references resolve only to the intended objects;
- no ambient session setting or caller-provided SQL fragment can change the target;
- all later catalog reads address the schema explicitly, not through search_path.

The schema identifier is configuration data, not SQL text. It must be validated as an exact identifier and quoted by a trusted identifier-quoting routine. It must never be interpolated as an unquoted string or accepted from an arbitrary connection URL.

### 2.2 Proposed transaction protocol

After exact target identity verification, and inside the same transaction that will execute an immutable artifact:

1. Verify the configured schema exists in the connected database and is an ordinary, non-system schema.
2. Verify its exact catalog name equals the separately approved schema identifier.
3. Reject `pg_catalog`, `information_schema`, `pg_toast`, temporary schemas, and any schema name reserved by PostgreSQL or the application.
4. Set a transaction-local search path containing only the exact quoted target schema. Do not append caller-controlled entries.
5. Verify `current_schema()` equals the exact approved schema name.
6. Verify the session has no active temporary namespace that could shadow relation/type lookup; if a temporary namespace is present or cannot be ruled out, reject the session.
7. Execute only the exact raw artifact bytes whose SHA-256 matches the approved manifest.
8. Before commit, verify every created object resolves to the exact approved schema by catalog identity.
9. Use explicit schema qualification for every subsequent catalog query; never rely on search_path for fingerprint collection.
10. Commit the DDL and immutable receipt in the same transaction, as specified by G375.

The runner must use a driver-safe identifier-quoting operation for the schema identifier. SQL value parameters cannot substitute for identifiers. It must not build the SET statement by concatenating untrusted input.

### 2.3 Namespace hardening

The approved schema must be trusted and protected:
- no untrusted application user may have CREATE on it;
- no application runtime role may own it or alter its objects;
- no untrusted role may create shadow objects in it;
- no temporary namespace may influence the migration session;
- the migration session must not inherit unexpected role/session settings that change namespace resolution.

The G374/G376 SQL artifacts must not be rewritten to add schema qualifiers because that would invalidate the approved raw-byte checksums. If the proposed transaction-local mechanism cannot be proven against PostgreSQL 17 in isolated integration tests, stop and prepare a new immutable migration artifact/version through a separate owner approval. Do not improvise a SQL rewrite at runtime.

### 2.4 Required PostgreSQL 17 verification

Before approving runner implementation, tests against a separately approved disposable PostgreSQL 17 target must demonstrate:
- exact schema selected despite a different database default search_path;
- `current_schema()` is the approved schema;
- unqualified CREATE TABLE/FUNCTION/TRIGGER statements land only in the approved schema;
- function and trigger references resolve to the intended zero-argument function;
- objects with colliding names in another schema do not capture creation or resolution;
- temporary schema presence is rejected or safely neutralized;
- schema names requiring identifier quoting are handled correctly;
- rollback leaves no created objects or receipt;
- catalog verification returns the exact schema-qualified identities.

Fake-driver tests cannot prove actual PostgreSQL namespace resolution.

## 3. Ownership and role separation contract

The structural fingerprint remains structural-only. Production readiness must independently prove a role/ownership contract.

### 3.1 Logical role classes

Actual role names are target-specific and remain an owner decision. The minimum logical classes are:

1. **Schema/object owner** — a dedicated NOLOGIN owner role that owns the approved schema and migration-managed objects. It is not used by the bot process.
2. **Migration executor login** — a narrowly controlled operational login used only for explicitly approved migrations. It may assume the owner role only for the duration of a migration transaction, using an explicitly granted role membership. Its direct privileges must not bypass that boundary.
3. **Application runtime login** — the bot's normal database identity. It is not a member of the owner or migration roles, owns no schema objects, cannot create objects, and cannot alter/drop/truncate migration-managed objects.
4. **Administrative recovery identity** — an out-of-band human-controlled identity for backup/restore and exceptional recovery. It is not present in application environment variables and is not used by normal migration automation.

Do not use one shared role for migration and runtime. Do not give the runtime login superuser, database-owner, schema-owner or migration-owner privileges.

### 3.2 Minimum privilege matrix

| Capability | Schema/object owner | Migration executor | Application runtime | Recovery administrator |
|---|---|---|---|---|
| Own approved schema/objects | yes | no, except temporary SET ROLE execution | no | administrative control |
| CREATE in approved schema | yes | only while assuming owner role | no | administrative control |
| Run approved DDL | yes | only through approved runner and owner-role assumption | no | exceptional only |
| Read migration ledger | yes | yes | only if readiness requires it | yes |
| INSERT migration receipt | yes | only through approved runner | no | exceptional only |
| UPDATE/DELETE/TRUNCATE ledger | no routine path | no routine path | no | exceptional recovery only |
| Seed Authorization Fence | separate approved migration/bootstrap only | no general-purpose access | no | exceptional only |
| Own or alter application data | per separately approved ownership model | no by default | only required application DML | administrative control |

The matrix is a minimum separation model, not a grant script. Exact grants must be derived from the final runtime query inventory and verified against actual role memberships and inherited privileges.

### 3.3 Ledger immutability and bypass controls

The G376 trigger blocks ordinary UPDATE, DELETE and TRUNCATE. It does not protect against the object owner, a superuser, or a role able to alter/drop the trigger.

Therefore:
- runtime must not own the ledger, trigger function, or schema;
- runtime must not inherit any role that can mutate or replace those objects;
- migration executor must not receive direct UPDATE/DELETE/TRUNCATE grants;
- only the owner/recovery boundary can bypass ordinary protections, and every such use is an explicit operational event outside normal bot execution;
- default privileges must not accidentally grant future write access to runtime;
- membership closure and inherited privileges must be inspected, not just direct GRANT rows.

The runner's ability to insert a receipt must be constrained to the approved migration path. PostgreSQL grants cannot by themselves prove that an executor inserts only a correct receipt; the runner's exact artifact/checksum/transaction protocol remains essential.

### 3.4 Readiness evidence

A future read-only security readiness check must verify, at minimum:
- exact current_user and session_user identities;
- expected NOLOGIN/LOGIN attributes for each role class;
- no SUPERUSER, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS for runtime or migration executor;
- no unexpected role memberships, including transitive membership;
- exact schema owner and schema CREATE/USAGE privileges;
- exact owners of the two tables, function and triggers;
- no runtime ownership or mutation privileges on ledger objects;
- no runtime CREATE privilege on the target schema or database;
- effective privileges, not only direct ACL entries;
- relevant default privileges;
- no unexpected PUBLIC grants;
- no unexpected SECURITY DEFINER functions or alternate trigger paths affecting the ledger.

If any role, membership, owner, ACL or default-privilege fact is unreadable or differs from the approved target contract, return SECURITY_UNAVAILABLE or SECURITY_MISMATCH and fail closed. Do not repair privileges automatically.

This check is separate from the G377 structural fingerprint. STRUCTURE_MATCH must never imply SECURITY_MATCH.

## 4. Target contract still required

Before any target inspection or execution, the owner must separately approve a target contract containing:
- exact PostgreSQL 17 provider/instance identity;
- exact database name;
- exact schema name;
- expected migration executor login and schema/object owner role names;
- expected application runtime role name;
- allowed host/endpoint identity and TLS expectations;
- exact disposable-target designation;
- backup/snapshot identifier and restore procedure;
- expiration/cleanup policy for the disposable target.

No current Neon branch, project name, region, database name, role name, or default schema is assumed by this document.

## 5. Updated G377 implementation prerequisites

The following design work can proceed without a live target:
1. define canonical JSON record shapes and deterministic field ordering;
2. define the PostgreSQL 17 CHECK-constraint golden capture protocol, with expected fixtures captured only from a separately approved disposable instance;
3. define catalog query inventory and typed collection errors;
4. define the target-identity and role-security contract interfaces without real credentials or identifiers.

The following remain blocked:
- collecting actual CHECK deparse golden values;
- proving schema/search_path behavior against a real PostgreSQL 17 server;
- finalizing target-specific grants and owner identities;
- writing or executing the migration runner;
- connecting to Neon or another database;
- ledger bootstrap, fence seeding or migration execution;
- runtime backend switch, production activation, merge, PR or deployment.

## 6. Adversarial review notes

The proposed single-schema search_path mechanism is intentionally conservative but is not yet proven. PostgreSQL implicitly searches pg_catalog before ordinary search_path entries unless pg_catalog is explicitly positioned; temporary schemas have special lookup behavior. The implementation must test the actual PostgreSQL 17 resolution rules rather than assuming a textual search_path is sufficient. If the tests cannot establish deterministic resolution for the immutable artifacts, this approach is rejected and a new migration-artifact approval is required.

The role model also needs actual PostgreSQL integration tests for inherited membership, SET ROLE behavior, default privileges, PUBLIC grants, ownership and effective privileges. Checking only information_schema grants or direct ACL entries is insufficient.

## 7. Completion boundary

G378 is a design proposal only. It records no owner approval for a schema name, role names, target, grants or execution.

No Python source, test files, SQL, manifest, database connection, Neon access, catalog inspection, role creation, grant change, ledger bootstrap, migration execution, seed, runtime change, merge, PR or deployment was performed.
