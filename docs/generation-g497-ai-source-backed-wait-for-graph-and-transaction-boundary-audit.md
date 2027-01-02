# G497 — AI source-backed wait-for graph and transaction-boundary audit

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `7290a30547ffdd0f680da15d3a39f40552a1e1e0`
Scope: documentation-only source audit of the current AI request, consent, lifecycle, settlement and delivery paths. No final lock order is selected or approved. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes were made.

Related contracts: G42, G201, G463, G464, G467, G496.

## 1. Executive conclusion

The current source does not implement the AI_DISPATCH → AI_EVIDENCE → AI_DELIVERY lifecycle described as a target architecture. The live `/ask` path remains hybrid:

1. reserve user quota and create `ai_requests` inside a USER_DATA UoW;
2. run a separate fence/consent authorization UoW;
3. call the AI provider outside a database transaction;
4. settle through legacy `commercial_storage._finish_ai_request()`, which opens and commits its own database transaction;
5. run a separate fence/consent delivery-authorization UoW;
6. send the answer to Telegram after that UoW has committed.

There is no durable AI ExternalOperation invocation marker between authorization and provider I/O. There is also no AI-specific project-owned append-only accounting ledger in the live path. Privacy revoke and account close delete both `ai_requests` and `ai_usage`. Therefore a provider request that is already in flight can outlive the user-level evidence needed to settle or reconcile its cost.

The most important current race is not a hypothetical row-lock cycle: it is a transaction-boundary gap. A successful authorization check commits, then revoke/close can commit, and only afterwards the provider call can begin. A second gap exists between answer-delivery authorization commit and Telegram send.

## 2. Source-backed transaction paths

### 2.1 SQLite write transaction and fence

Source:
- `sqlite_transaction_session.py`, `SQLiteTransactionSession.begin()` (lines 86–123).
- `sqlite_payment_capabilities.py`, `SQLiteAuthorizationFenceCapability.lock_authorization_fence()` and `transition_authorization_fence()` (lines 257–315).
- `transaction_manager.py`, `DefaultTransactionManager._unit_of_work()` (lines 181–220).

Observed behavior:
- A SQLite write UoW executes `BEGIN IMMEDIATE` before capability construction and before the fence read.
- The fence capability then reads `user_authorization_fences` by `user_id`; it records the user in an in-memory lock-order tracker. The fence transition is a compare-and-swap UPDATE by user ID and expected authorization version.
- The manager commits once after the UoW body returns; it does not retry commit. If the body or commit raises, it attempts rollback once and closes the session.
- Consequently, for this backend, the physical writer-serialization resource is acquired before the logical/domain fence check. The phrase “Fence first” describes the required capability/domain order, not the physical SQLite lock acquisition order.

Important limitation:
- `SQLiteTransactionLockOrder` tracks fence, payment scope and reminder occurrence/operation state only. It has no AI budget, AI request, reconciliation, project-accounting or AI ExternalOperation resources.
- `BEGIN IMMEDIATE` serializes SQLite writers globally. It does not prove a PostgreSQL row/advisory-lock order and must not be used as evidence for one.

### 2.2 AI reservation

Source:
- `commercial.py`, live `/ask` handler (lines 4150–4272).
- `sqlite_user_data_capabilities.py`, `SQLiteUserDataAIConsentCapability.reserve_ai_request()` (lines 321–382).

Observed SQL/resource sequence inside the first USER_DATA write UoW:
1. `BEGIN IMMEDIATE` is already active.
2. caller invokes `lock_authorization_fence(user_id)`.
3. AI consent capability checks the fence, privacy acceptance and AI consent.
4. It reads active subscription state.
5. It aggregates `ai_usage` rows for the period (global request count and reserved/recorded cost).
6. It reads the per-user `ai_usage(user_id, period)` row.
7. It UPSERTs `ai_usage(user_id, period)`, adding one request and the reserve.
8. It inserts a `reserved` row into `ai_requests`.
9. UoW commits.

The logical global budget is currently enforced by an aggregate over user-scoped `ai_usage`; there is no separate project-owned bucket/event resource in this live implementation. Under SQLite, the write transaction's global writer serialization prevents concurrent write reservations from passing the aggregate check simultaneously. That property does not establish a PostgreSQL implementation.

### 2.3 Dispatch authorization and provider call

Source: `commercial.py`, lines 4206–4224; `sqlite_user_data_capabilities.py`, lines 384–412.

Observed sequence:
1. A second USER_DATA UoW begins.
2. It reads the same user's fence, consent, subscription and reserved `ai_requests` row.
3. `authorize_ai_dispatch()` returns a boolean; it does not persist an invocation marker or change the request to a durable RUNNING state.
4. The UoW commits.
5. Only after commit does `answer_financial_question()` perform provider network I/O.

This creates a concrete interleaving:
- T1 dispatch authorization reads an open fence and reserved request, then commits.
- T2 privacy revoke/account close acquires its own write UoW, blocks the fence, deletes the AI request and usage rows, then commits.
- T1 proceeds to provider I/O because its earlier boolean result is already in memory.

The second fence check is therefore not an atomic authorization-to-dispatch handoff. No current source row or ExternalOperation proves that provider invocation was durably authorized before revoke/close.

### 2.4 Provider settlement

Source:
- `commercial.py`, lines 4237–4249.
- `commercial_storage.py`, `_finish_ai_request()` and wrappers (lines 2837–2913).

Observed behavior:
- Provider I/O is outside the database transaction.
- On provider success, the handler calls legacy `settle_ai_request_by_id()`.
- `_finish_ai_request()` opens its own connection/transaction, independently of the earlier USER_DATA UoW.
- PostgreSQL path: `SELECT ... FROM ai_requests WHERE request_id=? FOR UPDATE`.
- SQLite path: `BEGIN IMMEDIATE`, then the request read.
- If the request is still `reserved`, it updates the matching `ai_usage(user_id, period)` aggregate by subtracting the reserve and adding actual cost, then conditionally updates that `ai_requests` row to `settled` and commits.
- It does not acquire the Authorization Fence, does not use a caller-owned AI_EVIDENCE capability, and does not append a project-owned accounting event.
- A missing/deleted request or non-reserved state returns false. A failed settlement after provider success leaves the handler with a manual reconciliation message, but the code does not establish a durable provider receipt bound to a project-owned operation identity.

A revoke/close transaction can therefore delete the request while the provider call is in flight. Subsequent settlement can fail because the request no longer exists. The provider may have incurred cost even though the user-level reservation and usage rows have been erased.

### 2.5 Revoke and account close

Source: `sqlite_user_data_capabilities.py`, `SQLiteUserDataLifecycleCapability` (lines 959–978 and 1110–1217).

Observed behavior:
- Both `_REVOKE_TABLES` and `_CLOSE_TABLES` include `ai_consents`, `ai_usage` and `ai_requests`.
- `revoke_privacy_consent()` transitions the fence to blocked and then deletes the allowlisted user data in the same caller-owned transaction.
- `close_account()` validates cancellation evidence, transitions the fence to blocked, deletes the close allowlist, and updates local subscription state.
- The deletion helper first removes AI reconciliation confirmation rows associated with the user's AI requests.
- `external_operations` is not in either deletion allowlist, but the current AI path does not create an AI ExternalOperation that could preserve invocation/evidence state.

This is consistent with the earlier G201 concern: current deletion cannot distinguish a reservation that was never dispatched from a potentially billable provider request that has already crossed the network boundary.

### 2.6 Answer delivery

Source: `commercial.py`, lines 4250–4271; `sqlite_user_data_capabilities.py`, lines 414–428.

Observed sequence:
1. After settlement, a third USER_DATA UoW reads the fence, current consents and settled request.
2. The UoW commits.
3. `message.answer(answer)` sends the Telegram message.

A revoke/close can commit between steps 2 and 3. The current authorization check is a read/check, not a durable delivery operation with a lease or terminal evidence. Provider settlement and Telegram delivery are not represented as separate durable state machines.

## 3. Source-backed wait-for graph

The graph below records only dependencies supported by current source. “Wait” means a transaction may be serialized or blocked by the named database resource; it does not imply a PostgreSQL lock mode where the source has not implemented one.

| Transaction/path | First physical resource | Domain checks / data resources | Mutations | External I/O |
|---|---|---|---|---|
| SQLite AI reserve | SQLite writer reservation via `BEGIN IMMEDIATE` | fence read; consent/acceptance; subscription; aggregate and per-user `ai_usage` | `ai_usage` UPSERT → `ai_requests` INSERT | none |
| SQLite AI dispatch check | SQLite writer reservation via `BEGIN IMMEDIATE` | fence read; consent/acceptance; subscription; reserved `ai_requests` read | none | none; returns boolean |
| AI provider call | no DB transaction held by the shown handler | no durable DB resource held | none | provider request |
| Legacy AI settlement, SQLite | SQLite writer reservation via `BEGIN IMMEDIATE` | `ai_requests` read; matching `ai_usage` row | `ai_usage` UPDATE → `ai_requests` UPDATE | none |
| Legacy AI settlement, PostgreSQL | `ai_requests` row lock via `SELECT FOR UPDATE` | matching `ai_usage` row | `ai_usage` UPDATE → `ai_requests` UPDATE | none |
| Privacy revoke/account close, SQLite | SQLite writer reservation via `BEGIN IMMEDIATE` | fence read and CAS transition | delete reconciliation confirmations; delete user allowlist including AI request/usage; close path updates subscription | cancellation may have occurred before close UoW; no provider call inside this shown delete method |
| AI answer delivery check | SQLite writer reservation via `BEGIN IMMEDIATE` | fence read; consent; settled `ai_requests` read | none | none; returns boolean |
| Telegram answer send | no DB transaction held by the shown handler | relies on earlier boolean | none | Telegram send |

### 3.1 Edges and their status

- SQLite write UoWs → global SQLite writer serialization: **observed** from `BEGIN IMMEDIATE`.
- AI reservation → fence/consent → subscription → `ai_usage` aggregate/per-user row → `ai_usage` mutation → `ai_requests` insert: **observed SQL order**, but all are inside one SQLite globally serialized writer transaction.
- Revoke/close → fence transition → reconciliation-confirmation deletion → AI/user-data deletion: **observed method order**.
- Provider call → legacy settlement: **observed sequential control flow**, but there is no DB lock held across the network call.
- Dispatch authorization → provider call: **not atomic**; the committed boolean check does not reserve or fence the external invocation.
- Settlement → Authorization Fence: **no edge in current source**; the legacy settlement function does not acquire the fence.
- AI request → ExternalOperation / HMAC identity alias: **no edge in current AI source**; no AI operation is prepared by `/ask`.
- Project accounting event → project bucket projection: **not implemented in the live AI path**.
- Delivery authorization → Telegram send: **not atomic**; the check commits before send.
- PostgreSQL AI reservation/fence lock graph: **not established by the inspected runtime source**. `PostgresTransactionSession` accepts an injected capability builder; this session file does not itself implement AI capabilities or their lock primitives. The legacy settlement function does contain a PostgreSQL `SELECT FOR UPDATE` on `ai_requests`, but that single row lock is not a complete AI UoW or global-budget serialization proof.

## 4. Potential cycles versus proven gaps

No complete PostgreSQL wait-for graph can be certified from the inspected source because the concrete PostgreSQL AI capability builder and its row/advisory-lock acquisition sequence are not present in the inspected runtime files. It would be incorrect to invent a cycle or declare the absence of one.

For SQLite, `BEGIN IMMEDIATE` serializes writers before domain reads, so the current AI and lifecycle write paths do not expose a source-level multi-resource row-lock cycle in the same way a PostgreSQL implementation might. The principal defect is instead the external-call handoff gap and deletion of unresolved AI evidence.

The following potential future cycle must be checked before PostgreSQL implementation:
- transaction A acquires Fence, then a project-budget serialization resource, then AI request/operation rows;
- transaction B acquires an AI request/operation row or project-budget row first, then attempts Fence or the same budget resource;
- if the order differs, A waits for B while B waits for A.

This is a risk scenario, not a claim that the current PostgreSQL runtime executes these exact steps.

## 5. Required graph additions before implementation

A source-backed PostgreSQL graph must name, for every capability method:
- exact SQL statement and table/index/row or advisory-lock key;
- lock mode and when the lock is acquired;
- transaction purpose and caller-owned connection;
- nested capability calls and any function that opens another connection;
- mutation order separately from lock-acquisition order;
- commit/rollback boundary;
- whether any network I/O occurs while a transaction is open;
- reverse edges and a cycle check for every pair of overlapping transaction paths.

The global AI budget key must use G42's complete logical dimensions: `(period, provider_code, model_route, currency_basis)`. A key that omits currency basis is not equivalent.

## 6. Decisions and blockers that remain open

1. O203-06: exact per-user quota semantics and reservation/settlement behavior.
2. D-05 / O-113 / G114: lawful purpose, minimum evidence and retention duration for unresolved AI operations after revoke/close.
3. Provider identity: stable pre-call logical identity and provider receipt correlation; do not assume provider idempotency.
4. Typed provider usage/billing evidence: exact provider, base URL/route, model, currency, tariff version, token usage, actual billed amount and provenance.
5. Project accounting: append-only reservation/settlement/unknown events and replayable bucket projection.
6. AI ExternalOperation domain/envelope/fingerprint and capability ownership.
7. Delivery policy: whether a revoke blocks a not-yet-started Telegram send, and how uncertain Telegram outcomes are reconciled.
8. Budget overrun behavior: actual provider cost must remain truthful even if it exceeds the reserve; an estimate must not be labelled provider-confirmed.
9. PostgreSQL adapter and independent-connection concurrency tests.

## 7. Safe next step

Do not change the live `/ask` path yet. The next documentation step is to turn this inventory into a PostgreSQL-specific lock worksheet only after locating or explicitly defining the concrete capability builder and SQL adapters. In parallel, obtain the owner/legal decisions for O203-06 and D-05/O-113. Only then can a single lock order be frozen and tested.

This audit is documentation-only. No tests were run as part of this document; no runtime behavior is claimed to have changed.
