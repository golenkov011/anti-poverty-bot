# G216 — SQL writer, transaction and lock inventory

**Status:** documentation-only static inventory; no source or runtime verification  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Purpose:** convert G202/G215 cross-context findings into a concrete inventory of SQL writers, lock resources, transaction boundaries and missing proof obligations.

## 1. Baseline and integrity

The following exact branch blobs were fetched before writing this inventory:

| File | Blob SHA | Lines |
|---|---|---:|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | 4,173 |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | 535 |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | 3,909 |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | 105 |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | 1,128 |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | 84 |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | 203 |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | 611 |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | 194 |
| `external_operation_repository.py` | `867adee80fe54668a83d3f0b5e3d1a5c9e8a7b3d` | 324 |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | 537 |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` | 195 |

Note: the `external_operation_repository.py` SHA in this table must be treated as a locator captured in the preceding static review, not as an independently re-read verification for this generation; the current branch fetch in G215 returned `867adee80fe54668f925e91ed4a977c47937eb0`. Use the latter exact SHA as the corrected baseline.

This inventory covers the named files and relevant functions identified below. It is not a repository-wide proof of zero additional SQL writers. It does not inspect live database locks, PostgreSQL logs, foreign-key catalogs or deployed runtime topology.

## 2. Executive findings

1. **Legacy connection ownership is distributed.** `storage.get_db()` yields and closes a connection; domain functions generally own their own commits. It is not a shared application Unit of Work.
2. **Payment serialization is local and meaningful.** Most payment mutations acquire `payment_user_locks` and then lock/read payment-owned rows. Account deletion currently updates subscriptions without that mutex.
3. **AI locking has a known inconsistent edge.** PostgreSQL finish/reconcile paths lock request before usage; privacy revoke/account deletion delete confirmation, usage and request in a different effective order. G181 fixed one AI reconciliation order but did not unify deletion.
4. **SQLite and PostgreSQL are not lock-equivalent.** Several SQLite writers use `BEGIN IMMEDIATE`, while PostgreSQL uses advisory locks or row-level `FOR UPDATE`. Acceptance must prove logical outcome parity, not assume identical lock behavior.
5. **Reminder, product, lifecycle and ExternalOperation runtime integration is incomplete.** Their repository contracts exist, but inspected files do not provide concrete shared adapters/UoWs wired into the live worker paths.
6. **No complete lock-order proof is possible yet.** The FK/unique-index/advisory-lock wait graph, complete repository-wide caller inventory and multi-process topology remain unverified.

## 3. Connection and transaction ownership

### 3.1 `storage.py::get_db()`

- Opens SQLite or PostgreSQL connection based on configured backend.
- Yields the connection and closes it in the context-manager cleanup.
- Does not provide a shared application UoW with commit-on-success/rollback-on-exception semantics.
- Domain functions call `conn.commit()` themselves.
- `_execute()` converts `?` placeholders to `%s` for PostgreSQL.
- Some PostgreSQL statements rely on implicit transaction start; SQLite writers use explicit `BEGIN IMMEDIATE` where needed.

**Consequence:** a future UoW must own one connection and explicit transaction boundaries. Existing high-level helpers that call `get_db()` and commit internally must not be invoked inside it. Only connection-accepting low-level methods can participate safely in a composed transaction.

### 3.2 Startup schema work

- `main.py` calls `init_db()` and `init_commercial_db()` before starting polling.
- Both initializers contain DDL/schema inspection and commit work.
- These initializers are startup operations, not request-time transaction primitives.
- Complex future migrations must not be appended casually to startup initialization; migration and readiness need separate controlled ownership.

### 3.3 Diagnostic storage

The inspected `storage.py` request-time writers include:
- `save_user()`: upsert `user_answers`, commit.
- `complete_diagnostic()`: upsert profile + delete `diagnostic_progress`, commit.
- `save_progress()`: upsert `diagnostic_progress`, commit.
- `delete_progress()`: delete progress, commit.
- `delete_user()`: legacy helper deleting progress and profile, commit.

These functions do not acquire a common authorization fence or G34 lifecycle row. They are direct write paths that must be included in any future close-fence caller inventory.

## 4. Payment writer inventory

### 4.1 Serialization primitive

The recurring pattern in payment mutations is:
1. `INSERT INTO payment_user_locks ... ON CONFLICT DO NOTHING`;
2. `SELECT user_id FROM payment_user_locks WHERE user_id=?`;
3. append `FOR UPDATE` on PostgreSQL;
4. read/update payment-owned rows;
5. commit.

SQLite relies on its transaction write-lock behavior; the exact begin semantics differ by function and must be captured in the adapter proof.

### 4.2 Identified payment writers and boundaries

| Function / family | Important resources | Lock / transaction observations |
|---|---|---|
| `create_payment_intent` | payment mutex, intents/subscriptions | payment mutex before relevant state checks; own commit |
| `claim_payment_intent_for_checkout` | payment mutex, intent | payment mutex + conditional state update; own commit |
| `activate_subscription` | payment mutex, payment, intent, subscription, chain | payment mutex then payment-owned state; own commit |
| `record_confirmed_payment_for_review` | payment mutex, payment/review/event | payment mutex; exact review/payment evidence; own commit |
| `recover_confirmed_first_payment` | payment mutex, recovery confirmation, payment/intent/subscription/chain/review/event | locks payment mutex, then confirmation; validates exact records; own commit |
| `mark_telegram_payment_event_processed` | event, payment mutex, committed entitlement, review | re-reads event after payment mutex; exact committed entitlement gate; own commit |
| `mark_subscription_cancelled` | payment mutex, subscription, chain | mutex then exact subscription/chain update; rollback on mismatch |
| `sync_subscription_auto_renew` | payment mutex, subscription, chain | mutex then exact state sync; own commit |
| `mark_payment_refund_pending` | payment mutex, payment | locks user mutex after locating payment; own commit |
| `mark_payment_refunded` | payment mutex, payment, subscription/chain/review | locks user mutex; exact refund-state transition; own commit |
| `recover_confirmed_renewal_payment` | payment mutex, recovery confirmation, subscription, chain, review, event | obtains user mutex then locks confirmation and updates exact chain/event; own commit |
| `record_orphan_star_payment_for_refund` | payment mutex, payment/refund ledger | user mutex before insert/update; own commit |
| `reconcile_payment_event_as_processed` | event, payment mutex, committed payment/entitlement, review | user mutex, evidence re-read, atomic inbox transition |

**Important ordering exception to verify:** recovery paths may read candidate/confirmation data before acquiring the payment mutex, then re-read exact data after the mutex. This can be safe as an optimistic discovery phase, but the complete SQL lock acquisition and FK/unique-index behavior must be included in the wait graph.

### 4.3 Payment vs account deletion

`delete_account_data()` updates `subscriptions` directly and does not acquire `payment_user_locks`. This remains a high-priority concurrency gap. The future protocol must acquire the user authorization fence first, then the payment mutex, and define delayed Telegram payment events after close. Do not solve it by adding a hidden lifecycle/generation lock inside the Payment UoW.

### 4.4 External provider calls

The reviewed payment handlers generally perform Telegram calls in orchestration code outside storage transactions. This is the correct network boundary, but a durable ExternalOperation claim/RUNNING/evidence protocol is not yet wired to these legacy storage functions.

## 5. AI writer inventory

| Function | PostgreSQL order | SQLite behavior | Writes / commit |
|---|---|---|---|
| `set_ai_consent` | no shared user fence observed | driver transaction | insert/update consent; commit |
| `revoke_ai_consent` | no shared user fence observed | driver transaction | delete consent; commit |
| `begin_ai_request` | period advisory xact lock → aggregate reads → user usage read/update → request insert | `BEGIN IMMEDIATE` → same logical reads/writes | usage reserve + request row; commit |
| `_finish_ai_request` | request row `FOR UPDATE` → usage update → request CAS update | `BEGIN IMMEDIATE` then request read → usage/request update | settle/release reservation; commit |
| `prepare_ai_request_reconciliation` | request row `FOR UPDATE` → confirmation upsert | `BEGIN IMMEDIATE` then request read → confirmation upsert | commit |
| `claim_ai_request_reconciliation` | conditional update of confirmation | driver transaction | commit |
| `reconcile_ai_request` | request `FOR UPDATE` → confirmation `FOR UPDATE` → usage `FOR UPDATE` → updates | `BEGIN IMMEDIATE`, then confirmation read → request read → usage/update | commit |
| Legacy `reserve_ai_request` | period advisory lock and aggregate/user quota work | `BEGIN IMMEDIATE` | legacy aggregate reserve; own commit |
| Legacy `settle_ai_request`, `consume_ai_quota` | legacy per-function writes | driver transaction | own commits |
| `record_ai_cost` / `can_spend_ai_budget` | separate aggregate APIs | driver transaction | own transaction boundaries |

G212's bounded inventory found no runtime callers of the legacy aggregate reservation functions in the scanned runtime modules; tests still call them. This is not a repository-wide proof that they are unused. Do not remove them until a fresh repository-wide callsite search and tests migration are separately authorized.

### 5.1 AI deletion conflict

`revoke_privacy_consent()` and `delete_account_data()` delete reconciliation confirmations and user AI aggregates/requests. The finish/reconcile paths lock request before usage. This creates a plausible PostgreSQL wait cycle and can erase unresolved provider evidence.

The required correction is not merely statement reordering. The target needs:
- one proven AI request → confirmation → usage order across all mutations;
- a close/revoke fence;
- a durable minimal evidence handoff for potentially billable in-flight requests;
- a project-owned budget ledger independent of deletable user aggregates;
- an approved policy for preserving or deleting user-identifiable accounting fields.

## 6. Reminder and task writer inventory

The inspected `commercial_storage.py` reminder/task writes include:
- task completion/rebalancing/rescheduling/carry-forward;
- reminder interval/timezone/daily-time settings;
- reminder enable/disable;
- advancing user and task reminder schedules.

These functions commit independently. The reminder queue repository exposes a lease/receipt protocol, but the inspected live worker still uses legacy read/check/send/advance operations.

`main.py` starts polling and `reminder_worker(bot)` as separate concurrent tasks. `handle_as_tasks=False` serializes polling updates but does not serialize the independent worker. A future adapter must define occurrence identity, lease/fencing, authorization generation, send result and UNKNOWN recovery. Telegram send remains outside the transaction.

## 7. Product, generation, ExternalOperation contracts

- `GenerationRepository`, `ProductRepository`, `ReminderQueueRepository`, and `ExternalOperationRepository` are Protocol-level interfaces in the inspected files.
- `TransactionManager` / purpose-bound UoW types define contracts, not concrete runtime persistence.
- `ExternalOperationCoordinator` has methods that can operate inside a caller-owned UoW and wrapper methods that request repository UoWs, but the inspected repository is a Protocol; no concrete SQLite/PostgreSQL adapter is wired here.
- Product context UoW contract requires an immutable user/generation context and rejects stale/non-active generations; no concrete adapter in the inspected runtime establishes the lock order.
- G34 lifecycle procedure/step ledger is not wired into the current revoke/delete handlers.

**Consequence:** no claim of end-to-end atomicity can be made from Protocol definitions alone.

## 8. Direct writer and lock inventory: known omissions

The following are not yet proven closed:
1. Every direct SQL writer/caller outside the inspected named modules.
2. All SQL foreign-key cascades, deferred constraints and index uniqueness waits.
3. PostgreSQL advisory lock keys and any collision behavior beyond the observed AI period lock.
4. Whether startup/worker process topology can run multiple bot instances against the same DB.
5. SQLite connection pragmas, busy timeout, FK enforcement and transaction mode in every deployed environment.
6. Every transaction's implicit begin point and behavior on early return/exception for both drivers.
7. Payment row sub-order across every recovery/refund path, including any lock acquired by helper SQL.
8. Whether deletion cleanup can conflict with product/task/reminder writes on shared rows.
9. Whether the test DB identity and permissions are restricted to the approved test branch.
10. Whether any connector/provider callback or scheduled job writes the same tables outside this bot process.

## 9. Required next proof package (G217)

G217 should complete the **resource wait-for graph**, not implement changes:
- build a table for every write-capable function with table set, statement order, lock primitive, begin/commit boundary, caller(s), and authorization requirement;
- search all repository files for direct SQL and all references to writer APIs;
- inventory FK and unique constraints from source DDL (not live DB);
- enumerate advisory lock keys and row-lock clauses;
- construct transaction-pair conflict edges and identify cycles;
- distinguish confirmed source-order cycles from hypothetical index/FK/driver effects;
- document single-process and multi-process assumptions separately;
- map each unresolved edge to exact acceptance tests and a future approval package.

## 10. Decision and permission status

Already approved architecture directions remain:
- one generic ExternalOperation mechanism (G148 Option A);
- O150-01..08;
- O203-01..06 broad architecture, with detailed O203-06 quota semantics still unresolved.

Still open:
- detailed user quota unit, failed-provider allowance behavior and quota period;
- G34-O1..O5;
- D-01/D-02/D-04/D-05/D-08/D-09/D-10;
- O-113-01..10;
- concrete user authorization fence placement/API;
- final global lock-order proof;
- AI provider evidence/pricing, consent/payload alignment, reminder and answer-delivery retention.

**No implementation is authorized.** No source/test/schema/migration/database/Neon/compile/Actions/provider/Telegram/production/deployment/merge/PR workflow changes were made. Source changes, test authoring, test execution and schema/database work continue to require their own explicit approvals.
