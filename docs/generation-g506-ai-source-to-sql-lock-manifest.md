# G506 — source-to-SQL lock manifest for the current AI lifecycle

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Source HEAD audited: `3a0f4435101071c25963080e561f490fe8cb6d81` (G505)
- Scope: source-backed inventory of current AI request, dispatch, settlement, delivery, admin reconciliation, privacy revoke and account-close paths.
- Change class: documentation only. No source, schema, tests, database, provider, Telegram, Actions, merge or deployment changes.
- This document is an inventory, not approval of a new lock order and not an implementation specification.

## 1. Executive result

The current live `/ask` route is a SQLite-only, multi-transaction flow. It does not use an AI `ExternalOperation`, does not persist a provider-invocation marker, and does not settle usage inside the same purpose-bound UoW that reserves the request. The provider call occurs between committed database transactions.

The live transaction factory in `commercial_storage._user_data_transaction_manager()` explicitly raises `StorageError` for every backend other than SQLite. Therefore PostgreSQL AI SQL found in legacy direct-storage helpers is not proof of a functioning PostgreSQL `/ask` path.

For SQLite write UoWs, `SQLiteTransactionSession.begin(read_only=False)` executes `BEGIN IMMEDIATE` before capability construction and before any Fence query. This is the first physical writer-serialization point. The later `SELECT` of `user_authorization_fences` by primary key is a logical authorization-fence check, not a separately acquired row lock. SQLite does not provide the PostgreSQL-style row-lock sequence sometimes implied by the logical names in earlier design notes.

No final cross-backend physical lock order can be certified from the current source. The present code supports a precise SQLite transaction/statement sequence; it does not implement the approved future AI capability architecture.

## 2. Transaction/session ownership

### 2.1 Current live USER_DATA factory

Source:
- `commercial_storage.py:42-57` — `_user_data_transaction_manager()`
- `sqlite_payment_capabilities.py:3529-3544` — `create_sqlite_transaction_manager()` (factory composition)
- `transaction_manager.py:174-215, 222-258` — transaction lifecycle and USER_DATA UoW composition
- `sqlite_transaction_session.py:91-132` — SQLite begin and USER_DATA capability construction

Observed sequence for a write UoW:

1. The application creates the SQLite transaction manager with a connection factory.
2. The manager opens a session and calls `begin(read_only=False)`.
3. SQLite enables/verifies foreign keys and executes `BEGIN IMMEDIATE`.
4. The session builds the SQLite USER_DATA capability set.
5. The caller invokes capabilities and SQL statements.
6. On normal exit, the manager commits once; on failure it attempts one rollback; then closes the session.

Physical resource:
- SQLite database-wide write reservation acquired by `BEGIN IMMEDIATE` before the caller's first Fence/AI SQL statement.
- The source does not acquire a distinct row lock for the Fence.
- SQLite's write serialization is broader than a per-user or per-period lock: concurrent write transactions against the same database serialize.

Backend boundary:
- `commercial_storage.py:42-57` rejects `_backend() != "sqlite"` with `PostgreSQL user-data lifecycle adapter is not implemented; operation refused`.
- `postgres_transaction_session.py` is a generic injected session shell. It does not itself implement the AI capability set. No concrete PostgreSQL AI USER_DATA adapter is wired into the live factory.

### 2.2 Fence lookup and transition

Source:
- `sqlite_payment_capabilities.py:257-321` — `SQLiteAuthorizationFenceCapability`
- `migrations/sqlite_external_operation_schema_v1.sql` — Fence table schema
- `migrations/postgres_user_authorization_fence_v1.sql` — PostgreSQL Fence table schema artifact

Physical/logical distinction:
- SQLite Fence lookup is `SELECT ... FROM user_authorization_fences WHERE user_id=?`; the primary key is `user_id`.
- `lock_authorization_fence()` validates and records the user in the in-memory lock-order tracker after reading the row. It does not issue `SELECT FOR UPDATE`.
- Fence transition is a compare-and-swap `UPDATE ... WHERE user_id=? AND authorization_version=?`. In SQLite this executes under the already-held database writer reservation.
- PostgreSQL schema artifact defines a primary key on `user_id`, but the live AI USER_DATA factory currently refuses PostgreSQL before this adapter could be used.

## 3. Current live /ask path: exact transaction and SQL map

Primary caller: `commercial.py:4067-4275`.

### A0 — load context and eligibility

Caller opens one USER_DATA UoW and, in order:
1. `uow.authorization_fence.lock_authorization_fence(user_id)`.
2. `uow.privacy_consent.authorize_sensitive_data_delivery(...)`.
3. `uow.ai_consent.has_ai_consent(...)`.
4. If both consents are valid, reads paid-follow-up progress snapshot and completed diagnostic profile.

Relevant SQL evidence:
- Fence: `user_authorization_fences WHERE user_id=?`.
- Privacy acceptance: `privacy_acceptances WHERE user_id=? AND version=?`.
- AI consent: `ai_consents WHERE user_id=?`.
- Paid entitlement: subscription/user paid-follow-up reads in the corresponding USER_DATA capability.
- Diagnostic profile: user diagnostic progress reads in the corresponding USER_DATA capability.

Physical lock: SQLite `BEGIN IMMEDIATE` already acquired before these reads. The reads do not independently acquire row locks.

Commit boundary: the context UoW commits before quota reservation begins. The eligibility/profile snapshot is therefore not held under one transaction through provider dispatch.

### A1 — reserve quota and request

Caller: `commercial.py:4183-4200`.

Within a second USER_DATA UoW:
1. Fence lookup.
2. AI capability rechecks current privacy and AI consent.
3. Reads active subscription expiry.
4. Reads period aggregate from `ai_usage`: `SUM(request_count), SUM(cost_kopecks) WHERE period=?`.
5. Reads per-user usage: `ai_usage WHERE user_id=? AND period=?`.
6. Upserts `ai_usage(user_id,period,request_count,cost_kopecks)`.
7. Inserts `ai_requests(request_id,user_id,period,reserve_kopecks,status,created_at)` with status `reserved`.

Exact implementation:
- `sqlite_user_data_capabilities.py:321-382`.

Physical resources:
- SQLite database writer reservation from `BEGIN IMMEDIATE`.
- `ai_usage` primary key: `(user_id, period)`; its UPSERT touches the matching aggregate row.
- `ai_requests` primary key: `request_id`; INSERT creates the request row.

Important gap:
- The global period check is an aggregate over user-scoped `ai_usage` rows, not a dedicated project-owned global budget row or append-only accounting bucket.
- The current live UoW has no explicit per-period advisory lock. SQLite's global writer reservation serializes the write transaction as a whole.
- No AI ExternalOperation is created, and no durable invocation marker is written before provider I/O.

### A2 — dispatch authorization handoff

Caller: `commercial.py:4205-4228`.

Within a third USER_DATA UoW:
1. Fence lookup.
2. Rechecks privacy acceptance and AI consent.
3. Rechecks active subscription expiry.
4. Checks that the exact `ai_requests` row exists for this user with status `reserved`.
5. Commits the UoW.
6. Only after commit, invokes `answer_financial_question(...)`, which makes the external provider request.

Exact implementation:
- `sqlite_user_data_capabilities.py:384-412`.
- `commercial.py:4205-4228`.
- Provider adapter: `ai_assistant.py:1-90`.

Critical handoff:
- Authorization and the external call are separated by a commit boundary.
- The authorization transaction does not persist a dispatch claim, invocation-started marker, AI ExternalOperation, or equivalent durable state.
- A revoke/close transaction can therefore run after the authorization UoW commits and before the provider call starts. The code has no durable marker that lets lifecycle logic distinguish “authorized but not invoked” from “provider invocation may have started”.
- Provider I/O is outside the database transaction, as it must be; the missing piece is durable state around the boundary, not a recommendation to hold DB locks over network I/O.

### A3 — provider outcome and settlement

Caller: `commercial.py:4237-4243` after the provider returns.

The live route calls `settle_ai_request_by_id()`, which delegates to `_finish_ai_request()` in `commercial_storage.py:2837-2901`; wrappers are at `2902-2916`.

SQLite branch:
1. Opens a separate storage connection.
2. Executes `BEGIN IMMEDIATE`.
3. Reads the request row by `request_id`.
4. Updates `ai_usage` by `(user_id, period)`, replacing reserve with actual locally calculated cost and adding token counts.
5. Updates `ai_requests` by `request_id` from `reserved` to terminal status.
6. Commits.

PostgreSQL legacy branch:
1. `SELECT ... FROM ai_requests WHERE request_id=? FOR UPDATE`.
2. Updates `ai_usage` by `(user_id, period)`.
3. Updates `ai_requests` by `request_id`.
4. Commits.

The live route's preceding USER_DATA transactions fail closed on PostgreSQL, so this PostgreSQL branch is not a working end-to-end /ask path.

Critical ownership gap:
- Settlement does not acquire the Authorization Fence.
- Settlement uses a separate legacy connection/transaction, not the same USER_DATA UoW.
- It writes user-scoped `ai_usage` and `ai_requests` only. It does not write an append-only project accounting event or verified provider billing evidence.
- The adapter's returned cost may be a local tariff calculation or a fallback to the reserve if usage is absent; it is not independently verified provider billing evidence. See G500/G501.

### A4 — answer delivery authorization and Telegram send

Caller: `commercial.py:4250-4275`.

Within a fourth USER_DATA UoW:
1. Fence lookup.
2. Rechecks privacy and AI consent.
3. Checks that the request row exists with status `settled`.
4. Commits.
5. Sends the in-memory answer to Telegram after commit.

Exact implementation:
- `sqlite_user_data_capabilities.py:414-429`.
- `commercial.py:4250-4275`.

The answer text is not persisted by this path. Delivery authorization is a separate transaction from settlement and Telegram send. The same authorization-to-side-effect handoff exists here: consent is checked and committed, then Telegram send occurs outside the transaction. No durable delivery claim or protected answer payload is recorded.

## 4. Admin reconciliation paths

Caller surfaces:
- `commercial.py:1914-1955` — `/ai_requests_pending` read-only queue.
- `commercial.py:1958-2008` — `/ai_request_review` preparation.
- `commercial.py:2010-2055` — `/confirm_ai_request` claim and reconcile.
- `commercial_storage.py:2971-3157` — storage functions; exact ranges are listed below.

### R0 — read-only pending queue

SQL:
`SELECT request_id,user_id,period,reserve_kopecks,created_at FROM ai_requests WHERE status='reserved' ORDER BY created_at LIMIT ?`.

No explicit write transaction and no row lock. The route is admin-gated and bounded. This is a read projection, not a claim.

### R1 — prepare reconciliation

Storage helper: `commercial_storage.py:2984-3036`.

SQLite branch:
1. `BEGIN IMMEDIATE`.
2. Reads `ai_requests` by primary key.
3. Reads `ai_request_reconciliation_confirmations` by primary key.
4. Inserts or conditionally upserts the confirmation row.
5. Commits.

PostgreSQL legacy branch:
1. Reads/locks `ai_requests` by primary key with `FOR UPDATE`.
2. Reads confirmation by primary key without `FOR UPDATE`.
3. Inserts or conditionally upserts confirmation; the write acquires the relevant row/unique-key lock.
4. Commits.

### R2 — claim confirmation

Storage helper: `commercial_storage.py:3037-3066`. The claim operation conditionally updates `ai_request_reconciliation_confirmations` for the exact `request_id`, `admin_id`, pending state and freshness cutoff. This is a separate transaction from preparation and reconciliation. The conditional UPDATE is the write/claim point; there is no preceding explicit `SELECT FOR UPDATE` in the claim helper.

### R3 — apply reconciliation

Storage helper: `commercial_storage.py:3067-3157`.

SQLite branch:
1. `BEGIN IMMEDIATE`.
2. Reads confirmation by `request_id`.
3. Reads request by `request_id`.
4. Reads usage by `(user_id, period)`.
5. Updates `ai_usage`.
6. Updates `ai_requests`.
7. Updates confirmation to completed.
8. Commits.

PostgreSQL legacy branch:
1. `SELECT ... FROM ai_requests WHERE request_id=? FOR UPDATE`.
2. `SELECT ... FROM ai_request_reconciliation_confirmations WHERE request_id=? FOR UPDATE`.
3. `SELECT ... FROM ai_usage WHERE user_id=? AND period=? FOR UPDATE`.
4. Updates `ai_usage`.
5. Updates `ai_requests`.
6. Updates confirmation to completed.
7. Commits.

This confirms the legacy PostgreSQL explicit row-lock acquisition order for reconciliation as request → confirmation → usage. It does not prove a global lock order across all AI writers, lifecycle operations, or future capabilities. SQLite uses one database writer reservation and does not reproduce this row-lock sequence.

## 5. Privacy revoke, AI revoke and account close

### 5.1 AI-only consent revoke

Caller: `commercial.py:4052-4064`.

The handler opens USER_DATA UoW, locks/checks the user's Authorization Fence, then deletes the user's row from `ai_consents`. It does not transition the general Authorization Fence. This is an AI-purpose consent deletion, not a full privacy revoke.

SQLite physical serialization: the UoW's `BEGIN IMMEDIATE` occurs before the Fence check and deletion.

### 5.2 Privacy revoke

Application entry: `commercial_storage.py` lifecycle wrapper.
Capability implementation: `sqlite_user_data_capabilities.py:1068-1082, 1114-1148`.

Within one USER_DATA UoW:
1. If needed, creates a fail-closed Fence row using `INSERT ... ON CONFLICT DO NOTHING`.
2. Reads the Fence and validates lifecycle transition.
3. Updates `user_authorization_fences` by user ID and expected authorization version.
4. Deletes AI reconciliation confirmations whose request IDs belong to the user.
5. Applies the fixed product-data deletion allowlist, including `ai_consents`, `ai_usage`, and `ai_requests`.

Deletion order relevant to AI:
- Confirmation rows are deleted first by subquery over `ai_requests`.
- The configured revoke table tuple then deletes `ai_consents`, `ai_usage`, and `ai_requests` in that order.
- No AI ExternalOperation or project accounting ledger is consulted because the current AI path does not create one.

### 5.3 Account close

Account-close begin commits a blocked Fence before external subscription cancellation. Final close requires a verified cancellation receipt, transitions/validates the Fence and deletes the configured product rows, including AI consent, usage, requests and confirmations. The current deletion path does not preserve a minimum AI in-flight invocation/evidence record because no such AI operation record exists in the live route.

### 5.4 Lock interaction

For the supported SQLite UoW, revoke/close and /ask write UoWs serialize at `BEGIN IMMEDIATE`. This prevents simultaneous SQLite write transactions from interleaving their SQL, but it does not repair the semantic gap between the committed dispatch authorization and the later provider call. The provider call is outside the transaction; revoke may run in that gap and delete the request/usage evidence before the external call starts or finishes.

No row-level PostgreSQL lifecycle-vs-AI graph can be certified: the live USER_DATA factory rejects PostgreSQL, and no concrete PostgreSQL AI lifecycle capability is wired.

## 6. Current schema keys and index coverage

AI tables are created by `commercial_storage.init_commercial_db()` (around lines 256-278), rather than by a dedicated AI accounting migration in the current migration directory.

| Table | Current key / lookup | Relevant write/read behavior | Secondary index evidenced in AI schema block |
|---|---|---|---|
| `ai_consents` | PK `user_id` | Consent read/upsert/delete | None declared |
| `privacy_acceptances` | PK `user_id` | Current-version consent read/delete/upsert | None declared |
| `subscriptions` | PK `user_id` | Active subscription and expiry check | None declared in AI block |
| `ai_usage` | PK `(user_id, period)` | Per-user quota, period aggregate, reserve/settle | None declared in AI block |
| `ai_requests` | PK `request_id` | Reserve, authorize, settle, pending queue | None declared in AI block |
| `ai_request_reconciliation_confirmations` | PK `request_id` | Prepare, claim, reconcile, delete | None declared in AI block |
| `user_authorization_fences` | PK `user_id` | Fence read/CAS transition | No secondary index required for exact user lookup |

Index observations:
- Exact-key lookups have primary-key access paths.
- Pending AI queue filters `ai_requests.status='reserved'` and orders by `created_at`; no corresponding AI status/created-at index is declared in the AI schema block.
- Period aggregate `ai_usage WHERE period=?` has no dedicated period index declared in the AI schema block. Its current implementation may scan the user-period primary-key structure.
- This is a source inventory, not a query-plan measurement. No EXPLAIN or production database inspection was performed.

## 7. Legacy/direct AI storage callers — not the live /ask path

The same module retains older direct-storage functions such as `begin_ai_request`, `_finish_ai_request`, `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota`, and standalone consent helpers.

They open `get_db()` connections directly, do not compose the shared USER_DATA UoW, and do not consistently acquire the Authorization Fence. Some contain PostgreSQL advisory-lock or `FOR UPDATE` branches. These must be treated as legacy APIs and individually retired or fenced in a later bounded change; their existence must not be used to claim that the live AI route is PostgreSQL-ready or globally lock-order-safe.

The source-level callsite inventory must remain current before any removal: a legacy function should not be deleted merely because the current /ask handler does not call it. G494/G499 already track the legacy-callsite ownership boundary.

## 8. Resources that are design-only or not implemented

The following names appear in approved design contracts or previous lock-order proposals but are not current AI SQL resources in the inspected runtime:

- AI-domain `ExternalOperation` identity/row and invocation marker.
- Durable AI dispatch-started / potentially-billable state.
- Dedicated `GlobalBudgetPeriod` row or period-scoped project budget serialization table.
- Project-owned append-only AI accounting events/ledger and replayable aggregate bucket.
- Verified provider billing evidence/invoice record and immutable tariff provenance.
- AI-specific PostgreSQL capability adapter and USER_DATA UoW implementation.
- Durable answer-delivery claim or protected delivery payload.

The existing `external_operations` schema supports product/payment/operational domains; the inspected AI /ask route does not create an AI-domain operation. The reminder-specific ExternalOperation capability and payment-specific repository are not interchangeable AI adapters.

Do not create any of these resources by merely adding an enum value or reusing payment/reminder repositories. Their identity, schema, capability purpose, evidence and concurrency contract require the already-approved AI-specific design gates and owner/legal decisions.

## 9. Source-backed conflict/proof matrix

| Question | Current source result | Status |
|---|---|---|
| What physically serializes live SQLite writes? | `BEGIN IMMEDIATE` before Fence/AI statements | Proven for current SQLite UoWs |
| Is SQLite Fence SELECT a row lock? | No; it is a PK read plus in-memory order tracking | Proven |
| Is live /ask PostgreSQL-ready? | No; live factory rejects non-SQLite backend | Proven fail-closed boundary |
| Is provider invocation durably marked before network I/O? | No marker/AI ExternalOperation in current route | Proven absent in inspected route |
| Does settlement use Fence-first UoW? | No; legacy direct-storage transaction | Proven |
| Does privacy revoke retain AI in-flight evidence? | Deletes confirmations, usage and request rows | Proven current deletion behavior |
| What is legacy PostgreSQL reconciliation row-lock order? | request → confirmation → usage | Proven for that helper only |
| Is that a global AI lock order? | No; other writers and live PG capability are absent/unproven | Not proven |
| Is project global budget represented by a dedicated locked row? | No; current live UoW sums `ai_usage` rows | Proven absent in current AI schema |
| Are current AI queue/period query indexes adequate? | No query-plan evidence; relevant secondary indexes not declared in AI schema block | Not proven |

## 10. Required next proof before implementation

1. Close the complete writer inventory for every legacy AI function using G494/G499 callsites, including imports, tests, admin commands and runtime registrations.
2. Produce an explicit source-to-transaction matrix for each AI operation, separating:
   - transaction entry and backend,
   - physical lock acquisition,
   - logical Fence/domain serialization,
   - row/unique-key lock acquisition,
   - mutation/write order,
   - commit/rollback,
   - external network boundary.
3. For every PostgreSQL sequence, prove the exact deployed adapter and SQL, not only a generic session shell or unused legacy branch.
4. Build a wait-for graph with competing writers and reverse edges. Treat SQLite's database-wide writer serialization separately from PostgreSQL row/advisory locks.
5. Resolve lifecycle evidence preservation and minimum quota/accounting retention before changing revoke/close deletion.
6. Only then derive the final AI lock order and implementation sequence from the complete graph. The candidate sequences in G463/G505 remain candidates, not proven physical order.

## 11. Verification boundary

- Source inspected from branch HEAD `3a0f4435101071c25963080e561f490fe8cb6d81`.
- This G506 change is documentation only.
- No tests were run.
- No EXPLAIN/query plans, database connections, migrations or live data were inspected.
- No provider, Telegram, production configuration, GitHub Actions, merge or deployment was touched.
