# G470 — Reminder implementation readiness and dependency plan

Date: 2026-12-29
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: d0eadd79ffe341d115f883a0e209e711e8348679
Status: read-only implementation readiness and dependency plan; no implementation permission inferred.
Related: G248, G251, G252, G391, G394, G402-A, G468, G469.
Scope: map the approved G469 contract to the current source, test, transaction and schema surfaces. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

G469 resolves provider-effect ownership. The next implementation step is not to wire the current ReminderQueueRepository directly into the worker: that Protocol currently owns a separate ReminderLease and delivery result lifecycle, and the generic ExternalOperation persistence path is not yet a proven runtime adapter.

Two prerequisites must be treated as hard gates:

1. **ExternalOperation persistence foundation:** the repository contains pure ExternalOperation contracts and an SQLite schema artifact, but G391 found no concrete SQLite/PostgreSQL repository adapter and no source-evidenced SQLite migration runner/application receipt. The PostgreSQL migration set still lacks the generic ExternalOperation tables. A reminder worker cannot safely claim a durable ExternalOperation until the generic operation persistence path is actually available and verified.
2. **Reminder-specific fence-first transaction composition:** TransactionPurpose and TransactionManager have no REMINDER_DISPATCH purpose/UoW. The current generic coordinator's user-scoped OPERATIONAL path requires product-generation context; reminder dispatch must not invent a generation_id or acquire the fence after another lock.

The approved architecture remains valid. These are implementation readiness blockers, not reasons to create a second reminder journal or weaken G469.

## 2. Source snapshot

All references below were read from active branch HEAD `d0eadd79ffe341d115f883a0e209e711e8348679`.

| File | Blob SHA | Current role / required change |
|---|---|---|
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Pure Protocol/DTO; current independent ReminderLease/ReminderDeliveryState must be replaced with occurrence-only contract. |
| `external_operation.py` | `2e05591f9de8f427cd227d22ace19d49e714d3a0` | Pure generic operation model; supports PRODUCT/PAYMENT/OPERATIONAL and shared state machine. |
| `external_operation_coordinator.py` | `690b3d61d71437d3961c8566cfad4012cf360907` | Existing coordinator; caller-owned `*_in` methods available; scoped OPERATIONAL currently requires UserDataContext/product lock. |
| `external_operation_repository.py` | `31341316a8b609f90304b8034ef9c4d74caeb3bd` | Repository/UoW Protocol only; no concrete runtime adapter in the inspected tree. |
| `external_operation_contract_fakes.py` | `59573ab0b7a02e4c964ce5d82e9a629407867ff6` | In-memory contract fake, not persistence. |
| `transaction_uow.py` | `3a3e417fcc79e1b6a903679839a2e17c51df3426` | TransactionPurpose, composed UoWs and capability Protocols; no reminder dispatch purpose/UoW. |
| `transaction_manager.py` | `ef934fd8fc6e466353b9788d2d3de1381ff8b031` | Builds exact USER_DATA/payment/etc. compositions; no reminder-dispatch composition. |
| `sqlite_transaction_session.py` | `769bae2b7c0806917f346b78f807817c8a8647fc` | Purpose-bound SQLite session; capability builder union has no reminder set. |
| `postgres_transaction_session.py` | `b1a713353d8bea847523b85c6d75e9037fa5b3a5` | Purpose-bound PG session; capability builder has no reminder set. |
| `sqlite_transaction_lock_order.py` | `a03dcfb628a3487d8b17e9eb61e8289544e9fc5b` | Shared per-transaction lock-order state; must be extended only if the reminder capability adds a new resource order. |
| `sqlite_user_data_reminder_capability.py` | `1a446da07b03eb67ac287b5cc3ff5952cc251a90` | Existing fenced settings only; not a delivery queue/ExternalOperation adapter. |
| `commercial.py` | `378d4abce44ebacb934621e87eede11be000097a` | Active legacy read-check-send-advance worker; final migration target. |
| `commercial_storage.py` | `c54f0f7b7cc9a7c509678ff845f08cb102aa1abf` | Existing source schedule and legacy due/check/advance helpers. |
| `migrations/sqlite_external_operation_schema_v1.sql` | `595e2cf9d5819cd241e8cb9de8fdf0a53b279624` | SQLite schema artifact only; no source-evidenced runner/application receipt. |
| `tests/test_reminder_settings_uow.py` | `ae8c84759bf9c3a2808980e6509db2813ce39aa3` | Settings/fence tests only; no occurrence dispatch tests. |
| `tests/test_transaction_uow_contracts.py` | `9233f41103206fd33c70dcc479e21128c053be96` | Capability shape and purpose-bound transaction tests. |
| `tests/test_external_operation_coordinator.py` | `ccc15e37e76d33390b33fa3d21c212b92a245a34` | Generic coordinator state/lease/audit tests using in-memory repository. |
| `tests/test_external_operation_repository.py` | `961d4990d7632e77849297af411a93f36e423b11` | Generic repository contract tests; does not establish a concrete DB adapter. |
| `tests/test_sqlite_transaction_session.py` | `f27866f9a9fa3eb25f87e8c9d1fcfa4de20dd7ba` | Purpose-bound SQLite session tests; must cover reminder purpose if added. |
| `tests/test_postgres_transaction_session.py` | `eea1786791021597208ec20de3ce8aae7070c2d2` | Purpose-bound PG session tests; no PG reminder adapter exists. |

## 3. Current blockers and their consequences

### 3.1 ExternalOperation is not yet a proven runtime persistence service

G391 established:
- the SQLite SQL artifact contains the generic operation/fence objects, but its header does not implement a runner, transaction wrapper, backup, lock or recovery;
- the startup path does not apply the artifact;
- the readiness capability is read-only;
- no concrete SQLite ExternalOperation repository adapter was identified;
- PostgreSQL artifacts cover the authorization fence and schema ledger, not the four generic ExternalOperation tables, indexes and immutable audit enforcement;
- no live DB was inspected, so the actual deployed schema state is unknown.

Consequences:
- do not create a reminder-specific table that duplicates the generic operation model to work around the missing adapter;
- do not claim ExternalOperation is available in production merely because a SQL artifact and fake repository exist;
- SQLite schema/bootstrap and adapter readiness must be addressed under their own permissions;
- PostgreSQL reminder dispatch remains blocked until generic ExternalOperation PG schema and adapter parity are complete.

### 3.2 Transaction composition gap

Current TransactionPurpose values include USER_DATA and PAYMENT_RECOVERY but no REMINDER_DISPATCH. TransactionManager exposes USER_DATA, payment and several narrow payment/lifecycle UoWs, but no reminder UoW.

Current coordinator behavior:
- PRODUCT requires full generation-scoped operation UoW and immutable UserDataContext;
- PAYMENT requires caller-owned payment scope;
- user-scoped OPERATIONAL also requires full ExternalOperationUnitOfWork plus UserDataContext/product lock;
- no current branch safely composes reminder occurrence + Authorization Fence + ExternalOperation without inventing product context.

Consequences:
- do not call the coordinator's standalone `prepare/claim/mark_running/finish` wrappers from the worker;
- do not pass a fabricated generation_id or borrow another user's/product generation context;
- do not lock the reminder row first and then acquire Authorization Fence;
- create a narrowly scoped reminder dispatch UoW whose composition proves the first-lock rule and exposes only reminder occurrence + required ExternalOperation methods.

### 3.3 Reminder contract and tests are stale relative to G469

The current Protocol contains:
- ReminderLease with independent lease ID, owner, expiry and fence_version;
- ReminderDeliveryAuthorization bound to that separate lease;
- reminder-owned CLAIMED/DELIVERED/UNKNOWN/NEEDS_REVIEW states;
- mark_delivered/mark_unknown/release_confirmed_unsent methods.

G469 supersedes that ownership. Tests currently cover reminder preference settings, generic ExternalOperation state logic and generic transaction shapes; they do not prove the combined reminder occurrence + fence + ExternalOperation flow.

## 4. Recommended minimal capability shape

Do not create a general-purpose operational framework. Add one narrow reminder-dispatch composition, aligned with the existing purpose-bound UoW pattern.

Candidate shape (names illustrative until source implementation approval):

- `TransactionPurpose.REMINDER_DISPATCH`;
- `ReminderDispatchComposedUnitOfWork`:
  - `authorization_fence`;
  - occurrence capability (materialize/lock/revision-check/link operation/cancel-or-supersede);
  - reminder-scoped ExternalOperation capability;
- `TransactionManager.reminder_dispatch_unit_of_work()`;
- backend session method to build exactly that capability set for the new purpose.

The operation capability must expose only the required generic ExternalOperation operations; it must not expose product-generation locks, payment mutations, broad queue scans or DDL/readiness methods.

Two valid interface implementation strategies require a source-level comparison before coding:
1. Extract the common operation-state methods into one small shared Protocol, then let product and reminder UoWs add their own distinct lock authorities.
2. Add a narrow ReminderExternalOperationCapability with only the required operation methods, avoiding a broad protocol refactor if that is fewer changed files.

Choose the smaller safe diff after tracing the current repository and backend capability builders. Do not duplicate the ExternalOperation state machine or implement a second coordinator.

### Lock-order invariant

The composed transaction must enforce:
`AuthorizationFence → ReminderOccurrence → ExternalOperation → source schedule/task rows → audit/finalization`.

The exact position of source schedule/task locks must be checked against G215/G242's complete writer matrix. The transaction implementation must reject a second-order lock acquisition rather than relying on callsite discipline.

The operation coordinator's `*_in` methods must run inside this caller-owned transaction. Telegram I/O must happen after commit.

## 5. Incremental implementation sequence

| Order | Slice | Files likely touched | Acceptance |
|---|---|---|---|
| 0 | Generic ExternalOperation SQLite persistence prerequisite | operation repository adapter, capability builder, migration runner/schema receipt, adapter tests | Schema readiness and concrete adapter proven; no reliance on in-memory fake. Separate schema/adapter permission. |
| 1 | Reminder occurrence DTO/Protocol | reminder_repository.py, focused new/updated tests | No reminder-owned provider lease/status/retry methods; immutable occurrence revision and operation link are typed. |
| 2 | Purpose-bound reminder UoW | transaction_uow.py, transaction_manager.py, sqlite_transaction_session.py, capability builder; tests for all purpose boundaries | Exact capabilities only; fence-first lock ordering; no product/payment capability leakage. |
| 3 | Coordinator reminder-scope integration | external_operation_coordinator.py, external_operation_repository.py, focused coordinator tests | Existing generic state machine is reused; no fabricated generation context; exact operation user scope matches the fence. |
| 4 | SQLite occurrence adapter/schema | migration artifact + SQLite occurrence capability + structural and integration tests | Unique delivery_key; atomic occurrence link; no provider lease/result columns; no operation duplicate state. Separate DDL approval. |
| 5 | User reminder worker | commercial.py and narrowly required adapter/composition; handler/worker tests | Existing schedule, timezone, interval and Russian copy preserved; no send before RUNNING. |
| 6 | Task reminder worker | commercial.py, source task/schedule capability; task worker tests | Ownership/open-state/task_revision/last_sent_at preserved; stale task occurrence cannot send. |
| 7 | Recovery and operations | read-only operation-backed queue/status, exact reconciliation; tests | CLAIMED requires not-started proof; RUNNING expiry becomes UNKNOWN; no automatic UNKNOWN resend. |
| 8 | PostgreSQL 17 parity | PG DDL, capability builder, adapter, independent-session tests | Full generic ExternalOperation schema and reminder adapter proven with two independent sessions. Separate PG schema/DB permission. |
| 9 | Controlled rollout | worker configuration and operations | One-worker rollout, metrics, rollback and explicit production permission. |

Do not start Slice 1–3 source/test changes until the owner separately approves the exact source/test scope. Do not author/apply DDL or inspect/change a database without its separate permission.

## 6. TDD test-first plan

### Contract and capability tests
- reminder occurrence has no lease_token, lease_owner, lease_expiry, attempt counter or provider result field;
- occurrence has immutable external_operation_id once linked;
- no reminder API can transition an ExternalOperation or mark Telegram success independently;
- REMINDER_DISPATCH rejects read-only requests and all other UoWs reject reminder capabilities;
- reminder UoW exposes no payment, broad product generation or raw connection capability;
- wrong user ID, wrong purpose, missing fence and blocked fence fail closed.

### Coordinator composition tests
- user-scoped reminder operation can be prepared/claimed only inside the reminder UoW;
- current product-scoped OPERATIONAL path remains unchanged;
- no generation_id is synthesized;
- operation user_id must equal the already locked Authorization Fence user;
- the coordinator cannot acquire a later fence after occurrence/operation locks;
- exactly one ExternalOperation identity resolves for a delivery_key.

### SQLite integration tests
- two concurrent materializers create one occurrence;
- two workers cannot create or claim two operations for one occurrence;
- schedule revision change supersedes old occurrence;
- task revision change supersedes old task occurrence;
- fence blocked before RUNNING prevents provider call;
- RUNNING committed before revoke preserves in-flight evidence;
- Telegram call occurs only after transaction commit;
- timeout/crash after RUNNING becomes UNKNOWN and is not resent;
- confirmed success and exact schedule advancement are atomic;
- stale worker cannot finalize a newer schedule revision;
- DB finalization uncertainty does not cause a second send.

### Product regression tests
- user reminders preserve timezone, daily time and interval semantics;
- task reminders preserve task ownership, open state, enabled flags, interval and last_sent_at;
- current Russian copy and commands remain unchanged;
- preference opt-out remains available under the already-approved consent/lifecycle rules.

### PostgreSQL parity tests
- two independent sessions race to materialize/claim/start one occurrence;
- fence lock is first and prevents revoke/dispatch race;
- operation transition CAS/fencing rejects stale worker;
- transaction rollback and commit-unknown behavior are handled without resend;
- SQLite and PostgreSQL have equivalent observable state transitions.

No tests were authored or run by this readiness plan.

## 7. Permissions and execution controls

Already approved:
- G402 S2 + A architecture direction;
- G248 O246-01..05 architecture;
- G469 single-owner mapping of reminder occurrence table and ExternalOperation provider lifecycle.

Not approved by this confirmation:
- source/test changes for reminder dispatch;
- SQLite or PostgreSQL DDL, schema or migration artifacts;
- migration runner implementation/execution;
- live SQLite/PostgreSQL/Neon inspection or modification;
- Telegram calls or worker activation;
- GitHub Actions execution, merge, PR workflow or deployment.

The current Actions quota was previously exhausted through the expected 2027-01-01 reset window. Re-check actual quota after that date before running tests; do not assume the quota has reset.

## 8. Non-actions

This document is read-only planning. No application source, tests, SQL, schema or migrations changed. No tests, compile, lint or Actions were run. No SQLite/PostgreSQL/Neon database was opened. No Telegram/provider call was made. No production, service, PR, merge or deployment action was performed.

**Conclusion:** G469 freezes the approved single-owner model. Implementation must first establish the generic ExternalOperation persistence and a reminder-specific fence-first UoW; only then should the occurrence adapter and the two reminder workers be migrated in small, testable slices. The missing generic operation adapter/schema readiness is a real prerequisite and must not be hidden by an in-memory fake or a duplicate reminder journal.
