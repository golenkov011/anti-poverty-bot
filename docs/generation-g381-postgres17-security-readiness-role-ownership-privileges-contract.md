# G381 — PostgreSQL 17 security-readiness contract for role, ownership and effective privileges

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 39d2c0cf95de6c7105bffb922ec0be750c29c071
Scope: source-derived security contract only. No target selection, credentials, database connection, catalog inspection, SQL execution, role creation or grant changes.

## 1. Purpose and security claim

G381 defines what a future PostgreSQL 17 readiness check must prove before the bot is allowed to use PostgreSQL USER_DATA capabilities.

The claim is deliberately narrow:

> The application runtime identity cannot become a schema/object owner, migration executor or recovery administrator; cannot create or replace objects in the protected schema; cannot mutate the migration ledger; and has only the explicitly approved application-data privileges required by the runtime query inventory.

This is not proved by the structural fingerprint. A structurally correct table or trigger can still be controlled by an over-privileged runtime role.

G381 is a contract, not an implementation. The actual schema name, role names, database, provider, grants and target remain unapproved.

## 2. Security boundaries and role classes

G378 defines four logical role classes. G381 fixes their required security properties without assigning real role names.

### 2.1 Schema/object owner

Required:
- NOLOGIN;
- NOSUPERUSER;
- NOCREATEDB;
- NOCREATEROLE;
- NOREPLICATION;
- NOBYPASSRLS;
- owns only the approved migration-managed schema and objects, subject to the final ownership manifest;
- is not used as the bot's connection identity;
- has no routine credential exposed to the application runtime.

The owner is a trust boundary. It can alter or drop its objects and can bypass ordinary ledger trigger protection. Therefore it must not be reachable by the runtime role through direct or transitive membership or ownership chains.

### 2.2 Migration executor

Required:
- LOGIN only for the separately approved migration operation;
- NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOREPLICATION and NOBYPASSRLS;
- does not own the schema, tables, function or triggers;
- no direct CREATE privilege on the protected schema;
- no direct UPDATE, DELETE or TRUNCATE privilege on the migration ledger;
- may assume the dedicated owner role only through a separately approved, explicit SET ROLE path during the migration transaction;
- membership must not grant inherited owner privileges to the executor outside that explicit role switch;
- no ADMIN OPTION and no alternate transitive path to a superuser, database owner, schema owner or recovery administrator.

The exact PostgreSQL 17 membership options must be inspected. For the one approved owner membership edge, the expected state is SET TRUE, INHERIT FALSE, ADMIN FALSE; all other privileged membership paths are rejected. If a provider cannot expose enough metadata to prove this, readiness is unavailable.

### 2.3 Application runtime

Required:
- LOGIN;
- NOSUPERUSER;
- NOCREATEDB;
- NOCREATEROLE;
- NOREPLICATION;
- NOBYPASSRLS;
- does not own the database, protected schema, ledger, trigger function, fence table or any migration-managed object;
- has no direct or transitive membership path to the owner, migration executor or recovery administrator;
- has no ability to SET ROLE to any privileged role;
- has no CREATE privilege on the database or protected schema;
- has no TEMP privilege on the database unless a separately reviewed runtime requirement proves it necessary;
- has no UPDATE, DELETE or TRUNCATE privilege on schema_migrations;
- has no INSERT privilege on schema_migrations;
- cannot alter/drop the ledger table, its constraints, indexes, trigger function or triggers;
- receives only the explicitly approved application-data privileges from the final runtime query inventory.

The runtime role may have USAGE on the protected schema and may read the migration ledger only if startup readiness explicitly requires it. This is a separate, minimal grant decision. No default is assumed.

### 2.4 Recovery administrator

Required:
- out-of-band human-controlled identity;
- never present in bot environment variables, deployment secrets, worker process or routine migration automation;
- use limited to separately authorized backup/restore and exceptional recovery;
- every use is an explicit operational event.

Its exact role attributes and provider control plane are part of the future target contract, not selected here.

## 3. Exact catalog evidence inventory

All catalog reads must be read-only, use explicit pg_catalog qualification and run against one exact approved PostgreSQL 17 target. Do not collect password hashes, secrets, connection strings or user rows.

### 3.1 Server, database and session identity

Collect:
- current_database();
- session_user;
- current_user;
- current_setting('server_version_num');
- current_setting('search_path');
- current_schemas(true);
- current_setting('role');
- current transaction isolation and read-only state.

Require:
- server major version exactly 17;
- database and session/current identities match the approved target contract;
- no unexpected SET ROLE state;
- namespace and search_path invariants from G378 hold;
- collector executes read-only.

A connection URL or environment variable is not sufficient proof of target identity.

### 3.2 Role attributes

Use pg_catalog.pg_roles for the four exact approved role names. Collect only:
- role name;
- LOGIN/NOLOGIN;
- SUPERUSER;
- CREATEDB;
- CREATEROLE;
- INHERIT;
- REPLICATION;
- BYPASSRLS;
- connection limit;
- validity timestamp, where applicable.

Do not query or expose pg_authid.rolpassword. Reject duplicate/missing role identities and unexpected role attributes. The exact role names are unresolved until owner approval.

### 3.3 Membership closure

Use pg_catalog.pg_auth_members and PostgreSQL 17 membership option columns:
- roleid;
- member;
- grantor;
- admin_option;
- inherit_option;
- set_option.

Resolve OIDs to role names for evidence; do not serialize OIDs.

Compute the full transitive membership graph, not just direct edges. Detect:
- cycles;
- any path from runtime to owner, migration executor or recovery administrator;
- any path granting runtime SET ROLE to a privileged role;
- inherited privileges reaching runtime from a privileged role;
- unexpected ADMIN OPTION;
- unexpected role memberships for all four managed role classes.

For the migration executor, allow only the explicitly approved owner-role membership edge with SET TRUE, INHERIT FALSE, ADMIN FALSE. No other privileged path is allowed. This is a target-specific contract rule; it must not be generalized to arbitrary role membership.

If the graph cannot be fully read, return SECURITY_UNAVAILABLE.

### 3.4 Ownership

Inspect ownership of:
- the approved schema;
- user_authorization_fences;
- schema_migrations;
- reject_schema_migrations_mutation();
- both ledger triggers through their parent relation/function linkage;
- all objects in the protected schema that are part of the approved inventory.

Use pg_catalog.pg_namespace, pg_catalog.pg_class, pg_catalog.pg_proc, pg_catalog.pg_trigger, and the corresponding owner role identities. Use pg_catalog.pg_shdepend where needed to detect shared-dependency/ownership relationships.

Expected:
- protected schema and migration-managed objects are owned by the dedicated NOLOGIN owner role;
- none is owned by runtime or migration executor;
- no unexpected object owner exists in the protected schema;
- no object is owned by PUBLIC or an unexpected role.

Trigger ownership is not independent in PostgreSQL: triggers are attached to their table. Report the table owner and trigger/function linkage; do not invent a separate trigger-owner field.

### 3.5 Database and schema privileges

Use effective privilege functions and catalog evidence:
- pg_catalog.has_database_privilege;
- pg_catalog.has_schema_privilege;
- pg_catalog.pg_database;
- pg_catalog.pg_namespace;
- ACL expansion functions such as aclexplode where required;
- pg_catalog.pg_roles and membership closure.

For runtime:
- CONNECT must be allowed for the exact target database;
- CREATE must be false;
- TEMPORARY must be false unless separately approved;
- protected schema USAGE is allowed only if required;
- protected schema CREATE must be false.

For migration executor:
- no direct schema CREATE outside the explicit owner-role SET ROLE transaction;
- effective privilege after role switch must match the migration contract only.

For owner:
- schema ownership is expected; all owner privileges are inherent and must remain outside runtime.

Inspect PUBLIC grants and effective privileges. Checking only explicit ACL rows is insufficient because ownership, PUBLIC, and inherited memberships can change effective rights.

### 3.6 Object privileges and ledger protection

Use:
- pg_catalog.has_table_privilege;
- pg_catalog.has_any_column_privilege where column ACLs exist;
- pg_catalog.has_function_privilege;
- pg_catalog.pg_class.relacl;
- pg_catalog.pg_proc.proacl;
- pg_catalog.aclexplode;
- pg_catalog.pg_default_acl.

For schema_migrations, runtime must have no INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES or TRIGGER privilege, including privileges obtained through PUBLIC, inherited roles or column-level grants. SELECT is permitted only if explicitly included in the startup-readiness query inventory.

The migration executor must have no direct DML mutation privileges on the ledger. The migration runner's receipt INSERT must be provided through the approved owner-role execution boundary. If the eventual implementation chooses a different receipt-write model, that is a new security design decision and must not be silently inferred.

For user_authorization_fences, the runtime permission set is unresolved. The final application query inventory must state whether the runtime reads or writes fences directly or only through a narrowly scoped capability. Until then, do not issue a blanket grant.

For all other application tables, derive an exact object/column/action allowlist from the runtime query inventory. No broad ALL PRIVILEGES, schema-wide future grants, or GRANT ALL ON ALL TABLES shortcut is allowed.

### 3.7 Default privileges and PUBLIC

Inspect pg_catalog.pg_default_acl for:
- the protected schema;
- the owner role;
- any role that can create objects in the protected schema.

Check both global and schema-specific default privileges. Reject any default grant that would give runtime or PUBLIC access to future migration-managed tables, sequences, functions or types beyond the approved allowlist.

Inspect PUBLIC privileges on:
- database;
- schema;
- both tables;
- trigger function;
- all objects in the protected schema.

Do not assume PUBLIC has no privileges because a role-specific ACL looks restrictive.

### 3.8 Function security and execution paths

For the ledger trigger function and all routines in the protected schema, inspect:
- prosecdef (SECURITY DEFINER);
- function owner;
- language;
- configuration (proconfig);
- volatility and parallel-safety metadata;
- effective EXECUTE privileges;
- overloads and same-named functions;
- unexpected routines capable of altering protected objects or bypassing the ledger triggers.

The G376 trigger function must remain SECURITY INVOKER (prosecdef = false) and have the exact pinned search_path=pg_catalog configuration. Structural identity is checked by G379; ownership and ACL safety are checked here.

Reject unexpected SECURITY DEFINER functions in the protected schema unless a separate owner-approved exception names the exact routine, owner, fixed search_path, reviewed body, and permitted caller set.

## 4. Effective privilege matrix and unresolved application grants

The following prohibitions are fixed by G378/G381:
- runtime cannot own protected objects;
- runtime cannot create in the protected schema;
- runtime cannot mutate the migration ledger;
- runtime cannot become owner, migration executor or recovery administrator;
- PUBLIC cannot create in the protected schema or mutate the ledger;
- migration executor cannot directly mutate the ledger outside the approved receipt-write boundary.

The following remain unresolved and require a source-derived runtime query inventory plus owner approval:
- runtime SELECT/INSERT/UPDATE/DELETE permissions for every application table;
- whether runtime may SELECT the migration ledger for readiness;
- whether runtime needs direct access to Authorization Fence rows;
- any sequence, function, type or large-object privileges;
- exact owner/executor/runtime/recovery role names;
- database CONNECT and TEMP policy for non-runtime roles;
- provider-level backup/restore and administrative access controls.

No grant SQL may be authored from this document alone. A permission matrix is not a GRANT authorization.

## 5. Typed readiness result contract

The future read-only security checker returns one of:

- SECURITY_MATCH: every required role, membership, ownership, effective privilege, default privilege, PUBLIC ACL and function-security fact matches the approved target-specific manifest.
- SECURITY_MISMATCH: collection completed and one or more facts differ from the approved manifest or prohibited privilege is present.
- SECURITY_UNAVAILABLE: a required catalog view/function/ACL is unreadable, a membership path cannot be resolved, or the snapshot is incomplete.
- SECURITY_TARGET_MISMATCH: database, server, schema or current session identity differs from the approved target contract.
- SECURITY_MANIFEST_MISSING: exact role names, grants or target-specific application permission manifest have not been approved.

Only SECURITY_MATCH is a positive result. No warning-only mode, partial match or auto-repair is permitted.

STRUCTURE_MATCH from G379 and SECURITY_MATCH from G381 are independent. PostgreSQL USER_DATA readiness requires both, plus a separate data-bootstrap/fence completeness proof and application contract tests. None of these alone authorizes production activation.

## 6. Snapshot and evidence rules

The future checker must:
1. use a read-only REPEATABLE READ transaction;
2. verify server/database/session identity first;
3. collect all role, membership, ownership, ACL, default-privilege and function facts in one consistent snapshot;
4. resolve all OIDs to stable names before serializing evidence;
5. retain the approved manifest version and exact evidence for review;
6. return no partial positive result after any query failure;
7. never change roles, grants, ownership, default privileges or database settings;
8. never expose secrets, password hashes, user rows or connection strings.

The checker must not use a privileged role to inspect itself and then report the runtime identity as safe. Evidence must distinguish the inspecting identity from the runtime identity whose effective privileges are being evaluated.

## 7. Required PostgreSQL 17 test plan

Before implementation approval, tests on an explicitly approved disposable PostgreSQL 17 instance must prove:
1. direct and transitive runtime membership to owner is rejected;
2. runtime SET ROLE path to owner or executor is rejected;
3. inherited membership privileges are detected;
4. ADMIN OPTION is detected;
5. unexpected superuser/database/schema flags are detected;
6. runtime ownership of any protected object is rejected;
7. runtime CREATE on database/schema is rejected;
8. PUBLIC CREATE and ledger mutation grants are detected;
9. direct, inherited and column-level ledger mutation privileges are detected;
10. default privileges that grant future runtime access are detected;
11. SECURITY DEFINER function in protected schema is detected;
12. trigger function body/configuration/owner/ACL are checked against separate structural/security manifests;
13. missing catalog privileges return SECURITY_UNAVAILABLE, not SECURITY_MATCH;
14. incomplete membership graph or ACL evidence fails closed;
15. role changes concurrent with inspection cannot produce a mixed positive snapshot;
16. exact target mismatch returns SECURITY_TARGET_MISMATCH;
17. the inspecting identity cannot be confused with the runtime identity under evaluation.

Fake-driver tests can validate checker branching and error semantics, but only real PostgreSQL 17 integration tests can prove catalog semantics, membership closure, SET ROLE behavior and effective privileges.

## 8. Implementation prerequisites and safe next steps

The next source-only task is to build a runtime SQL/object-access inventory from repository source and map each call site to its required database operation. This can define the minimum application privilege manifest without selecting actual role names or granting anything.

After that, the owner must separately approve:
- exact target identity and disposable instance;
- exact schema and role names;
- backup/restore plan;
- final application privilege manifest;
- catalog inspection permission.

Only then can the owner consider authorizing the read-only collector and disposable-instance integration tests. Runner implementation, ledger bootstrap, migration execution, PostgreSQL adapters, production configuration and activation remain separate gates.

## 9. Safety boundary

G381 is a design contract only.

No code, tests, SQL grant scripts, migration, database connection, Neon access, catalog inspection, role creation, grant change, ledger bootstrap, fence seeding, runtime backend switch, payment enablement, merge, PR or deployment was performed.

## 10. PostgreSQL 17 references

- Role attributes: https://www.postgresql.org/docs/17/view-pg-roles.html
- Role membership catalog: https://www.postgresql.org/docs/17/catalog-pg-auth-members.html
- Privilege inquiry functions: https://www.postgresql.org/docs/17/functions-info.html
- Privileges: https://www.postgresql.org/docs/17/ddl-priv.html
- Default privileges: https://www.postgresql.org/docs/17/sql-alterdefaultprivileges.html
- ACL functions: https://www.postgresql.org/docs/17/functions-info.html
- Shared dependencies: https://www.postgresql.org/docs/17/catalog-pg-shdepend.html
