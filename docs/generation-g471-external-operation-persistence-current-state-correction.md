# G471 — ExternalOperation persistence current-state correction

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: 08174d9bb1f00cd6dc9d4c7f80b9a84bbf84b9ba
Review type: read-only source/schema artifact audit and correction to G470.
Scope: inspect current source-controlled SQLite/PostgreSQL ExternalOperation artifacts, migration manifests, adapter/session composition and tests. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

G470 correctly identified two implementation gates:
1. no concrete runtime ExternalOperation database repository adapter was evidenced in the inspected source;
2. no reminder-specific fence-first transaction purpose/UoW exists.

However, G470 contains one factual statement that is corrected here: the current branch does contain a PostgreSQL 17 DDL artifact for all four generic ExternalOperation tables. The artifact and its static structural test are present in source control. Their existence does not establish that the migration was executed, that a live database has the schema, or that a runtime adapter exists.

Corrected distinction:
- SQLite: generic schema artifact + checksum sidecar + read-only readiness code; no source-evidenced migration runner/application receipt or concrete generic ExternalOperation repository adapter.
- PostgreSQL: generic schema DDL + versioned manifest + static structural tests; manifest explicitly remains design-only/not execution-authorized; no runner, live application evidence or concrete runtime repository adapter.
- Both backends: transaction session and purpose-bound capability framework exists, but no complete reminder-dispatch UoW or verified generic persistence adapter path.

## 2. Current branch and exact source evidence

The active branch was read at HEAD 08174d9bb1f00cd6dc9d4c7f80b9a84bbf84b9ba. Main was separately read at f0f0a7727d1aea4337c2dec10f80556da8eade09 and was not changed by this audit.

### 2.1 Domain and repository contracts

- external_operation.py — blob 2e05591f9de8f427cd227d22ace19d49e714d3a0; pure domain model and state machine. Domains are PRODUCT, PAYMENT and OPERATIONAL.
- external_operation_repository.py — blob 31341316a8b609f90304b8034ef9c4d74caeb3bd; Protocols for ExternalOperationUnitOfWork and ExternalOperationRepository, including a no-implicit-DDL contract. This is an interface, not a concrete database adapter.
- external_operation_contract_fakes.py — in-memory contract fake; useful for contract tests, not evidence of durable storage.
- external_operation_coordinator.py — blob 690b3d61d71437d3961c8566cfad4012cf360907; reusable coordinator and caller-owned *_in transitions exist. Its current domain scoping still does not provide the reminder-specific composition.

### 2.2 SQLite schema artifact

- Artifact: migrations/sqlite_external_operation_schema_v1.sql, blob 595e2cf9d5819cd241e8cb9de8fdf0a53b279624.
- Sidecar: migrations/sqlite_external_operation_schema_v1.sha256.md, blob 619d4999d51d1307ab65424175bf989a32daeaec.
- The artifact declares the migration key intentionally unassigned and says it does not implement a runner, transaction wrapper, backup, lock or recovery protocol.
- The sidecar digest is an artifact checksum, not an immutable application receipt and not proof of execution.
- G391 source audit records that startup does not apply this artifact. The readiness capability is read-only and does not apply DDL or insert a receipt.
- No live SQLite database was inspected; actual deployed schema state remains unknown.

### 2.3 PostgreSQL 17 schema artifact — correction to G470

The current branch contains:
- migrations/postgres_external_operation_schema_v2.sql, blob 099061ecb4b6d49be3546994035856cc689fad46;
- migrations/postgres_migration_manifest_v2.json, blob 933410ed50a97c9697295f809cf942bb045495f4;
- tests/test_postgres_external_operation_schema.py, blob 6d811909a3b57f53cd0e3d57b97a2c9fabee1955.

The DDL artifact declares:
- four generic tables: external_operations, external_operation_identity_aliases, external_operation_audit_events, external_operation_notifications;
- ten secondary indexes;
- PostgreSQL-native audit immutability function and triggers;
- no creation of schema_migrations or user_authorization_fences.

The manifest records:
- G374 predecessor chain: schema version 0 → 1;
- G395 ExternalOperation migration: schema version 1 → 2;
- exact migration key g395_external_operation_schema;
- exact artifact SHA-256 d907fe6047d8675c00432944f5f305278232a98c2b0ac1faf1d343b0b8145e3a;
- status APPROVED_DESIGN_ONLY_NOT_AUTHORIZED_FOR_EXECUTION;
- migration_execution_authorized, target_inspection_authorized, ledger_bootstrap_authorized, runner_implementation_authorized and production_use_authorized are all false.

The seven static structural tests inspect the SQL artifact and manifest. They do not connect to PostgreSQL and do not establish that PostgreSQL accepted or applied the DDL. Their authored status is not a test-pass claim; they have not been executed in this audit.

Correct finding: PostgreSQL DDL authoring exists and is owner-approved for source-control/design only; PostgreSQL migration execution and runtime adapter remain absent/unverified. G470's statement that the PostgreSQL migration set still lacks the generic ExternalOperation tables is superseded by G395 and is inaccurate for the current branch.

## 3. Transaction composition remains a real blocker

Current source files:
- transaction_uow.py, blob 3a3e417fcc79e1b6a903679839a2e17c51df3426;
- transaction_manager.py, blob ef934fd8fc6e466353b9788d2d3de1381ff8b031;
- sqlite_transaction_session.py, blob 769bae2b7c0806917f346b78f807817c8a8647fc;
- postgres_transaction_session.py, blob b1a713353d8bea847523b85c6d75e9037fa5b3a5.

Observed:
- TransactionPurpose has no REMINDER_DISPATCH.
- TransactionManager exposes USER_DATA, PAYMENT, PAYMENT_RECOVERY, REFUND, subscription and readiness compositions, but no reminder dispatch composition.
- SQLite and PostgreSQL session capability builders have no reminder-dispatch capability set.
- Existing user-scoped OPERATIONAL coordinator path is tied to product/UserData context and cannot be borrowed by fabricating a generation_id.
- The reminder repository Protocol still owns an independent ReminderLease and delivery-result state. G469's approved single-owner model requires that responsibility to move to ExternalOperation; only occurrence identity/schedule/source lifecycle remains with the reminder record.

This is independent of whether the DDL artifact exists. Schema presence alone cannot create a correct transaction composition.

## 4. Minimal next implementation dependency order

1. Generic adapter contract mapping: map every repository Protocol method to SQLite and PostgreSQL SQL operations, transaction requirements, CAS/fencing conditions and audit writes. Distinguish shared domain logic from backend-specific SQL.
2. SQLite adapter and readiness integration: only after exact source/test scope approval; preserve fail-closed behavior and do not run the migration or inspect a live DB.
3. PostgreSQL adapter contract mapping: use G395's already authored DDL/manifest; do not rewrite or duplicate the DDL. Adapter implementation remains a separate approval.
4. Reminder-specific UoW: add a narrow REMINDER_DISPATCH purpose/capability composition with Authorization Fence first, occurrence identity and the existing ExternalOperation state machine; no payment or broad product capabilities.
5. Reminder occurrence adapter and worker: only after the generic persistence and UoW prerequisites are implemented and tested. Telegram I/O remains outside the DB transaction and only after durable RUNNING.
6. Backend parity and operations: separate SQLite tests and PostgreSQL two-session integration tests; unknown outcomes never auto-resend.

Ponytail constraint: do not create another journal, another coordinator, or a generic all-purpose transaction framework. Reuse the canonical ExternalOperation model/coordinator and add only the narrow capabilities required by the approved reminder contract.

## 5. Permissions and non-actions

Already approved and present:
- G148 Option A: one generic ExternalOperation model/journal;
- G395 exact PostgreSQL 17 DDL artifact and static structural tests for source-control/design purposes;
- G469: reminder occurrence table owns schedule/event identity; ExternalOperation alone owns provider dispatch lease/state/result/recovery.

Not authorized by those decisions:
- migration runner implementation;
- SQLite/PostgreSQL migration execution or target inspection;
- database access or changes, including Neon;
- generic SQLite/PostgreSQL adapter implementation;
- reminder source/test changes;
- GitHub Actions/test execution;
- Telegram calls, worker activation, merge or deployment.

No database was opened, no SQL was executed, no tests/compile/lint/Actions were run, and no application source, test, SQL, schema or migration file was changed.

## 6. Final corrected status

| Area | Source-controlled artifact | Runtime proof |
|---|---|---|
| ExternalOperation domain/state machine | Present | Domain tests exist; execution status not checked here |
| Repository/UoW interface | Present | Concrete durable adapter not evidenced |
| SQLite generic schema | Present + checksum sidecar | Runner/application receipt/live schema unknown |
| PostgreSQL generic schema | Present + G395 manifest | Design-only; execution explicitly unauthorized |
| SQLite transaction session | Present | No reminder-dispatch composition |
| PostgreSQL transaction session | Present | No reminder-dispatch composition |
| Reminder occurrence contract | Present, currently includes duplicate delivery lifecycle | Must be narrowed to occurrence ownership under G469 |
| Reminder dispatch worker migration | Legacy worker remains | Not implemented |

Conclusion: G470's reminder architecture and UoW gap remain valid. Its PostgreSQL schema-absence statement is corrected: the G395 PostgreSQL DDL exists, but it is not applied and does not replace the missing runner, adapter or reminder-specific UoW. The next safe step is a precise adapter-to-capability mapping, not new schema authoring.
