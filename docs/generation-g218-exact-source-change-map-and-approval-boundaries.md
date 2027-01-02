# G218 — Exact source change map and approval boundaries

**Status:** documentation-only; implementation backlog and file/function map  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Purpose:** turn G216/G217 into bounded implementation packages with exact current entry points, dependencies, acceptance evidence and approval gates.

## 1. Baseline

G218 re-fetched the following exact source files from the target branch. These hashes are the baseline for this map; any future patch must re-fetch and compare before editing.

| File | Blob SHA |
|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `external_operation_repository.py` | `867adee80fe54668f925e91ed4a977c47937eb0` |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` |

Line numbers below refer to this baseline only. They are navigation aids, not stable patch coordinates.

## 2. Implementation principles

1. Preserve existing user-visible product behavior unless a separately approved product/legal decision changes it.
2. Keep privacy revoke, AI-only revoke and account deletion as distinct workflows.
3. Keep payment entitlement, AI accounting, reminder delivery, product plans, G34 lifecycle and ExternalOperation as separate state machines with explicit atomic handoffs.
4. No provider/Telegram network call while a database transaction or row lock is held.
5. Every mutation that can race with close/revoke must be authorized at a durable, monotonic user fence.
6. Ambiguous external outcomes remain UNKNOWN/NEEDS_REVIEW; no blind retries.
7. No user-data cleanup may erase the minimum unresolved evidence required to reconcile a potentially billable operation; exact retention remains legally gated.
8. The global lock order is not yet proven. The proposed hierarchy is not a license to implement it without the missing caller, constraint and two-session proof.

## 3. Work packages

### WP-00 — Complete the source and schema proof (prerequisite)

**Current files:** all files in §1, plus repository-wide caller and DDL inventory.

**Work:**
- complete callsite search for every writer in `commercial_storage.py` and `storage.py`;
- locate all SQL writers outside these modules;
- map every direct SQL statement to its transaction and caller;
- inventory source DDL, migrations and constraint creation;
- obtain a separately approved live test-branch schema catalog before claiming deployed constraints;
- document process/worker topology and DB driver settings.

**Exit evidence:** complete writer/caller register, constraint map, driver configuration, two-session conflict plan. No source changes in this package.

### WP-01 — Authorization fence and transaction manager

**Current files:**
- `transaction_uow.py` — capability and TransactionManager Protocols;
- `external_operation_coordinator.py` — caller-owned UoW methods and wrapper boundary;
- `generation_repository.py` — lifecycle Protocol;
- `storage.py`, `commercial_storage.py` — legacy independent connection/commit owners.

**New implementation surfaces (names are proposals, not approved APIs):**
- concrete per-user authorization-fence repository;
- concrete TransactionManager and SQLite/PostgreSQL transaction adapters;
- transaction purpose/capability composition with one connection, one begin, one commit/rollback;
- explicit monotonic authorization generation and close/revoke state.

**Must settle first:**
- durable fence placement: separate user-fence table vs lifecycle row;
- how fence lock order composes with G34 lifecycle and payment mutex;
- behavior for users with no lifecycle generation yet;
- cross-process correctness; in-memory FSM cannot be the fence.

**Acceptance:** concurrent fence acquisition; monotonic generation; stale-generation rejection; rollback; no nested UoW; SQLite/PostgreSQL parity; proof no domain lock is acquired before fence.

**Approval:** exact source files/API/schema/migration and test scope must be separately approved. G203 O203-01..06 approval does not authorize implementation.

### WP-02 — AI settlement, revoke, deletion and global budget

**Current storage functions in `commercial_storage.py`:**
- `set_ai_consent` line 2793;
- `revoke_ai_consent` line 2811;
- `begin_ai_request` line 2848;
- `_finish_ai_request` line 2911;
- `reconcile_ai_request` line 3116;
- `revoke_privacy_consent` line 3432;
- `delete_account_data` line 3459.

**Current orchestration:**
- `commercial.py::ai_consent` line 3460;
- `commercial.py::ask_ai` line 3486;
- `bot.py::cmd_revoke_privacy` line 537;
- `ai_assistant.py` contains provider invocation helper(s); exact call graph must be revalidated before patch.

**Required deltas:**
1. use WP-01 fence for consent changes, request reservation, invocation authorization, settlement and close;
2. preserve a durable distinction between RESERVED and PROVIDER_INVOCATION_STARTED;
3. create a durable marker immediately before provider call; call provider outside transaction;
4. classify definitive provider rejection separately from timeout/ambiguous response;
5. reconcile request → confirmation → usage consistently; no reverse lock order;
6. hand off minimal potentially billable evidence before user-scoped AI rows are cleaned up;
7. move global project budget totals to project-owned accounting, not sums of deletable per-user rows;
8. implement a separate answer-delivery state so Telegram send retry never re-invokes provider;
9. ensure AI-only revoke suppresses future authorization and stale answer delivery; full privacy revoke and account close have their own semantics.

**Open product/accounting decisions:** O203-06 detailed quota unit and period; whether quota counts authorized invocation, definitive provider call, completed answer or delivered answer; treatment of definitive rejection and ambiguous provider result. Current UTC calendar-month implementation must not be silently changed.

**Acceptance:** G217-T01..T05; provider timeout after marker; crash before/after marker; revoke racing reservation/dispatch/delivery; global budget unaffected by user deletion; no double settlement; answer delivery retry without provider repeat.

### WP-03 — Payment/account-close serialization and ExternalOperation

**Current payment storage entry points in `commercial_storage.py`:**
- `create_payment_intent` line 345;
- `claim_payment_intent_for_checkout` line 419;
- `activate_subscription` line 517;
- `record_confirmed_payment_for_review` line 733;
- `recover_confirmed_first_payment` line 1069;
- `record_telegram_payment_event` line 1283;
- `mark_telegram_payment_event_processed` line 1528;
- `mark_subscription_cancelled` line 3484;
- `sync_subscription_auto_renew` line 3532;
- `mark_payment_refund_pending` line 3616;
- `mark_payment_refunded` line 3654;
- `recover_confirmed_renewal_payment` line 3911;
- `record_orphan_star_payment_for_refund` line 4069;
- `reconcile_payment_event_as_processed` line 4114;
- `delete_account_data` line 3459.

**Current orchestration in `commercial.py`:**
- `subscription_updated` line 792;
- `successful_payment` line 823;
- `cancel_subscription` line 1191;
- admin review/recovery/reconciliation handlers lines 1750–2229 and 3714–3908.

**Required deltas:**
1. acquire WP-01 authorization fence before payment mutex;
2. make account-close subscription mutation use the same payment serialization boundary;
3. define first-committed fence precedence: if close wins, later paid Telegram event becomes durable evidence/review, not entitlement;
4. wire generic ExternalOperation for invoice/cancel/refund effects according to approved G148 Option A;
5. keep refund and auto-renew cancellation as separate provider operations correlated by workflow_id;
6. ensure durable invocation marker before Telegram call; timeout/incomplete history -> UNKNOWN;
7. finalize local subscription/payment/inbox/ExternalOperation state atomically within one approved UoW where the invariants require it;
8. preserve exact charge, payload, currency, amount, plan, expiry and chain identity validation; never infer amount semantics.

**Acceptance:** G217-T06..T09 and existing payment acceptance P134/P138/P145 plus G159/G160/G162 evidence requirements. Include late payment after close, simultaneous renewal and close, refund cancellation timeout, crash after provider success before local finalize, and stale operation owner fencing.

### WP-04 — Reminder occurrence authorization and recovery

**Current storage entry points in `commercial_storage.py`:**
- `get_due_reminders` line 2696;
- `is_reminder_due` line 2708;
- `advance_reminder` line 2721;
- `get_due_task_reminders` line 2740;
- `is_task_reminder_due` line 2756;
- `advance_task_reminder` line 2772;
- reminder settings mutation lines 2599–2690.

**Current worker:** `commercial.py::reminder_worker` line 3635. Startup task composition: `main.py::run_workers` line 22.

**Required deltas:**
- claim exact reminder occurrence with lease token/fence and authorization generation;
- re-check current consent/subscription/enable state under fence at authorization point;
- send Telegram outside transaction;
- persist confirmed receipt; ambiguous send -> UNKNOWN and operator/reconciliation policy, no automatic duplicate send;
- advance schedule only after terminal occurrence state;
- ensure reminder disable/revoke/close invalidates stale leases;
- include multiple worker processes, not just one asyncio process.

**Acceptance:** G217-T10..T12; simultaneous worker claims; disable between due scan and claim; revoke after claim but before invocation; Telegram timeout after possible send; stale lease owner cannot advance schedule.

### WP-05 — Product/task writes and lifecycle close

**Current task entry points in `commercial_storage.py`:**
- `add_plan_tasks` line 2078;
- `complete_task` line 2161;
- `rebalance_overdue_tasks` line 2256;
- `reschedule_task` line 2265;
- `carry_forward_archived_task` line 2476;
- task history/progress read/write functions around lines 2151–2541.

**Contracts:** `product_repository.py`, `generation_repository.py`; current runtime callers still need full caller map.

**Required deltas:**
- route product writes through immutable user/generation context;
- reject stale generation after close fence;
- use transaction composition, not nested legacy helpers that open/commit independently;
- define which task history survives revoke vs account deletion, per legal policy;
- ensure task/reminder rows are cleaned in bounded, restartable G34 steps only after deletion-ledger receipt.

**Acceptance:** G217-T13; concurrent task write/close; stale generation; restart between cleanup batches; no cleanup before durable ledger receipt.

### WP-06 — G34 lifecycle and ExternalOperation handoff

**Current entry points:** `bot.py::cmd_revoke_privacy` line 537 and `commercial_storage.py::revoke_privacy_consent` line 3432 / `delete_account_data` line 3459. Current G34 procedure/step repository remains a design/Protocol gap.

**Required deltas:**
- implement approved procedure registry, immutable step graph, close fence, step ledger, cleanup checkpoint and finalizer;
- one dispatcher owns external operations; lifecycle stores opaque operation reference and never duplicates Telegram logic;
- no data cleanup before durable deletion-ledger receipt;
- UNKNOWN external step blocks dependent cleanup/finalization;
- keep privacy revoke separate from subscription cancellation; account deletion follows its distinct provider cancellation path;
- retention, audit fields, backup/restore and legal operator model must be resolved before schema retention decisions.

**Acceptance:** G170-A01..14, G172 invariants, G217-T14, restart/replay, duplicate request, concurrent close, Telegram cancellation timeout and local sync failure.

### WP-07 — Concrete persistence adapters and migration

**Current Protocol-only surfaces:**
- `external_operation_repository.py`;
- `external_operation_coordinator.py`;
- `transaction_uow.py`;
- `generation_repository.py`;
- `product_repository.py`;
- `reminder_repository.py`.

**Required deltas:**
- concrete SQLite and PostgreSQL adapters;
- additive, versioned schema migration separate from startup initializers;
- unique constraints and compare-and-swap updates for leases/fences;
- explicit rollback/close on all failure paths;
- no hidden auto-DDL at runtime;
- readiness report checks exact schema version, required indexes and capabilities, read-only.

**Acceptance:** full SQLite/PostgreSQL parity; uniqueness race; lease fencing; crash recovery; rollback; migration preflight; backup/restore; test branch identity and restricted permissions.

## 4. Dependency graph and critical path

```text
WP-00 complete inventory and constraint proof
  -> WP-01 authorization fence + TransactionManager + concrete transaction adapters
       -> WP-02 AI accounting/revoke/delete
       -> WP-03 payment/account-close + ExternalOperation
       -> WP-04 reminder occurrence delivery
       -> WP-05 product/task writes
       -> WP-06 G34 lifecycle orchestration
  WP-07 schema migration/readiness is a cross-cutting prerequisite for concrete adapters
  -> cross-context two-session tests and release evidence
```

This is a dependency proposal. WP-02/03/04/05 may have parallel design work, but runtime changes must converge on one proven transaction/fence implementation. Payment cannot bypass the fence, and G34 cannot be smuggled into the Payment UoW as an implicit lock.

## 5. Approval packages required before implementation

No broad «Продолжай» is interpreted as source authorization. Obtain exact, separate approval for:
1. WP-00 live test-branch catalog inspection and any DB access (must name branch, read-only scope and tool);
2. WP-01 exact files, new files, schema objects and transaction API;
3. WP-02 exact source/test files and quota policy;
4. WP-03 exact payment files, ExternalOperation adapter/schema and provider-call boundary;
5. WP-04 exact reminder worker/storage files and UNKNOWN policy;
6. WP-05 exact product/task files and retention behavior;
7. WP-06 exact G34 files/schema, retention/legal decisions and account-close semantics;
8. WP-07 exact migration/test branch, migration execution and rollback plan;
9. compile/test execution scope;
10. any GitHub Actions, PR, merge, production or deployment action.

Previously granted narrow permissions remain spent; they do not automatically renew. Approved architecture decisions (G148 Option A, O150-01..08, O203-01..06) remain design approvals only.

## 6. Release gates

Do not claim payment or commercial readiness until all relevant gates pass:
- exact provider semantics and evidence;
- complete local transaction/lock proof;
- SQLite/PostgreSQL parity;
- concurrency and crash/failure injection;
- no unresolved UNKNOWN operation affecting entitlement/refund/cancellation;
- privacy/AI consent and payload alignment;
- legally reviewed retention, processor/region and operator model;
- reminder and answer-delivery duplicate/loss controls;
- recovery and backup/restore evidence;
- approved production rollout and rollback.

## 7. Current status

- G216 and G217 are documentation/static analysis, not runtime proof.
- G218 is a file/function implementation map, not source approval.
- The global lock order remains unproven.
- Detailed O203-06 quota semantics remain unresolved.
- G34-O1..O5, D-01/D-02/D-04/D-05/D-08/D-09/D-10 and O-113-01..10 remain open.
- No source/test/schema/migration/DB/Neon/compile/Actions/provider/Telegram/production/deployment/merge/PR workflow changes were made for G218.
