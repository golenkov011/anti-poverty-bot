# G12 — full callsite and generation-context propagation map

Дата source audit: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`

## 1. Scope and source snapshot

Повторно прочитаны исходники и сопоставлены прямые импорты storage API, их вызовы, handler registrations и startup/worker wiring.

| Файл | Blob SHA | Роль |
|---|---|---|
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | базовый профиль и незавершённая диагностика |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | планы, задачи, напоминания, AI, consent, платежи и paid data |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | базовые команды, диагностика, privacy/delete |
| `commercial.py` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` | платные сценарии, платежи, AI и reminder worker |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | startup, routers и фоновые задачи |
| `diagnostic.py` | `ef6a4bb445071929401a2eb362296aa13a3c258c` | чистые расчёты диагностики |

В трёх вызывающих модулях найдено 157 прямых вызовов импортированных storage API: 20 в `bot.py`, 135 в `commercial.py`, 2 в `main.py`. Это число найденных call expressions, а не число уникальных функций, операций или всех транзитивных обращений. В storage-модулях ранее учтено 119 module-level функций (G10/G11). Эти два знаменателя нельзя складывать: один отражает объявления, другой — callsites.

## 2. Caller-to-storage map

### 2.1. Базовая диагностика и профиль — PRODUCT

**Callers:** `bot.py`:
- `persist_progress` (внутренний helper, строка 364) → `save_progress`;
- `start_diag` и восстановление прогресса (строки 802–830) → `get_progress`, `get_user`;
- шаги `p_income` … `p_stability` (строки 936–1070) проходят через общий `process_number` / `persist_progress`;
- завершение диагностики (строки 1091–1111) → `get_subscription`, `finalize_diagnostic`, `get_financial_snapshots`;
- `cmd_last_result` / `cmd_financial_history` (строки 594–641) → `get_user`, `list_tasks`, `get_financial_snapshots`.

**Storage:** `storage.py`: `get_user`, `save_user`, `save_progress`, `get_progress`, `complete_diagnostic`, `delete_progress`, `delete_user`.  
**Storage:** `commercial_storage.py`: `finalize_diagnostic`, `record_financial_snapshot`, `get_financial_snapshots`, `list_tasks` и связанные task APIs.

**Требуемая propagation:** immutable `UserDataContext` создаётся один раз при старте нового диагностического сценария или восстановлении только после проверки сохранённого scenario binding. Один и тот же ctx передаётся через все 10 FSM шагов, progress persistence и finalization. `finalize_diagnostic` обязан атомарно fenced-write профиля, snapshot, плана и задач по exact generation. Нельзя после ожидания lock получить «текущее поколение» повторно и продолжить старый сценарий.

### 2.2. Privacy, revoke и account deletion — CONSENT_EVIDENCE + PRODUCT

**Callers:** `cmd_privacy`, `cmd_accept_privacy`, `confirm_privacy_revoke`, `cmd_delete_me`, `confirm_delete_me` в `bot.py` (строки 498–735), а также проверки согласия в базовых и платных handlers.

**Storage calls:** `has_privacy_consent`, `accept_privacy_consent`, `revoke_privacy_consent`, `delete_account_data`; при удалении также subscription lookup/cancel и продуктовая очистка.

**Требуемая propagation:** согласие должно быть доказуемым событием, а не только mutable projection. Revoke/delete — отдельная close saga: взять user mutex, зафиксировать durable close intent, перевести exact generation в CLOSING, запретить новые writes/claims, разрешить in-flight операции по утверждённой policy, записать deletion-ledger receipt, очистить только данные закрываемого generation и подтвердить postconditions. Старые FSM contexts и worker envelopes после закрытия должны fail closed. Новый generation создаётся только после нового явного согласия.

**Особая граница:** платежные entitlement/refund/retention данные не следует автоматически удалять как PRODUCT data. Для PAYMENT требуется отдельная утверждённая retention/deletion policy; существующие payment locks остаются отдельным bounded context.

### 2.3. Платные расходы, долги и накопления — PRODUCT

**Callers:** `commercial.py`:
- расходы: `start_expense_analysis`, `collect_expense_category`, `finish_expense_analysis`, `view_expense_analysis`, `delete_saved_expense_analysis` (примерно строки 2257–2416);
- накопления: `start_savings_plan`, `collect_savings_*`, `finish_savings_plan` (2449–2524);
- долги: `start_debt_plan`, `collect_debt_*`, `finish_debt_plan` (2599–2735).

**Storage calls:** `save_expense_breakdown`, `get_expense_breakdown`, `delete_expense_breakdown`, cleanup истёкших отчётов; `get_subscription`, `has_privacy_consent`. Debt/savings сценарии сейчас держат черновики в FSM MemoryStorage и не сохраняют их в БД.

**Требуемая propagation:** generation ctx фиксируется на старте каждого FSM wizard и сохраняется в FSM data вместе с идентификатором сценария; каждый шаг проверяет тот же exact ctx в storage fence, а не только повторно проверяет consent по user_id. Для expense completed report принадлежит composite owner (user_id, generation_id). Для debt/savings даже временные FSM данные не должны продолжаться после revoke/re-consent или рестарта с другим поколением. Любой write/delete должен включать generation key.

### 2.4. Планы, задачи, календарь и прогресс — PRODUCT

**Callers:** `show_plan`, `show_plan_calendar`, `show_plan_history`, archive/carry-forward/history handlers, `mark_task_done`, `reschedule_plan_task`, `show_progress` в `commercial.py` (2824–3312).

**Storage calls:** `add_plan_tasks`, `list_tasks`, `complete_task`, `rebalance_overdue_tasks`, `reschedule_task`, `get_repeatedly_rescheduled_tasks`, `get_task_schedule_history`, `get_plan_adherence`, `task_progress`, `get_plan_calendar`, `get_plan_history`, `get_archived_open_tasks`, `carry_forward_archived_task`.

**Требуемая propagation:** все task IDs и plan revisions должны быть generation-owned. Все read/write/list/archive/carry-forward/rebalance запросы принимают ctx и фильтруют по composite ownership. Нельзя переносить задачу из закрытого поколения в новое; перенос внутри того же поколения — отдельная продуктовая операция. `finalize_diagnostic` и task mutation должны разделять один и тот же generation lock/fence.

### 2.5. Напоминания и внешний Telegram send — PRODUCT + OPERATIONAL side effect

**Caller:** `reminders` handler и `reminder_worker` в `commercial.py` (3347–3418 и 3601–3670); worker запускается из `main.py` через `asyncio.create_task` (22–25, 71–77).

**Storage calls:** `get_due_reminders`, `get_due_task_reminders`, `is_reminder_due`, `is_task_reminder_due`, `advance_reminder`, `advance_task_reminder`, `set_reminders`, reminder settings APIs.

**Текущий риск:** due queue возвращает user_id (для task queue — user/task tuple), но не immutable generation envelope. Worker повторно проверяет consent/subscription/due state, однако между последней проверкой и Telegram HTTP остаётся race с revoke/delete.

**Требуемая propagation:** due item должен содержать `generation_id`, generation number, reminder/task identity и durable operation ID. Claim/send-intent создаётся под generation lock; close запрещает новые claims. Перед Telegram call — exact fence; после вызова — фиксируется sent/failed/unknown по тому же envelope. Неизвестный HTTP outcome требует reconciliation, а не слепого повтора. Внешний Telegram вызов не держать внутри DB transaction. Политику уже claimed отправок при revoke требуется утвердить отдельно.

### 2.6. AI consent, request, provider и delivery — PRODUCT + OPERATIONAL cost

**Callers:** `ai_consent`, `ai_revoke`, `ask_ai` в `commercial.py` (3425–3587); admin reconciliation handlers (1562–1685 и related).

**Storage calls:** `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent`, `begin_ai_request`, `reserve_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id`, `reconcile_ai_request`, `record_ai_cost`, `can_spend_ai_budget`, quota/queue functions.

**Требуемая propagation:** request/job envelope сохраняет исходный immutable ctx и request ID. Exact generation/consent fence выполняется непосредственно перед provider call; network call — вне DB transaction; после ответа — повторный fence до settlement; перед Telegram delivery — ещё один fence. Результат старого поколения не может попасть в новое. Персональная квота должна быть generation-scoped, а общий месячный service spend — отдельным global operational counter. Фактически понесённая стоимость внешнего вызова не исчезает при close; минимальная reconciliation evidence зависит от решения по retention.

### 2.7. Платежи и подписки — PAYMENT bounded context

**Callers:** `commercial.py` payment handlers: checkout, pre-checkout, successful payment, subscription updates, cancellation/refund, payment event review/reconciliation, chain audit/cancel/recovery (примерно строки 294–2194 и 3679–3860).

**Storage calls:** payment intents, checkout claims, `activate_subscription`, payment events/reviews, subscription chain ledger, exact charge cancellation, refunds, payment recovery/reconciliation, subscription lookup and auto-renew sync.

**Правило:** не переводить платежные таблицы под PRODUCT generation cleanup автоматически. Payment locks и exact Telegram charge ID safeguards сохраняются. Между generation close и payment activation/cancellation требуется отдельная cross-domain policy и детерминированный lock order; нельзя удерживать generation lock во время Telegram API и нельзя переносить entitlement молча на новое generation. Утверждение retention/refund/pending checkout policy остаётся owner decision.

### 2.8. Startup и системные операции — OPERATIONAL

**Caller:** `main.py`:
- `init_db()`, `init_commercial_db()` (48–49);
- `Dispatcher(storage=MemoryStorage())`, router registration (55–57);
- polling и reminder worker запуск (22–25, 71–77).

**Требуемая propagation:** до запуска polling/workers должны завершиться schema compatibility checks, deletion-ledger replay/tombstone enforcement и recovery scan unresolved operation journal. Worker нельзя запускать при неполном replay или неподтверждённой схеме. Startup migrations — отдельный gate; текущая инициализация сама по себе не доказывает readiness generation schema.

## 3. Handler/FSM registration surfaces

- `bot.py`: private-chat router; команды `/start`, `/privacy`, `/accept_privacy`, `/revoke_privacy`, `/last_result`, `/financial_history`, `/delete_me`, `/cancel`; диагностический FSM `DiagnosticForm.income` … `DiagnosticForm.stability`.
- `commercial.py`: private-chat router; terms/plans/checkout/payment handlers; expenses FSM; savings FSM; debt FSM; plan/calendar/task handlers; reminders; AI consent/ask; admin payment and AI reconciliation handlers.
- `main.py`: оба router включены в Dispatcher; polling и reminder worker — отдельные asyncio tasks.

Это registration-level inventory по decorators и wiring, не трассировка всех middleware, callback filters, сторонних библиотек или динамически создаваемых задач.

## 4. Context capture and propagation contract

| Scenario | Capture point | Immutable carrier | Fence points |
|---|---|---|---|
| Diagnostic | `Начать диагностику` / validated resume | FSM + diagnostic progress scenario record | every step, save_progress, finalization, report delivery |
| Plan/task actions | command entry under active generation | handler-local ctx | every storage read/write, task mutation |
| Expense/debt/savings | wizard start | FSM data + wizard ID | every input, finish, saved report read/delete |
| Reminder | due selection/claim | durable queue envelope | claim, pre-send, post-send result, advance |
| AI | before reservation | AI request/job row | pre-provider, post-provider settlement, pre-delivery |
| Revoke/delete | confirmation handler | close operation ID + exact generation | mutex, close transition, ledger, cleanup, postconditions |
| Payment | payment intent/charge identity | existing payment intent/chain identity | independent payment state machine; cross-domain handoff policy |

A storage API must be explicitly classified as one of:
1. generation-scoped PRODUCT/CONSENT_EVIDENCE with required ctx;
2. PAYMENT with payment identity and separate lock/policy;
3. OPERATIONAL global/system with explicit reason and no accidental user data;
4. PURE calculation with no persistence or external side effect.

Default behavior for missing, stale, closed, or unverifiable ctx is fail closed. Never silently substitute the user's current active generation.

## 5. Safe implementation order

1. Close owner decisions that determine irreversible semantics: deletion ledger and key custody; consent evidence retention; payment retention/pending checkout; AI in-flight cost/evidence; Telegram in-flight send; legacy mapping/quarantine; approved test DB; backup/restore and legal review.
2. Implement adapters and shared per-user generation mutex/state/operation journal with contract tests.
3. Migrate diagnostic progress/profile/finalization first, including scenario binding and duplicate/retry semantics.
4. Migrate tasks/plans/calendar and paid FSM data with composite ownership.
5. Migrate reminder envelope/claim/send reconciliation.
6. Migrate AI request/quota/provider/delivery fences.
7. Implement close saga and deletion-ledger replay gates across all packages; validate cross-domain payment boundary.
8. Only then execute approved DB migration, concurrency, end-to-end, restore/replay and release checks.

## 6. Coverage limits and evidence status

- Static source snapshot only; no imports/execution of application modules.
- 157 direct storage API call expressions counted in `bot.py`, `commercial.py`, `main.py`; exact source SHAs above.
- 119 module-level storage function declarations remain G10/G11 denominator; class methods, indirect wrappers, dynamic SQL, callback indirection and complete transitive call graph are not proven exhaustive here.
- Function names and line ranges are a navigation aid; line numbers may shift after later commits.
- No pytest, runtime, GitHub Actions, DB profile, DDL, migration, Telegram API, provider API or production operation was run.
- No production, Infrlo, Neon, secrets, payment configuration or PR/merge workflow was changed.
- This is an implementation map, not a proof of generation isolation, privacy compliance, payment correctness or release readiness.
