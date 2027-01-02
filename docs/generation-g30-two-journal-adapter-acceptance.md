# G30 — separate adapter acceptance matrix for the two journals

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: implementation acceptance design only; no adapter/DDL/database operation.

## 1. Canonical boundaries

| Area | Generation lifecycle journal | External side-effect journal |
|---|---|---|
| Purpose | open/close/revoke/delete saga and recovery | Telegram/AI/provider side-effect lifecycle |
| Repository contract | GenerationRepository / GenerationUnitOfWork | ExternalOperationRepository / ExternalOperationUnitOfWork |
| Canonical tables | user_data_generations, generation_operations, generation_operation_steps, generation_operation_audit, generation_notification_outbox | external_operations, external_operation_audit, external_operation_notifications |
| Scope | always exact user + generation | PRODUCT: user+generation; PAYMENT: user, no generation; OPERATIONAL: global or explicit paired scope |
| Lock order | lifecycle mutex → generation → lifecycle operation → product rows | PRODUCT lifecycle mutex → generation → external operation; PAYMENT payment mutex → exact payment/chain → external operation |
| Network | never inside UoW | never inside UoW |
| Source of truth excluded | payment bounded context and external deletion ledger | payment source tables, AI usage reservation ledger, lifecycle close saga |

The G2 table name generation_operation_intents is superseded by generation_operations. Do not create both.

## 2. Current contract/model blockers before adapter coding

1. GenerationOperationRecord in generation_repository.py is smaller than the G5 operation row (procedure version, current step, retry/checkpoint fields, safe error/result codes, actor review metadata).
2. G5 step/audit/outbox schema has not been fully converted into typed repository protocols.
3. G16 ExternalOperationRecord is in-memory domain only; physical column/check/index contract is not yet a complete DDL spec.
4. G16 PRODUCT/PAYMENT/OPERATIONAL domain checks and nullable generation_id constraints need exact SQLite DDL and PostgreSQL parity.
5. The provisional G25 ownership manifest is not owner-approved and contains no physical PK/FK/retention proof.
6. D-02/D-03/D-04/D-05/D-07/D-08/D-09 remain relevant gates.

Therefore G30 does not authorize or start a database adapter implementation.

## 3. SQLite lifecycle adapter acceptance

- explicit injected no-create connection factory; no environment/default DB path;
- schema_ready reads sqlite_master/PRAGMA only and never repairs schema;
- write UoW issues BEGIN IMMEDIATE before lifecycle state reads;
- one connection per UoW; no nested UoW or hidden commits;
- exact user_id + generation_id reads and composite FK;
- unique (user_id,generation_no), one unresolved generation per user;
- generation/operation insert atomic;
- transition matrix checked in Python and exact CAS rowcount=1;
- operation intent ID must resolve to exact user/generation and allowed status;
- unresolved scans limit 1..500 and deterministic ordering;
- any audit/step/outbox failure rolls back the full transaction;
- missing/partial schema fails closed.

## 4. SQLite external-operation adapter acceptance

- explicit injected no-create connection factory; no environment/default DB path;
- one write UoW with BEGIN IMMEDIATE before scope lock/state read;
- PRODUCT validates exact UserDataContext and generation ACTIVE; CLOSING only with explicit close-saga authorization;
- PAYMENT requires user_id, rejects generation_id, and uses only payment lock;
- OPERATIONAL scope is explicit; global operations carry no user/generation pair;
- operation insert/claim/CAS/lease expiry/reconciliation and matching audit are atomic;
- fencing_version strictly increases; stale lease cannot transition;
- expired CLAIMED/RUNNING external operation becomes UNKNOWN, never auto-retryable;
- UNKNOWN/NEEDS_REVIEW excluded from due queue;
- notification unique key (operation_id, notification_kind);
- no prompt, financial answers, charge ID, invoice payload, tokens or secrets in generic journal;
- no HTTP/Telegram/provider call inside UoW.

## 5. Disposable SQLite test suite

Only after the runtime test permission gate:
1. create a temporary DB path inside test fixture and apply test-only DDL explicitly;
2. assert repository constructor/schema_ready does not create missing file;
3. verify schema_ready false for missing/partial schema and true only for complete schema;
4. run all UoW rollback/commit and rowcount tests;
5. use two independent connections to prove BEGIN IMMEDIATE writer serialization;
6. inject failure after operation insert but before audit/step/outbox insert; verify full rollback;
7. test foreign-key enforcement and cross-user generation mismatch;
8. test unique unresolved generation conflict and operation idempotency mismatch;
9. test lease expiry, UNKNOWN, reconciliation and stale fencing;
10. verify no test uses production env, production file, Neon or Infrlo.

A fake/in-memory repository is not a substitute for these DB tests.

## 6. PostgreSQL parity after SQLite

- injected psycopg 3 connection factory and explicit test branch DSN supplied only after D-08;
- READ COMMITTED, persistent mutex row and documented row-lock order;
- independent-connection claim/CAS races;
- SQLSTATE mapping and exact rowcount parity;
- foreign-key/index/partial-unique semantics proven on PostgreSQL 18 test branch;
- rollback/crash injection parity with SQLite.

## 7. Go/No-Go

No adapter is ready merely because the source file exists. Each journal needs schema, model, contract, SQLite proof, PostgreSQL proof, crash/recovery proof and owner decisions. No real DB, DDL, migration, test execution or production activation was performed for G30.


## 8. G31-G34 acceptance updates (supersede earlier draft details)

G31-G34 refine the contract after this original G30 draft. Before implementation, the adapter acceptance suite must additionally prove:

### Lifecycle journal
- exact parent ownership: UNIQUE(user_id,generation_id,generation_no) and operation FK on all three columns;
- audit step ownership: optional composite FK (operation_id,step_id), not step_id-only;
- canonical aggregate states and transitions from G34; failed retry is step-level retryable_failure + retry_after, not a duplicated aggregate phase;
- versioned privacy_revoke.v1/account_delete.v1 graphs, required dependencies and explicit persisted skip reasons;
- lifecycle outbox lease_owner/token/until, fencing_version and row_version CAS;
- expired SENDING notification becomes DELIVERY_UNKNOWN; never automatically reruns cleanup/ledger/payment cancellation;
- append-only audit writes and outbox insert atomic with corresponding lifecycle state transition.

### External side-effect journal
- external audit composite ownership (operation_id,domain);
- external_operation_notifications is only an intent ledger under current DTO/UoW, not a delivery worker/outbox;
- exact CAS and lease-expiry/reconciliation semantics must match G33 source-to-schema blockers B5-B8;
- lease owner persistence must be decided consistently between ExternalOperationLease, ExternalOperationRecord and physical schema.

### Current blocking documents
- G31 lifecycle typed record/UoW target;
- G32 two-journal physical schema target;
- G33 source-to-schema gap register B1-B11;
- G34 aggregate state machine and versioned procedure registry.

G30's original statement that the operation/step/audit/outbox protocols are simply "not fully converted" is now refined: G31/G32 specify the target shape, but current Python lifecycle DTOs/UoW still do not implement it. G33 records the exact source gaps. G34 is a proposal awaiting owner review. Therefore no executable adapter/DDL work is authorized by this acceptance document yet.


## 9. G35 external lease fencing acceptance updates

Before either external-operation adapter is accepted, it must additionally prove:

- CLAIMED/RUNNING rows persist lease_owner (opaque worker reference, max 128 chars) together with lease_token and lease_expires_at; all three are cleared atomically when the operation leaves an in-flight state.
- Claim returns a lease whose owner/token/fencing version/expiry exactly match the persisted operation row.
- Lease expiry requires exact operation_id + expected status + expected lease_token + expected fencing_version; stale expiry is a conflict and cannot append an audit event.
- UNKNOWN/NEEDS_REVIEW reconciliation requires exact operation_id + expected status + expected_fencing_version plus verified evidence; stale reconciliation is rejected.
- Every mutation locks the exact external_operations row or performs one atomic UPDATE CAS with every expected predicate and rowcount=1; failed CAS aborts the UoW and rolls back its audit append.
- SQLite and PostgreSQL independent-connection tests prove expiry/reconciliation races, stale worker rejection and atomic audit rollback.
- G35 pure-model and fake-repository regressions are authored but not executed; they do not count as isolated DB evidence.

G35 closes the source-contract decisions B5-B8. It does not create an adapter, authorize DDL, or satisfy database-level acceptance evidence.


## 10. G36 retention/access and ownership gate

G36 `docs/generation-g36-retention-access-and-ownership-decision-register.md` decomposes G33 B10-B11 into least-privilege roles, per-class retention decisions, audit/deletion/backup boundaries and explicit review/blocked/new table dispositions. It does not choose TTLs or approve legal basis/owner classifications. Before adapter acceptance:

- obtain owner/legal approval of per-class retention and lawful exceptions; do not infer a blanket indefinite audit retention;
- approve service/operator roles and break-glass access; prove negative permissions;
- resolve key custody and subject-reference strategy (D-02), consent evidence (D-03), payment retention (D-04), AI accounting split (D-05), deletion/backup replay (D-01/D-09), and legal operator review (D-10);
- replace provisional G25 with an owner-approved versioned table manifest; explicitly dispose of the three REVIEW rows and three BLOCKED AI rows; approve or reject all eleven NEW rows;
- retain quarantine as a deliberate, time-bounded decision; do not silently backfill mixed rows.

G36 is design evidence only. B10-B11 remain release blockers until owner/legal approval and required verification evidence exist.
