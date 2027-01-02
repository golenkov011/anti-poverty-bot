# G295 — WP01-D: матрица соответствия исходников единому междоменному контракту

Дата: 2026-12-24  
Репозиторий: golenkov011/anti-poverty-bot  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Исходный HEAD: 69b124a7c696c72f55dafef8cd2d32e8189cd476 (G294)  
Тип работы: только чтение исходников, статическая трассировка и документация. Код и тесты не изменялись.

## 0. Краткий вывод

G295 привязывает целевой контракт G294 к конкретным модулям, функциям и SQL/dispatch boundaries. Текущая реализация остаётся legacy-first и **не соответствует целевой междоменной композиции**.

Главные результаты:

1. TransactionManager реализован как узкий backend-neutral foundation, но его application wiring в main.py, bot.py, commercial.py и commercial_storage.py не найдено. В текущем runtime handlers по-прежнему вызывают legacy storage functions напрямую.
2. Payment lock payment_user_locks приобретается несколькими функциями commercial_storage.py; дополнительно ExternalOperationCoordinator._lock_scope() самостоятельно вызывает uow.lock_payment_scope(). Это прямой конфликт с утверждённым единоличным владельцем P — PaymentTransactionCapability.
3. Caller-owned методы ExternalOperationCoordinator (prepare_in, claim_in, mark_running_in, finish_in, expire_*_in, reconcile_in) вызывают _lock_scope(). Следовательно, они не lock-neutral. Standalone wrappers дополнительно открывают собственный repository UoW.
4. AI уже имеет legacy reserve/settlement/reconciliation ledger, но операции не включены в общий TM/F/ExternalOperation boundary. Источники подтверждают порядок Rq→Ac→U в reconciliation и Ac→U→Rq в privacy revoke/account deletion — условный wait-for cycle остаётся кандидатом, не воспроизведённым deadlock.
5. Reminder worker по-прежнему использует stale due-list → recheck → Telegram send → advance. Нет атомарного fence + ExternalOperation invocation marker. set_reminders(False) — UPSERT, который может восстановить удалённую settings row после stale worker path.
6. reminder_repository.py содержит самостоятельный ReminderLease, что конфликтует с утверждённым правилом: ExternalOperation — единственный владелец provider-effect lease. Этот протокол не найден в live worker wiring; его нужно согласовать с G294 до реализации.
7. generation_repository.py задаёт Generation UoW/CAS протокол, но текущие task handlers и commercial_storage.py продолжают работать через legacy action_tasks/task_reminders; production integration GenerationRepository не обнаружена в просмотренном call chain.
8. Account close и privacy revoke не используют общий AuthorizationFence; account deletion не приобретает P, а Telegram subscription cancellation выполняется отдельно до локального удаления.

Ни один вывод не является runtime concurrency proof. Статический анализ не доказывает, что условная гонка воспроизводится в текущем production backend.

## 1. Точность снимка и метод

### 1.1 Git baseline

Подтверждённый HEAD ветки на момент анализа: 69b124a7c696c72f55dafef8cd2d32e8189cd476.

Git compare от G290 commit 82206ccdc03502429e82747b5f6f60cfab291a2b до G294 HEAD показал ровно четыре добавленных документа: G291, G292, G293, G294. Изменений tracked source files в этом диапазоне нет. Это подтверждает, что G290 source baseline не устарел относительно G294 из-за новых source commits.

### 1.2 Проверенные source fingerprints

| Файл | Текущий blob SHA | Назначение в аудите |
|---|---|---|
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17 | payment/AI/reminder/task/privacy SQL writers |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | payment, AI, reminder handlers/workers |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | privacy revoke/account close/diagnostic handlers |
| storage.py | c09a051b452123071991cea517d53b124185d91b | profile/progress storage and legacy delete helper |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | runtime composition and worker startup |
| app/polling.py | 7d5a01fedcbc110ea265987812608f8cdf103ac7 | polling middleware; no domain transaction composition |
| external_operation.py | d7afd92a65e29467398a275a87151cdcceb94f18 | pure ExternalOperation model |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 | lock ownership and coordinator wrappers |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 | repository/UoW Protocol |
| transaction_manager.py | 3eac899ac1f0e13f55b5da2c40f6efed86cbd608 | current TransactionManager composition |
| transaction_uow.py | 2e25c4a1aaa11def71d05e7a495d00e92ca548e1 | purpose and capability Protocols |
| sqlite_transaction_session.py | 356e84320c5a4256ce08023ee4183aed82ed3e31 | single-connection SQLite session adapter |
| user_authorization_fence.py | c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a | pure fence model |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | reminder occurrence/lease Protocol |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc | Generation UoW/CAS Protocol |

Method: exact branch reads, line/function inventory, focused source excerpts, and Git compare. No code execution, SQL execution, tests, compile, lint or runtime instrumentation.

### 1.3 Status vocabulary

- **BYPASS** — current live path visibly does not pass through the required capability/boundary.
- **CONFLICT** — current implementation performs an action prohibited by the approved ownership contract.
- **PARTIAL** — a local property exists, but the complete approved cross-domain invariant is not satisfied.
- **PROTOCOL ONLY** — type/interface exists, but live runtime integration was not found in inspected source paths.
- **OPEN** — static source does not establish the necessary guarantee; additional source/adapter/runtime proof is required.
- **LEGACY** — compatibility/older API remains present; active reachability must be closed before removal.

## 2. Source-to-contract matrix

### 2.1 Shared TransactionManager and physical transaction

| Source location | Current observed behavior | G294 target | Status |
|---|---|---|---|
| transaction_manager.py:50-102 | DefaultTransactionManager creates one session, begins once, builds a capability set, commits/rolls back once, closes once | One manager owns one physical UoW | PARTIAL — manager lifecycle foundation exists |
| transaction_manager.py:104-128 | Only payment_unit_of_work(); exposes fence, payment, payment ExternalOperation capabilities | Purpose-specific shared compositions for all domains | PARTIAL — payment-only composition |
| transaction_manager.py:130-143 | Separate read-only readiness composition | Readiness remains read-only | ALIGNED for readiness surface |
| transaction_uow.py:38-76 | PREPARE/CLAIM/FINALIZE/RECONCILE/READINESS purposes and payment/fence validation | Explicit purpose capability restrictions | PARTIAL — no AI/reminder/task/close purpose |
| transaction_uow.py:80-160 | Payment lock and payment ExternalOperation Protocol; narrow payment operation surface | P single owner; E methods lock-neutral | PARTIAL — interface only; caller behavior not yet conformant |
| transaction_uow.py:162-207 | AuthorizationFence Protocol and FencedPaymentComposedUnitOfWork | Fence first in a common composition | PROTOCOL ONLY outside payment composition |
| sqlite_transaction_session.py:43-153 | One private SQLite connection; one capability builder; payment or readiness capabilities | One physical session for each composition | PARTIAL — builder is injected; application adapter wiring not located |
| main.py:10-18, 30-58 | Imports storage/commercial modules, calls init_db() and init_commercial_db(), starts polling and reminder worker | Application handlers/workers use common TM | BYPASS — no TM construction/injection in startup |
| bot.py, commercial.py, commercial_storage.py | Runtime handler/storage source does not reference DefaultTransactionManager | Domain writers enter through purpose-bound compositions | BYPASS |

**Finding TM-01:** the transaction/session foundation is not equivalent to application adoption. The current bot's business functions still create storage transactions through get_db() independently. No proof exists that the new manager owns those business transactions.

**Finding TM-02:** the backend capability builder is injected into SQLiteTransactionSessionFactory; the inspected tracked source tree does not show a production builder connecting all current domain repositories to the same connection. Test fakes are not production integration evidence.

### 2.2 AuthorizationFence

| Source location | Current observed behavior | G294 target | Status |
|---|---|---|---|
| user_authorization_fence.py:26-156 | Immutable fence reason/record/snapshot/transition model | One durable per-user monotonic fence | PARTIAL — pure model |
| transaction_uow.py:162-185 | Capability Protocol locks existing row, fails closed if absent, expected-version transition | Fence and invocation marker share UoW | PROTOCOL ONLY |
| commercial.py:3486-3590 | AI handler reads privacy/AI consent, subscription and profile before reservation | Fence + consent + entitlement + reservation + E marker atomically | BYPASS |
| bot.py:552-579 | Privacy revoke calls revoke_privacy_consent() directly | Fence transition blocks new dispatch before cleanup | BYPASS |
| commercial.py:3480-3482 | AI revoke deletes consent through direct storage call | AI revoke fence/version must precede cleanup | BYPASS |
| bot.py:706-748 | Account deletion calls provider cancellation, then direct delete function | Fence-first close, payment precedence, then category deletion | BYPASS |

No inspected live handler or worker invokes the AuthorizationFence capability. The Protocol and pure model do not establish durable fence persistence or caller coverage.

### 2.3 Payment lock P and payment writers

Payment lock table is created in commercial_storage.py:39. The current lock acquisition pattern is repeated as SQL: insert into payment_user_locks, then select the user row (with FOR UPDATE on PostgreSQL).

| Source location | Writer / operation | P behavior | Status against O282-02 |
|---|---|---|---|
| commercial_storage.py:345-395 | create_payment_intent | Directly inserts/locks P | LEGACY — not PaymentTransactionCapability |
| commercial_storage.py:419-~490 | claim_payment_intent_for_checkout | Directly inserts/locks P | LEGACY |
| commercial_storage.py:517-~730 | activate_subscription | Directly inserts/locks P | LEGACY |
| commercial_storage.py:733-~847 | record_confirmed_payment_for_review | Directly inserts/locks P | LEGACY |
| commercial_storage.py:1069-~1270 | recover_confirmed_first_payment | Reads confirmation before P; then acquires P and re-reads confirmation FOR UPDATE | PARTIAL — lock exists; acquisition/read sequence must be reconciled with all writers |
| commercial_storage.py:1528-1588 | mark_telegram_payment_event_processed | Reads event, then acquires P, re-reads event and verifies exact entitlement | PARTIAL — lock exists, legacy UoW |
| commercial_storage.py:3484-3529 | mark_subscription_cancelled | Directly acquires P | LEGACY |
| commercial_storage.py:3532-~3590 | sync_subscription_auto_renew | Directly acquires P | LEGACY |
| commercial_storage.py:3616-3651 | mark_payment_refund_pending | Reads payment, then acquires P and re-reads status | PARTIAL — legacy UoW |
| commercial_storage.py:3654-~3710 | mark_payment_refunded | Reads payment, then acquires P and re-reads status | PARTIAL — legacy UoW |
| commercial_storage.py:3911-~4030 | recover_confirmed_renewal_payment | Directly acquires P | LEGACY |
| commercial_storage.py:4069-~4110 | record_orphan_star_payment_for_refund | Directly acquires P | LEGACY |
| commercial_storage.py:4114-~4173 | reconcile_payment_event_as_processed | Directly acquires P | LEGACY |
| external_operation_coordinator.py:97-124 | _lock_scope() for PAYMENT | Calls uow.lock_payment_scope(user_id) | CONFLICT — coordinator also owns P acquisition |

The list is a bounded function inventory from the current source, not a proof that every dynamic/indirect writer has been found. The payment code has a real per-user serialization primitive, but ownership is distributed between storage functions and ExternalOperationCoordinator. This is not the approved single-owner model.

**Finding PAY-01:** PaymentTransactionCapability exists as a Protocol, while legacy functions still issue their own P SQL. A migration must not simply add another P acquisition around these functions; that would create nested/duplicate locking. The old SQL lock must be moved behind the sole capability owner or explicitly made caller-owned/lock-neutral.

**Finding PAY-02:** delete_account_data() updates subscriptions but does not acquire P. It deletes payment intents/recovery confirmation rows without the shared payment boundary. Payment/delete serialization remains unclosed.

**Finding PAY-03:** prepare_payment_recovery_confirmation() and claim_payment_recovery_confirmation() operate on recovery confirmations before the final recover function acquires P. The confirmation lifecycle must be mapped into the same precedence model; P alone does not automatically protect the earlier preparation/claim stages.

### 2.4 ExternalOperation ownership and callsites

| Source location | Current observed behavior | Target | Status |
|---|---|---|---|
| external_operation_coordinator.py:97-126 | _lock_scope() acquires product context or payment lock depending on operation domain | Domain lock acquired only by its designated capability; E coordinator is lock-neutral | CONFLICT |
| external_operation_coordinator.py:161-230 | Caller-owned register_identity_aliases_in and prepare_in invoke _lock_scope() | Caller-owned E methods must not acquire domain locks | CONFLICT |
| external_operation_coordinator.py:248-284 | claim_in invokes _lock_scope() | Same | CONFLICT |
| external_operation_coordinator.py:302-333 | mark_running_in invokes _lock_scope() | Same | CONFLICT |
| external_operation_coordinator.py:352-384 | finish_in invokes _lock_scope() | Same | CONFLICT |
| external_operation_coordinator.py:404-468 | expire_claimed_in / expire_running_in invoke _lock_scope() | Same | CONFLICT |
| external_operation_coordinator.py:490-520 | reconcile_in invokes _lock_scope() | Same | CONFLICT |
| external_operation_coordinator.py:232-246, 286-300, 335-350, 386-402, 470-488, 522-537 | Standalone methods open repository.unit_of_work(write=True) and then call *_in | Standalone wrapper may own its own UoW only outside caller-owned composition | PARTIAL — dual API is present; call graph must prohibit wrapper use inside composition |
| external_operation_repository.py:153-324 | Protocol definitions, not an identified production DB adapter | E persists in same physical transaction as domain + fence | PROTOCOL ONLY |
| external_operation.py | Pure state/identity model | Shared durable E persistence | PARTIAL — model only |

G285's runtime scan found no direct ExternalOperationCoordinator references in bot.py, commercial.py, commercial_storage.py, main.py or app/polling.py. The current user-facing workflows therefore have no identified coordinator integration path in those runtime modules.

**Finding E-01:** the coordinator's caller-owned methods are not lock-neutral today. O282-02 requires a separate owner-boundary change; it is not safe to treat the current *_in suffix as proof of lock neutrality.

**Finding E-02:** standalone wrappers are valid only as an explicitly isolated API. They must not be used by a caller that already owns a composed TM transaction. No live application callsites were found in the inspected runtime modules, but the concrete repository/adapter and all test/maintenance callers still require full inventory.

### 2.5 AI request, quota, budget, settlement and reconciliation

| Source location | Current observed behavior | G294 target | Status |
|---|---|---|---|
| commercial.py:3486-3589 | Checks privacy consent, subscription and AI consent in separate reads; then loads profile, estimates reserve and calls begin function | Fence/consent/entitlement/reserve/request/E marker in one UoW | BYPASS |
| commercial_storage.py:2848-2908 | begin_ai_request reserves user request count and estimated cost; PostgreSQL period advisory lock or SQLite BEGIN IMMEDIATE; writes ai_usage then ai_requests | Atomic quota/budget/request reservation plus F and E marker | PARTIAL — local reserve is atomic, cross-domain fence/E absent |
| commercial.py:3590-3619 | AI provider call occurs after reserve commit | Provider I/O outside transaction | ALIGNED in broad sequencing; no E RUNNING marker |
| commercial_storage.py:2911-2973 | _finish_ai_request locks Rq then updates U; terminal update is guarded | Evidence-based settlement under canonical order | PARTIAL — Rq→U and legacy transaction |
| commercial_storage.py:3033-3083 | prepare_ai_request_reconciliation locks Rq before writing/updating Ac | One canonical AI resource order | PARTIAL |
| commercial_storage.py:3086-3113 | claim_ai_request_reconciliation changes Ac state in its own transaction | Same canonical AI lifecycle | PARTIAL — Ac transition is isolated from request/usage composition |
| commercial_storage.py:3116-3205 | reconcile_ai_request locks Rq, then Ac, then U | Deterministic common Rq/Ac/U/B order across all writers | CONFLICT with opposite deletion order |
| commercial_storage.py:2811-2815 | revoke_ai_consent deletes AI consent in its own transaction | Fence/version first, then prevent new provider effects | BYPASS |
| commercial_storage.py:3432-3456 | Privacy revoke deletes Ac first, then U and Rq in one transaction | Same canonical AI lock order and category retention | CONFLICT — Ac→U→Rq vs reconciliation Rq→Ac→U |
| commercial_storage.py:3459-3482 | Account deletion repeats Ac-first deletion, deletes U/Rq and updates subscription without P | Fence + P precedence + in-flight E reconciliation + category deletion | CONFLICT |
| commercial_storage.py:3259-3302 | Legacy settle_ai_request, consume_ai_quota APIs remain | All writers share one accounting owner | LEGACY — active reachability not established here |

**Finding AI-01 (conditional cycle):** PostgreSQL reconciliation row locks in reconcile_ai_request are acquired Rq → Ac → U. Privacy revoke/account deletion delete Ac → U → Rq. If the corresponding rows overlap and transactions interleave, a wait-for cycle is possible. This is a source-supported candidate, not a reproduced deadlock. SQLite's BEGIN IMMEDIATE serializes writers differently and does not prove PostgreSQL safety.

**Finding AI-02:** the provider consent/entitlement checks in ask_ai are not atomic with the reserve and external invocation. A revoke can commit after the handler's consent check but before provider invocation. No UserAuthorizationFence or ExternalOperation marker is present in this path.

**Finding AI-03:** begin_ai_request has a period-level advisory lock for global aggregate accounting; this is a different lock resource from request, reconciliation confirmation and per-user usage rows. Its position relative to Rq/Ac/U must be explicitly specified and proved. The G294 candidate order cannot be completed without B.

**Finding AI-04:** current implementation has an AI global budget env check and aggregate reserve, but no owner-approved numeric values are recorded in G293. Existing defaults/values must not be promoted as final policy without owner approval.

### 2.6 Reminder dispatch, opt-in and occurrence lease

| Source location | Current observed behavior | G294 target | Status |
|---|---|---|---|
| commercial_storage.py:2676-2693 | set_reminders INSERT ... ON CONFLICT upserts a row even when disabling | Disable-if-present must not resurrect deleted settings | CONFLICT |
| commercial_storage.py:2696-2705 | get_due_reminders snapshots due user IDs in a separate read | Stale list must be revalidated in atomic dispatch UoW | PARTIAL |
| commercial_storage.py:2708-2719 | is_reminder_due performs another independent read | Recheck is not atomic with marker/send | PARTIAL |
| commercial_storage.py:2721-2738 | advance_reminder updates after Telegram send in a new transaction | E marker before send; outcome-based finalize/UNKNOWN | BYPASS |
| commercial_storage.py:2740-2790 | Task reminder due query joins task and user settings; separate read/advance functions | Fence + task/schedule revision + occurrence + E marker in one UoW | PARTIAL |
| commercial.py:3635-3710 | Worker checks consent/subscription/due, sends Telegram, then advances schedule; errors after attempted send also advance | Durable marker, E lease, UNKNOWN on ambiguous outcome | BYPASS |
| commercial_storage.py:3432-3456 | Privacy revoke deletes user_reminders and task_reminders | Fence prevents new dispatch; deletion cannot be undone by stale worker | BYPASS |
| commercial_storage.py:2586-2596 | Settings helper UPSERTs user_reminders | Distinguish update-if-present from create/enable | CONFLICT |
| reminder_repository.py:29-184 | Defines ReminderOccurrence, ReminderLease, authorization and delivery Protocols | Occurrence is schedule identity; E alone owns provider-effect lease | PROTOCOL CONFLICT — ReminderLease duplicates lease authority unless explicitly reduced to an E reference |

**Finding REM-01:** daily and task reminder workers are single-process loops, but single-process scheduling is not a durable authorization boundary. handle_as_tasks=False in polling does not make the separate reminder worker transactionally atomic with privacy/entitlement changes.

**Finding REM-02:** for the user-level reminder, if a stale worker has fetched the user ID, privacy revoke deletes the settings row, and the worker then observes missing consent and calls set_reminders(user_id, False), the UPSERT can recreate the deleted row. This is a concrete source-level resurrection path; whether it interleaves in a given run is runtime timing-dependent.

**Finding REM-03:** task reminders also use a stale list and independent recheck. Task completion/rescheduling changes task/reminder rows without a shared dispatch marker. A successful Telegram send followed by an exception has no durable UNKNOWN record.

**Finding REM-04:** the ReminderRepository Protocol's own lease types are currently not wired into the live worker and conflict with the approved single ExternalOperation lease owner. Do not implement both lease systems.

### 2.7 Task and Generation lifecycle

| Source location | Current observed behavior | G294 target | Status |
|---|---|---|---|
| commercial_storage.py:87-105 | action_tasks, task_schedule_events, action_plan_revisions tables; action_tasks definition has no row_version field in the shown schema | Task/generation revision and lifecycle CAS | PARTIAL / LEGACY |
| commercial_storage.py:1821-2035 | Diagnostic finalization writes financial snapshot and action plan/tasks through legacy storage transaction | Same TM transaction if one business operation spans domains | OPEN — requires full line-by-line writer proof |
| commercial_storage.py:2078-2150 | Plan task add/replacement paths write tasks and reminder rows | Task lifecycle and schedule identity updated atomically | PARTIAL — local transaction, not common TM/F/E |
| commercial_storage.py:2161-2177 | complete_task conditional UPDATE open→done, disables task reminder | CAS-like status guard exists | PARTIAL — no common row_version/fence/dispatch serialization |
| commercial_storage.py:2265-2305 | reschedule_task compares old due_at then updates; inserts schedule event and UPSERTs task reminder | Explicit expected revision/CAS, no resurrection | PARTIAL — due_at optimistic predicate only; reminder UPSERT remains |
| generation_repository.py:24-175 | GenerationRecord has row_version; UoW Protocol defines lock_generation and compare_and_set_state | G34 canonical state graph + revision CAS | PROTOCOL ONLY |
| commercial.py:2859-3243 | Plan display, carry-forward, completion and reschedule handlers call legacy storage functions | Runtime callers use Generation/Task purpose composition | BYPASS |
| main.py:10-58 | Imports no GenerationRepository adapter or generation composition | Production composition wiring | BYPASS |

**Finding TASK-01:** existing optimistic checks on task status or old due_at are useful local guards, but are not the approved generation/task revision contract. A plan revision table is not automatically equivalent to a per-row monotonic revision CAS.

**Finding TASK-02:** GenerationRepository is a protocol foundation; no concrete application adapter and no current handler injection were identified in the inspected runtime chain. G34 lifecycle approval must not be interpreted as runtime adoption.

### 2.8 Account close, privacy revoke and category deletion

| Source location | Current observed behavior | G294 target | Status |
|---|---|---|---|
| bot.py:552-579 | User confirms privacy revoke; direct call to revoke_privacy_consent; then reports product/AI data deleted and payment ledger retained | Fence transition first, then category-specific deletion with E/payment reconciliation | BYPASS |
| commercial_storage.py:3432-3456 | Deletes consent/profile/diagnostic/tasks/reminders/AI/intent/recovery data in one legacy UoW; no P or F | Common close/revoke precedence | BYPASS |
| bot.py:706-735 | Account delete reads subscription; calls Telegram cancellation; then delete_account_data | Fence-first, P precedence, E operation marker and reconciliation | BYPASS |
| commercial_storage.py:3459-3482 | Account deletion deletes product/AI/payment intent data, marks subscription cancelled, retains payment ledger; no P | P shared with payment, preserve confirmed payments, category retention | CONFLICT |
| commercial_storage.py:2811-2815 | AI consent revoke deletes one consent row only | AI fence/version blocks in-flight/new AI operations | BYPASS |
| storage.py:521-534 | Legacy delete_user deletes only diagnostic progress and profile | Explicitly prohibit use as full account deletion | LEGACY — docstring warns callers |

**Finding CLOSE-01:** current user-facing account deletion has a provider-side cancellation before local deletion and no durable common workflow marker in the inspected handler. If Telegram confirms cancellation but local synchronization/deletion fails, the handler reports a partial outcome; this is not the G294 saga/evidence contract.

**Finding CLOSE-02:** privacy revoke deletes AI reconciliation metadata before the corresponding AI request rows. This preserves referential cleanup order but creates the lock-order inversion identified in AI-01. The fix is not to reorder only one function; every AI writer must use one proven order.

## 3. Source-to-invariant closure register

| G290 invariant | Current source evidence | Closure status |
|---|---|---|
| I-01 One authorization fence | Pure model + Protocol; no runtime handler/worker wiring | OPEN / BYPASS |
| I-02 One lock owner | P SQL in multiple storage functions and coordinator _lock_scope | CONFLICT |
| I-03 One physical transaction | TM lifecycle exists, but legacy storage calls remain outside it; adapter builder injection not wired | PARTIAL / BYPASS |
| I-04 Canonical provider lease | ExternalOperation model/coordinator/protocol exists; no live bot callsites found; reminder has separate lease Protocol | CONFLICT / PROTOCOL ONLY |
| I-05 AI quota/order | Local reserve and settlement exist; Rq/Ac/U order conflicts with delete; no F/E composition | CONFLICT |
| I-06 Payment close precedence | Payment writers lock P; delete/revoke do not join same P/F composition | OPEN / CONFLICT |
| I-07 No reminder resurrection | set_reminders(False) UPSERT and stale worker path | CONFLICT |
| I-08 Task/generation lifecycle | Legacy task rows and optimistic predicates; Generation CAS Protocol not wired | PARTIAL / BYPASS |
| I-09 Uncertain external result | AI preserves reserve on provider exception; refund has manual history reconciliation; reminder lacks durable UNKNOWN; no shared E workflow | PARTIAL |
| I-10 Privacy/retention | Category deletion exists in code, but no legal retention values/holds and AI reconciliation rows are deleted during revoke | OPEN |

## 4. Concrete dependency and remediation order

This is a documentation dependency order, not implementation authorization.

### S0 — Source closure (still open)
- [ ] Re-run a complete writer/caller inventory at the exact source base before implementation.
- [ ] Enumerate all callers of each payment lock function and all direct SQL writers to payment_user_locks.
- [ ] Enumerate all callers of legacy AI APIs: begin_ai_request, settle_ai_request_by_id, fail_ai_request_by_id, prepare_ai_request_reconciliation, claim_ai_request_reconciliation, reconcile_ai_request, settle_ai_request, consume_ai_quota.
- [ ] Enumerate all reminder setting/task writers, including carry-forward, plan replacement, disable, deletion and cleanup.
- [ ] Enumerate all ExternalOperationCoordinator callers including tests, admin/maintenance scripts and adapters.
- [ ] Prove no other runtime entrypoints or worker processes exist outside the scanned main process.

### S1 — Capability ownership closure
- [ ] Decide exact caller-owned/standalone boundary for ExternalOperationCoordinator; make every *_in path lock-neutral.
- [ ] Route all P acquisition through PaymentTransactionCapability; remove duplicate ownership from coordinator and legacy wrappers.
- [ ] Decide how account close/privacy revoke participate in P and F without nested UoWs.
- [ ] Resolve ReminderLease Protocol: remove duplicate provider lease authority or redefine it as a typed reference to ExternalOperation lease, consistent with O282-04.
- [ ] Define AI accounting composition including Rq/Ac/U/B and every writer.
- [ ] Define Task/Generation composition and how existing task rows map to canonical G34 states/revisions.

### S2 — Evidence closure
- [ ] Confirm Telegram Stars refund/recurring semantics with authoritative provider evidence.
- [ ] Confirm legal retention/deletion categories and exact periods.
- [ ] Approve numerical AI quotas and global spend cap.
- [ ] Confirm HMAC key ownership/rotation and backup RPO/RTO/region.
- [ ] Confirm isolated disposable PostgreSQL test database.

### S3 — Transaction and concurrency proof
- [ ] Map every logical lock to exact physical row/advisory/index lock.
- [ ] Construct complete wait-for graph including AI reserve/settle/reconcile/delete, payment/recovery/refund/close, reminders/task changes, Generation lifecycle.
- [ ] Prove all capabilities in each purpose composition share one physical session and commit.
- [ ] Demonstrate F-first and marker ordering under two competing sessions.
- [ ] Prove payment close precedence and preserve confirmed payment.
- [ ] Prove reminder stale-list/delete/disable cannot resurrect settings or send after close.
- [ ] Prove no duplicate E lease and no blind retry after UNKNOWN.
- [ ] Prove SQLite/PostgreSQL behavior or document deliberate backend-specific semantics.

### S4–S7
Remain governed by G291: schema/migration design; bounded implementation; separately approved tests/verification; rollout. G295 does not enter these stages.

## 5. Acceptance proof mapping (not executed)

| Proof ID | Source gap | Required future proof |
|---|---|---|
| G295-TM-01 | TM not wired into handlers | One real application composition uses one physical connection/session across all included repositories |
| G295-PAY-01 | P acquired by legacy functions and coordinator | Instrumented lock owner proves exactly one P acquisition per payment workflow |
| G295-PAY-02 | close/delete bypasses P | Concurrent payment vs close/delete, both winner orders, no lost confirmed payment |
| G295-E-01 | *_in methods acquire locks | Caller-owned E methods cause zero domain lock acquisition and zero nested UoW |
| G295-AI-01 | Rq→Ac→U vs Ac→U→Rq | Two-session concurrency test covering reconcile vs revoke/delete, no cycle |
| G295-AI-02 | consent checks separate from reserve/call | Revoke-vs-marker race: revoke wins => no provider call; marker wins => retained in-flight UNKNOWN/reconcile |
| G295-REM-01 | stale due list and UPSERT resurrection | Revoke/delete vs worker stale list; no row resurrection and no post-fence send |
| G295-REM-02 | no durable send marker | Provider timeout after acceptance => UNKNOWN, no automatic duplicate |
| G295-TASK-01 | legacy due_at/status checks | Task/G34 expected revision CAS against completion/reschedule/generation close |
| G295-CLOSE-01 | provider cancellation before local close | External cancellation UNKNOWN/reconciliation; local close is fenced and resumable |

No test was authored or run as part of G295. The proof IDs are specifications only.

## 6. Risk classification

### Critical architectural blockers
- Payment P has multiple owners, directly conflicting with O282-02.
- ExternalOperation *_in methods acquire domain locks, conflicting with O282 caller-owned lock-neutrality.
- Current live handlers/workers are not wired to TransactionManager, UserAuthorizationFence or ExternalOperation.
- Account close/privacy revoke bypass F and payment close precedence.
- AI Rq/Ac/U lock order differs between reconciliation and deletion.
- Reminder worker has no durable provider invocation marker and can resurrect deleted settings through UPSERT.

### High-severity integration gaps
- ReminderLease Protocol introduces a second lease concept contrary to approved single E lease authority.
- Generation/Task CAS protocol is not connected to current action task writers.
- Current production repository/adapter wiring for shared TM and ExternalOperation is not established by the inspected tracked source.
- Legacy AI quota/settlement APIs remain present and need caller reachability classification.

### Evidence and operational blockers
- Numeric AI quotas and monthly spend cap not approved.
- Provider refund/recurring semantics require official confirmation.
- Legal retention and jurisdiction details remain open.
- HMAC key owner/rotation and backup RPO/RTO/region remain open.
- Isolated PostgreSQL test DB not yet evidenced.

## 7. WP01-D status

**WP01-D remains OPEN.** G295 materially improves source-to-contract traceability but does not prove lock-order safety, runtime wiring, physical transaction composition or external-effect correctness.

No code, tests, schema, database, provider, Telegram, Actions, production, deployment, merge or PR workflow changes were made or authorized.

## 8. Permission boundary and next step

This document is documentation-only. Any source implementation, test authoring/execution, compilation, SQL/schema/migration, Neon/database, provider API, Telegram, production, deployment, merge or PR workflow activity requires a separate explicit and narrowly scoped owner approval.

Recommended next documentation-only deliverable: G296, an exact bounded implementation dependency packet split into independent work packages (TM application wiring, payment lock ownership, AI accounting/fence, reminder dispatch/E, task-generation lifecycle, close/revoke), with per-file change candidates, prerequisites, rollback boundaries and approval requests. Do not begin implementation until the corresponding package is explicitly approved.
