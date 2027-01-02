# G288 — WP01-D source-to-edge traceability and current-path corrections

## 0. Status, baseline, and scope

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `d6942b8b3974781b975b864e472d6212b0158517` (G287)
- Date: 2026-12-24
- Scope: documentation-only source-to-edge traceability for the five G287 scenarios, using current branch source readback.
- No source code, tests, schemas, migrations, database/Neon, GitHub Actions, Telegram/provider calls, deployment, merge, or PR workflow changes.

G288 corrects the evidentiary status of G287 where current source does not support a proposed wait-for edge. It does not silently treat target architecture as current runtime behavior.

## 1. Evidence labels

- **Current source path:** concrete function and statement present in the inspected branch.
- **Potential row-lock edge:** a PostgreSQL statement that can wait for a conflicting row lock if the relevant row exists and another transaction holds it.
- **Logical target edge:** a resource order required by approved architecture but not currently wired to the runtime path.
- **Not evidenced:** no source statement/call site currently establishes the proposed edge.
- **Race / TOCTOU:** a correctness window between separate reads/checks and a later write or provider call; it is not automatically a database deadlock.
- **Conditional cycle:** both directed wait edges can coexist only under the stated overlap and row/resource conditions. It is not an observed deadlock.

A source fingerprint is the Git blob SHA read from the current branch. Line references below refer to the contents returned for that SHA at this baseline.

## 2. Current source fingerprint register

| File | Current blob SHA | Role in G288 |
|---|---|---|
| `transaction_uow.py` | `2e25c4a1aaa11def71d05e7a495d00e92ca548e1` | Payment/fence/ExternalOperation capability contracts |
| `transaction_manager.py` | `3eac899ac1f0e13f55b5da2c40f6efed86cbd608` | Current manager composition and transaction owner |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | Coordinator lock helper and standalone UoW wrappers |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | Operation UoW lock protocol |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Reminder occurrence lease/authorization protocol |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Context-bound Product UoW protocol |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | Generation UoW and generation-lock protocol |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | Legacy payment, consent, AI accounting, task and deletion storage |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | AI request flow and reminder worker |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | Consent revoke and account deletion handlers |

These fingerprints are refreshed for G288. They do not prove repository-wide absence of other writers or dynamically loaded code.

## 3. Scenario A — payment versus account close/deletion

### A.1 Current source trace

1. `commercial_storage.py:531-541`, `activate_subscription()`:
   - opens a legacy `get_db()` context;
   - inserts the user's `payment_user_locks` row if absent;
   - on PostgreSQL, selects that row `FOR UPDATE`;
   - then inspects and mutates payment/subscription state.
2. `commercial_storage.py:3484-3500`, `mark_subscription_cancelled()`:
   - similarly creates/selects the user's `payment_user_locks` row;
   - on PostgreSQL, locks it `FOR UPDATE`;
   - then updates the exact subscription and, when present, its chain ledger.
3. `commercial_storage.py:3459-3482`, `delete_account_data()`:
   - deletes user-owned tables, including AI/task/reminder data;
   - updates `subscriptions` to cancelled;
   - does **not** insert/select/lock `payment_user_locks`.
4. `bot.py:716-735`, account deletion handler:
   - reads the cancellation target;
   - calls Telegram to cancel recurring billing;
   - calls `mark_subscription_cancelled()`;
   - only after that function returns, calls `delete_account_data()`.
   These are sequential calls; the payment lock transaction in `mark_subscription_cancelled()` is committed/closed before the separate deletion transaction begins.
5. `revoke_privacy_consent()` at `commercial_storage.py:3432-3456` deletes product/AI/consent data but does not mutate subscription state or acquire the payment lock.

### A.2 Corrected wait-for conclusion

G287's candidate cycle `P -> F` versus `F -> P` is **not evidenced by the current account-close/deletion source path**:
- the reviewed legacy account-deletion function does not acquire P;
- the reviewed legacy paths do not acquire the new AuthorizationFence F;
- the delete handler calls the payment-locking cancellation function and the deletion function sequentially, not in one transaction holding P across deletion.

Therefore, G288 withdraws the implication that the current account-deletion path establishes a P/F deadlock cycle.

### A.3 Actual current risk

There is a **payment-lock bypass / consistency race**, not a proven deadlock:
- payment activation and explicit local subscription cancellation serialize through `payment_user_locks`;
- `delete_account_data()` updates the same subscription row without that mutex;
- concurrent activation/deletion may therefore be ordered by subscription-row write serialization, but deletion does not participate in the agreed payment-scope mutex and has no fence/close precedence in this legacy path.

No claim is made about which final state wins under all supported database/isolation configurations; that requires an integration test and explicit semantics.

### A.4 Target architecture trace

- `transaction_uow.py` declares `lock_payment_scope()` on both PaymentTransactionCapability and PaymentExternalOperationCapability. This is the duplicate ownership already identified by G285.
- `external_operation_coordinator.py:97-124` calls `uow.lock_payment_scope()` for PAYMENT operations from `_lock_scope()`.
- `transaction_manager.py` exposes only the payment/readiness compositions; the payment UoW contains AuthorizationFence, Payment, and PaymentExternalOperation capabilities.

This target seam is not yet a runtime replacement for the legacy functions above.

**Disposition:** P ownership defect is source-confirmed in the new contract; legacy deletion bypass is source-confirmed; P/F deadlock cycle is not source-confirmed. Required correction is one payment-lock owner plus a close/deletion path that participates in the approved precedence, not an assertion that the current path already deadlocks.

## 4. Scenario B — consent revoke versus reminder send

### B.1 Current source trace

1. `commercial.py:3635-3710`, `reminder_worker()`:
   - obtains due reminders using `get_due_reminders()` / `get_due_task_reminders()`;
   - checks `has_privacy_consent(user_id)`;
   - checks subscription entitlement and due state;
   - calls `await bot.send_message(...)`;
   - advances the reminder after the send attempt.
2. For task reminders, the worker similarly checks consent/entitlement/due state, then sends Telegram, then advances the task reminder.
3. `bot.py:551-579` calls `revoke_privacy_consent()` after the user's confirmation.
4. `commercial_storage.py:3432-3456` deletes `privacy_acceptances`, task reminder rows, task rows, AI consent/usage/request rows and related user data in one legacy storage transaction.
5. `reminder_repository.py:125-144` separately defines `claim_occurrence()` and `authorize_delivery()` for a lease-bound reminder protocol. The inspected `commercial.py` worker does not call these protocol methods; it uses the legacy storage functions above.

### B.2 Corrected wait-for conclusion

The proposed G287 cycle `R -> F` versus `F -> R` is **not evidenced in the current worker**:
- the current worker does not acquire the new AuthorizationFence;
- it does not call ReminderQueueRepository claim/authorization methods;
- no reviewed source shows it holding a reminder-row lock while waiting for the fence.

Therefore, this is not currently a demonstrated R/F deadlock candidate.

### B.3 Actual current risk: consent-check/send race

The current worker has a source-confirmed TOCTOU window:
- consent is checked at `commercial.py:3647` (and again for task reminders at `3676`);
- Telegram send occurs later at `3657` or `3686`;
- revoke can execute between the consent check and the network call;
- there is no shared fence lock or committed ExternalOperation invocation marker between those events in this worker path.

The comment says consent is re-checked immediately before sending, but that is still a separate read; it is not atomic with the provider effect. A revoke after the check can race with the send.

This is an authorization correctness gap, not a database deadlock.

### B.4 Target architecture trace

O246-04/O246-05 and O282-03/O282-04 require:
- one shared fence in the dispatch-capable UoW;
- current consent/task/occurrence revision validation and ExternalOperation marker in one transaction;
- canonical ExternalOperation lease/fencing;
- commit before Telegram;
- reconcile potentially in-flight sends rather than blindly retry.

The current worker has not been shown to use that composition.

**Disposition:** current consent-check/send TOCTOU is source-confirmed; current R/F wait cycle is not evidenced; reminder lease/ExternalOperation ownership remains an architecture integration gap.

## 5. Scenario C — AI request versus consent revoke

### C.1 Current source trace

1. `commercial.py:3525-3539` checks `has_ai_consent(user_id)` and returns if consent is absent.
2. `commercial.py:3588-3592` calls `begin_ai_request()` after building the request and reservation.
3. `commercial.py:3603-3615` calls the AI provider after the reservation transaction has returned.
4. `commercial.py:3621-3624` calls `settle_ai_request_by_id()` after provider success.
5. `commercial_storage.py:2804-2808` implements `has_ai_consent()` as a standalone read.
6. `commercial_storage.py:2811-2815` implements `revoke_ai_consent()` as a standalone delete from `ai_consents` and commit.
7. Full privacy revoke uses `revoke_privacy_consent()` at lines 3432-3456, which deletes `ai_consents`, then `ai_usage`, then `ai_requests`.

### C.2 Corrected wait-for conclusion

The exact G287 candidate cycle `Q -> C/F` versus `F/C -> Q` is **not established by the current AI consent check**:
- the current path performs a standalone consent read;
- no AuthorizationFence is acquired by this legacy flow;
- the narrow `revoke_ai_consent()` path deletes only the consent row and does not lock quota/request rows.

### C.3 Actual current risks

**Consent TOCTOU:** consent can be revoked after `has_ai_consent()` returns true and before `begin_ai_request()` or the AI provider invocation. There is no atomic fence/version check coupled to the invocation marker in this legacy path.

**Potential settlement/revoke deadlock:** the full `revoke_privacy_consent()` path deletes `ai_usage` before `ai_requests`. The settlement path described in Scenario D locks `ai_requests` before updating `ai_usage`. When the same user's corresponding rows exist and concurrent PostgreSQL transactions overlap, these opposite row-lock orders can form a conditional cycle. The narrow AI-only revoke path does not itself show this pair of deletes.

**Disposition:** consent TOCTOU is source-confirmed; the full privacy-revoke versus settlement cycle is conditional and traced in Scenario D; no current F/C/Q cycle is established.

## 6. Scenario D — AI quota settlement versus account deletion

### D.1 Current source trace

1. `commercial_storage.py:2911-2974`, `_finish_ai_request()`:
   - on PostgreSQL, selects the request row `FOR UPDATE` by `request_id`;
   - while retaining that transaction/row lock, updates the matching `ai_usage` row;
   - then updates the `ai_requests` row to terminal status;
   - commits.
2. `commercial_storage.py:3459-3482`, `delete_account_data()`:
   - deletes `ai_usage` before `ai_requests` in its ordered table list;
   - commits only after all listed deletes and the subscription update.
3. `commercial_storage.py:3432-3456`, `revoke_privacy_consent()`:
   - also deletes `ai_usage` before `ai_requests`.
4. `commercial_storage.py:2848-2908`, `begin_ai_request()`:
   - on PostgreSQL, acquires a transaction-scoped advisory lock keyed by the AI reservation period;
   - reads global totals and the user's `ai_usage` row;
   - upserts `ai_usage`;
   - inserts a new `ai_requests` row;
   - commits.
   This is a separate observed ordering and must be included in any later complete AI lock inventory.
5. `commercial.py:3588-3592` invokes reservation; `commercial.py:3621-3624` invokes settlement.

### D.2 Conditional wait-for cycle supported by source

For a matching user's reservation row and usage row, two concurrent PostgreSQL transactions can reach:

- Settlement transaction S: holds the `ai_requests` row lock from `SELECT ... FOR UPDATE`; waits to update the matching `ai_usage` row.
- Deletion/revoke transaction D: holds the matching `ai_usage` row lock from `DELETE`; later waits to delete the matching `ai_requests` row.

Wait-for graph:

`S -> D` (S waits for the `ai_usage` row held by D)
`D -> S` (D waits for the `ai_requests` row held by S)

This is a **source-traced conditional deadlock candidate** for PostgreSQL, not an observed deadlock. It requires both rows to exist for the same user and the transactions to overlap at the conflicting statements. PostgreSQL may detect and abort one transaction; the actual runtime result has not been tested.

The same opposite order exists in both account deletion and full privacy revoke. The narrow `revoke_ai_consent()` does not delete these accounting rows.

### D.3 SQLite distinction

The legacy SQLite paths use transaction-level writer serialization (including `BEGIN IMMEDIATE` in AI settlement). This does not produce the same two-row PostgreSQL wait-for cycle, but it can still produce writer contention/busy behavior. G288 makes no claim of SQLite concurrency success.

### D.4 AI global/user budget ordering

The current `begin_ai_request()` uses one period-scoped PostgreSQL advisory transaction lock before its `ai_usage` reads/writes. The user request count and global request/cost totals are both represented through `ai_usage`; this source does not show two independent row-lock owners acquiring separate Q and B mutexes in opposite order.

Accordingly, G287's hypothetical `Q <-> B` cycle is **not evidenced by this implementation**. O203-06 remains unresolved as an architecture/product decision, and the complete accounting semantics still need review, but the current source trace must not invent a separate Q/B deadlock.

### D.5 Required correction direction

Before implementation, select one canonical AI accounting lock/order and ensure deletion/revoke and settlement follow it. Possible safe designs require explicit owner review; G288 does not prescribe a code change. At minimum:
- avoid opposite `ai_requests -> ai_usage` and `ai_usage -> ai_requests` lock order;
- define deletion behavior for a pending/reserved request;
- preserve idempotent settlement/reconciliation semantics;
- ensure all paths use one transaction contract;
- add a PostgreSQL two-session deadlock regression test after separate approval.

**Disposition:** strongest source-traced conditional deadlock candidate in G288; not runtime reproduced.

## 7. Scenario E — task mutation versus generation lifecycle

### E.1 Current source trace

1. `commercial_storage.py:2161-2176`, `complete_task()` updates `action_tasks` and then disables `task_reminders` in one legacy `get_db()` transaction.
2. `commercial_storage.py:2265-2303`, `reschedule_task()` reads and updates `action_tasks`, then writes schedule events and `task_reminders`, with optimistic predicate on the previous due date.
3. `product_repository.py:528-540` exposes a context-bound Product UoW factory; the protocol does not itself prove a shared physical transaction with Generation.
4. `generation_repository.py:103-105` declares `lock_generation()`; lines 168-171 declare a separate Generation UoW factory.
5. The reviewed legacy task functions do not acquire a Generation row lock. The reviewed source does not establish a runtime path that holds T and waits G or holds G and waits T.
6. G34 O1..O5 remain unresolved, so lifecycle transition semantics are not approved.

### E.2 Corrected wait-for conclusion

The G287 `T -> G` versus `G -> T` cycle is **hypothetical target risk only**. Separate Product/Generation repository contracts are source-confirmed, but that fact alone does not establish that the current legacy task functions lock the same generation resource.

**Disposition:** no current task/generation deadlock edge established; composition and lifecycle ownership remain unproven.

## 8. Consolidated corrected edge register

| Scenario | Current source evidence | Corrected classification | G287 adjustment |
|---|---|---|---|
| Payment ↔ deletion | Payment activation/cancellation lock P; deletion updates subscription without P; no current F in legacy path | Payment-lock bypass / state race; no current P/F cycle shown | Withdraw current-path P/F deadlock implication |
| Revoke ↔ reminder | Worker checks consent then sends; revoke deletes consent/reminder data; no shared fence/marker in worker | Source-confirmed TOCTOU; no R/F wait cycle shown | Replace deadlock emphasis with dispatch authorization race |
| AI ↔ revoke | Standalone consent check; separate AI reservation/provider/settlement; full privacy revoke deletes usage then requests | Consent TOCTOU plus same conditional settlement/revoke cycle as Scenario D | No current F/C/Q cycle shown |
| AI settlement ↔ deletion | Settlement locks request then updates usage; deletion removes usage then requests | Source-traced conditional PostgreSQL deadlock candidate | Upgrade from generic hypothesis to concrete opposite row-lock order |
| Task ↔ generation | Legacy task rows updated; generation lock exists only as separate repository protocol in reviewed contract | Hypothetical only; no current T/G edge | Do not imply current cycle |

## 9. Architecture and implementation implications

The source trace reinforces these independent blockers:

1. **Fence integration is not runtime-wide.** The current bot consent and reminder flows still use legacy standalone storage calls. New AuthorizationFence contracts do not automatically protect them.
2. **ExternalOperationCoordinator is not lock-neutral.** Its `_lock_scope()` calls payment/product locks, and standalone wrappers open repository UoWs. O282-02 still requires correction before caller-owned composition.
3. **Reminder canonical lease is not wired.** The current worker uses legacy due-query/advance functions; ReminderQueueRepository's lease/authorization protocol is not shown in that worker.
4. **AI settlement/deletion order is a concrete review priority.** The opposite row-lock order must be resolved before PostgreSQL production use of these paths.
5. **Account deletion must participate in payment serialization.** It currently updates subscription state without the payment mutex used by activation/cancellation.
6. **Task/generation lifecycle is still a design gate.** Separate protocols and unresolved G34 decisions prevent a proven cross-domain order.
7. **No runtime concurrency claim is made.** No PostgreSQL two-session test, deadlock reproduction, or SQLite stress test was run.

## 10. Required next proof package

The next source/static step should:
- inspect every additional writer of `ai_requests`, `ai_usage`, `subscriptions`, `payment_user_locks`, `task_reminders`, and `action_tasks`;
- include admin reconciliation and cleanup jobs, not just user-facing paths;
- map all PostgreSQL `FOR UPDATE`, advisory locks, DELETE/UPDATE statements and transaction boundaries;
- verify whether the AI settlement/deletion cycle can be reproduced with two sessions using disposable test data, only after explicit test permission;
- specify the owner-approved lock order and deletion policy before editing code;
- trace the actual runtime wiring of the new manager and capability adapters;
- keep all unproven generation/task edges explicitly hypothetical until concrete adapters and lifecycle decisions exist.

## 11. Disposition

G288 completes the source-to-edge traceability for the five G287 scenarios at the currently inspected call sites and corrects unsupported cycle claims.

It does **not** close WP01-D, prove deadlock freedom, or authorize code/tests/schema/DB/provider/production work.

Recommended next documentation-only step: G289, a complete AI/payment/reminder writer inventory and lock-order reconciliation, including admin/reconciliation/cleanup paths and any indirect callers. Source and test changes still require separate exact owner permission.
