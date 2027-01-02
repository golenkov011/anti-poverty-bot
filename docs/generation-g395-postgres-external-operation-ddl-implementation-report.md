# G395 — PostgreSQL ExternalOperation DDL implementation report

Дата: 2026-12-28  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Исходный HEAD перед работой: d7f91c582056e4a193cb4f83202ee3bceba5611c  
Последний проверенный HEAD до отчёта: e023b1f18e9c187cdd5c856c7a770c90cc81ca78  
Основание: owner approval «Разрешаю» в объёме G395 approval packet.  
Тип работы: source-only immutable DDL, manifest snapshot, static tests and report.

## 1. Итог

G395 выполнен в утверждённом объёме:
- создан PostgreSQL 17 DDL для четырёх generic ExternalOperation таблиц;
- сохранены все десять индексов исходного SQLite schema artifact;
- созданы три FK с ON DELETE RESTRICT / ON UPDATE RESTRICT;
- добавлены ограничения доменов, статусов, HMAC-хешей, lease-state и completed_at;
- добавлена PostgreSQL trigger function с SECURITY INVOKER и фиксированным search_path;
- добавлены BEFORE UPDATE OR DELETE row trigger и BEFORE TRUNCATE statement trigger для неизменяемого аудита;
- создан manifest v2 с цепочкой schema version 0 → 1 → 2;
- созданы семь статических structural tests;
- G374/G376 артефакты и G376 manifest v1 не изменялись.

## 2. Созданные файлы

### 2.1 PostgreSQL DDL

Path: `migrations/postgres_external_operation_schema_v2.sql`

- SHA-256 exact raw bytes: `d907fe6047d8675c00432944f5f305278232a98c2b0ac1faf1d343b0b8145e3a`
- Size: 13,124 bytes
- UTF-8 without BOM
- LF line endings
- final LF present
- Git blob: `099061ecb4b6d49be3546994035856cc689fad46`

Objects:
- 4 tables: `external_operations`, `external_operation_identity_aliases`, `external_operation_audit_events`, `external_operation_notifications`;
- 10 secondary indexes with source key order and partial predicates;
- 3 RESTRICT foreign keys;
- 1 trigger function;
- 2 audit immutability triggers.

Native PostgreSQL UUID is used for operation, generation, workflow, lease, audit-event and notification IDs. BIGINT is used for user IDs, versions and counters. `delivery_unknown` uses BOOLEAN. Existing TEXT timestamp representation is preserved.

### 2.2 Manifest snapshot

Path: `migrations/postgres_migration_manifest_v2.json`

- SHA-256 exact raw bytes: `c9ac79cf340de4443742f8e9b1c41d73f9fa9aa063bd24463a8646a970be5509`
- Size: 2,873 bytes
- UTF-8 without BOM, LF, final LF
- Git blob: `933410ed50a97c9697295f809cf942bb045495f4`

Migration chain:
- G374 `g374_user_authorization_fence`: predecessor 0, resulting version 1; exact original checksum retained.
- G395 `g395_external_operation_schema`: predecessor 1, resulting version 2; exact SQL checksum recorded.

Manifest status remains `APPROVED_DESIGN_ONLY_NOT_AUTHORIZED_FOR_EXECUTION`. Execution, target inspection, bootstrap and production-use flags remain false.

### 2.3 Static structural tests

Path: `tests/test_postgres_external_operation_schema.py`

- 7 test functions authored.
- Size: 11,398 bytes.
- Git blob: `6d811909a3b57f53cd0e3d57b97a2c9fabee1955`.

Coverage:
1. exact four-table inventory and no recreation of G374/G376 tables;
2. exact ordered columns and PostgreSQL types;
3. exact named constraints, domains, lease/completion rules and three RESTRICT FKs;
4. exact ten index names/order and two partial-index predicates;
5. audit function and UPDATE/DELETE/TRUNCATE immutability triggers;
6. absence of target, role, grant, schema, extension and data-mutation statements;
7. manifest predecessor/version/hash/encoding checks and exact unchanged G374/G376 hashes.

The tests are authored but intentionally NOT EXECUTED. No pytest command, Python test runner, GitHub Actions or live PostgreSQL test was run.

## 3. Source review performed

Fetched the created SQL, manifest and test file back from the active GitHub branch.

Static cross-checks confirmed:
- exactly four CREATE TABLE statements;
- exactly ten CREATE INDEX statements;
- exactly 44 named constraints, matching the test inventory;
- exact index list and order match the G392/G393/G394 contract;
- table column declarations and order match the G392 type mapping;
- exactly three ON DELETE RESTRICT and three ON UPDATE RESTRICT clauses;
- no forbidden DDL/DML statement pattern in the SQL artifact;
- manifest JSON parses and records the exact G395 checksum;
- G395 checksum recalculated over exact fetched ASCII/UTF-8 content matches the manifest;
- SQL file is 13,124 bytes, has no BOM/CRLF and ends with LF.

The SHA-256 calculation routine was cross-checked against the already approved G374 exact checksum and G376 ledger exact checksum before using it for G395.

## 4. Immutable prior artifacts verified unchanged

Fetched current branch copies and compared Git blob IDs to the pre-G395 source:
- G374 SQL: `e5e2a9e2bfc1f501ade0569f55c422ffcb3dc1f1`;
- G376 ledger SQL: `fa79e6c414ae25c596e4be6dfa57aacda66139e2`;
- G376 manifest v1: `ec5a3d1eb682254c4ca21509c60c29e84d67dee9`.

Their exact SHA-256 values remain the G376-approved values:
- G374: `e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f`;
- G376 ledger: `ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57`.

The old manifest v1 remains unchanged. G377-R2 two-table fingerprint v1 remains unchanged.

## 5. Commit sequence

- DDL: `a286fd0c70d97f71eeb0037681093054ed6207a7`
- manifest v2: `7726a5bb2eda1b8ff0737dfe86512a8fb856db65`
- static tests: `e023b1f18e9c187cdd5c856c7a770c90cc81ca78`

The active branch HEAD was fetched after these commits and matched the test commit before this report was created.

## 6. Explicit non-actions and remaining gates

Not performed:
- no tests executed;
- no GitHub Actions;
- no Neon or PostgreSQL connection/catalog inspection;
- no target database, schema or role selected;
- no DDL execution, ledger bootstrap or fence seed;
- no migration runner or readiness collector;
- no PostgreSQL adapter or runtime changes;
- no role creation, grants or ownership changes;
- no merge, PR, production configuration or deployment;
- no payment enablement.

Still separately gated:
1. G377 fingerprint v2 exact catalog contract and golden inventory;
2. G381 role/ownership/effective-privilege readiness;
3. exact isolated PostgreSQL 17 target, database/schema/roles and backup/recovery plan;
4. migration runner and read-only readiness implementation;
5. actual PostgreSQL 17 integration tests on a separately approved disposable target;
6. PostgreSQL ExternalOperation and USER_DATA/payment adapters;
7. runtime privilege and production readiness review.

## 7. Verdict

The approved G395 source-only slice is complete and committed. The four-table generic schema and ten-index inventory are preserved without widening the Payment UoW or modifying G374/G376 artifacts.

This is **not** evidence that the DDL has been accepted by a live PostgreSQL 17 server, that migrations can safely execute, or that the bot is ready for production payments. Those remain explicit later gates.
