# G395 — owner approval packet: PostgreSQL ExternalOperation DDL and static tests

Дата: 2026-12-28  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Исходный HEAD: d32bf8ab0c656dfc114fd21a401c5433e6db9dc4 (G394)  
Тип документа: exact source-only authoring approval request. No DDL or tests have been created by G395.

## 1. Approval requested

Approve authoring one immutable PostgreSQL 17 ExternalOperation schema artifact and focused static structural tests, within the exact boundaries below.

This request follows the already approved G148 Option A / G149 generic ExternalOperation architecture and the G394 reconciliation. It does not request another payment journal.

## 2. Exact files proposed for authoring

1. New immutable SQL artifact:
   - migrations/postgres_external_operation_schema_v2.sql
2. New append-only manifest snapshot:
   - migrations/postgres_migration_manifest_v2.json
3. Focused static structure tests:
   - tests/test_postgres_external_operation_schema.py
4. Implementation report:
   - docs/generation-g395-postgres-external-operation-ddl-implementation-report.md

Existing files remain untouched:
- migrations/postgres_user_authorization_fence_v1.sql (G374);
- migrations/postgres_schema_migrations_ledger_v1.sql (G376);
- migrations/postgres_migration_manifest_v1.json (G376);
- G377-R2 two-table fingerprint v1 inventory.

## 3. Exact schema scope

The new SQL artifact will create only these four tables:
- external_operations;
- external_operation_identity_aliases;
- external_operation_audit_events;
- external_operation_notifications.

It will include:
- all approved columns and PostgreSQL types from G392;
- named PK, UNIQUE, CHECK and FK constraints;
- ON DELETE RESTRICT / ON UPDATE RESTRICT for the three dependent tables;
- all ten indexes from the immutable SQLite ExternalOperation schema artifact;
- one PostgreSQL-native audit immutability trigger function;
- BEFORE UPDATE and BEFORE DELETE row triggers;
- BEFORE TRUNCATE statement trigger for audit events;
- fixed trigger-function search_path = pg_catalog;
- SECURITY INVOKER, not SECURITY DEFINER;
- no data backfill and no user/fence seeding.

The artifact will not create or alter:
- schema_migrations;
- user_authorization_fences;
- any of the 23 commercial_storage tables;
- any existing payment, subscription or USER_DATA table;
- any roles, grants, schema or extension.

## 4. Proposed migration identity

Proposed identity, subject to owner approval and exact artifact creation:
- migration_key: g395_external_operation_schema;
- expected_predecessor_version: 1;
- resulting schema_version: 2.

The new manifest snapshot will retain the exact G376 ledger bootstrap and G374 migration entries, then append G395 with its SHA-256 over exact raw UTF-8 bytes after the SQL artifact is authored.

No checksum can be supplied before the exact file bytes exist. The manifest must not be marked execution-authorized. The existing G376 manifest remains unchanged.

## 5. Type and behavior constraints

The authoring must follow G392/G393:
- native UUID columns for operation_id, generation_id, workflow_id, lease_token, event_id and notification_id, with FK UUID types matching exactly;
- BIGINT user IDs, versions and counters;
- BOOLEAN delivery_unknown;
- TEXT hashes, status/domain values, timestamps and reference version strings;
- lowercase SHA-256 hex validation;
- exact domain/user/generation invariants;
- exact eight ExternalOperation statuses;
- lease-state and completed_at coupling constraints;
- immutable operation envelope semantics;
- no broad SECURITY DEFINER helper;
- audit events are immutable; operation rows remain mutable through purpose-bound CAS;
- all ten indexes are retained in the full generic schema, even though the current Payment UoW exposes only a narrow subset of operations.

The SQL artifact must not create broad application privileges. Grants are omitted.

## 6. Static test scope

The test file will statically inspect the SQL artifact and manifest and verify:
- exact four table names and absence of duplicate/unapproved tables;
- exact ordered columns and PostgreSQL type choices;
- exact named constraints and CHECK domains;
- exact FK target columns and RESTRICT actions;
- exact ten index names, key order and partial predicates;
- exact audit function name, language, security mode and fixed search_path;
- exact UPDATE/DELETE/TRUNCATE trigger inventory;
- absence of SECURITY DEFINER;
- absence of CREATE ROLE, GRANT, REVOKE, schema creation, extension creation, data INSERT/UPDATE/DELETE, backfill and seed statements;
- absence of recreation of schema_migrations or user_authorization_fences;
- manifest predecessor/version/key and immutable raw-byte checksum after authoring;
- G374/G376 existing file hashes remain unchanged.

Static tests will not connect to PostgreSQL, Neon or any database. They will not claim catalog or runtime correctness.

## 7. Explicitly excluded work

This approval request does NOT include:
- PostgreSQL migration runner or readiness collector implementation;
- G377 fingerprint v2 implementation or catalog golden capture;
- Neon/PostgreSQL connection or catalog inspection;
- selecting exact target database, schema, branch or roles;
- applying SQL, migration, ledger bootstrap or fence seed;
- PostgreSQL session/manager integration;
- USER_DATA, Payment, subscription, AI, reminder or operator adapters;
- runtime code changes;
- role creation, grants or ownership changes;
- tests execution (authoring only);
- GitHub Actions;
- PR, merge, production config, deployment or payment enablement.

Test authoring and test execution remain separate approvals. The GitHub Actions quota remains exhausted until 2027-01-01; no Actions will be run before reset without separate permission.

## 8. Acceptance criteria for the authoring slice

The slice is complete only when:
1. the SQL file contains exactly the four approved generic tables and approved supporting objects;
2. no G374/G376 artifact is edited;
3. the manifest snapshot contains exact immutable G374/G376 identities and the newly computed G395 checksum;
4. static tests cover the full object inventory and forbidden statements;
5. the implementation report records exact SHA-256 and file bytes/encoding/line-ending properties;
6. branch HEAD and all four created files are fetched back and verified;
7. no database, test runner, Neon, role or runtime action has been performed.

## 9. Why this approval is needed

G374/G376 approvals covered only the Authorization Fence table and migration ledger. G395 adds four new tables, ten indexes and PostgreSQL-specific immutable audit enforcement. The earlier Option A approval selected the architecture, but did not authorize this exact PostgreSQL DDL artifact.

A separate explicit approval is therefore required before creating these source files.

## 10. Owner decision

Requested decision: approve or decline the exact source-only authoring scope in sections 2–8.

A short approval such as “Разрешаю G395 в указанном объёме” will authorize only the four files and source-only work described here. It will not authorize execution, test runs, target inspection, adapter implementation, merge or deployment.
