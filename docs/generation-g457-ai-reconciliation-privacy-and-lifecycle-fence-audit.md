# G457 — повторный аудит AI reconciliation: приватность чата и lifecycle fence

Дата: 29.12.2026
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`
Базовый HEAD: `d0aacfe669a722ae96b50cd23a7c7245d3371db0`
Статус: read-only source audit; код и тесты не изменялись.

## 1. Краткий вывод

Повторно проверены `/ai_requests_pending`, `/ai_request_review` и `/confirm_ai_request`, а также storage functions `list_pending_ai_requests`, `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation` и `reconcile_ai_request`.

Оба риска, ранее зафиксированные G187, остаются в текущем source:
- **Высокий: отсутствие private-chat guard.** Handler проверяет только `ADMIN_TELEGRAM_ID`; проверок `message.chat.type == 'private'` и `message.chat.id == message.from_user.id` нет. Ответы содержат request ID, Telegram user ID, период, резерв, токены и стоимость. Вызов администратором в группе может раскрыть эти сведения участникам группы.
- **Высокий: нет Authorization Fence в AI reconciliation storage path.** Все четыре функции используют обычный `get_db()` и не блокируют/проверяют per-user Authorization Fence. При этом lifecycle UoW для `PRIVACY_REVOKE` удаляет `ai_requests`, `ai_usage` и связанные `ai_request_reconciliation_confirmations`; закрытие аккаунта удаляет эти записи после подтверждённого завершения закрытия. Reconciliation и lifecycle переход не сериализованы одним fence-first UoW.

## 2. Текущий handler contract

Все три handler проверяют `ADMIN_TELEGRAM_ID` до вызова storage, но не проверяют тип и адрес чата. FakeMessage в `tests/test_commercial_handlers.py` моделирует только `chat.id=user_id` и не имеет `chat.type`; тестов group/supergroup rejection для этих трёх команд в проверенной выборке нет.

`/ai_requests_pending` показывает до 20 элементов из первых 100: request ID, user ID, период, сумму резерва и время создания.

`/ai_request_review` показывает выбранные request ID, user ID, период и резерв, затем предлагает ручное подтверждение результата.

`/confirm_ai_request` принимает введённые оператором outcome, token counts и cost; успешный ответ повторяет токены и фактическую стоимость. Это operator attestation после ручной проверки кабинета провайдера, а не криптографически/машинно подтверждённая квитанция провайдера.

## 3. Текущий storage contract

- `list_pending_ai_requests`: обычный `get_db()`, выбирает `status='reserved'`, ограничивает выдачу параметром limit до 1000; сам handler передаёт 100.
- `prepare_ai_request_reconciliation`: обычный `get_db()`; блокирует строку `ai_requests` (`FOR UPDATE` в PostgreSQL, `BEGIN IMMEDIATE` в SQLite), создаёт/обновляет десятиминутное подтверждение. Authorization Fence не читается и не блокируется.
- `claim_ai_request_reconciliation`: обычный `get_db()`, переводит точное pending confirmation в processing при совпадении request/admin/freshness и сохраняет введённые значения. Fence не проверяется.
- `reconcile_ai_request`: обычный `get_db()`; блокирует request/confirmation/usage rows на PostgreSQL либо начинает SQLite immediate transaction; проверяет точные значения confirmation, резерв, обновляет `ai_usage`, переводит request в settled/failed и confirmation в completed атомарно внутри этой транзакции. Fence не проверяется.

Положительная сторона: request, usage и confirmation изменяются одной транзакцией; проверяются точные значения claimed confirmation; повторное завершение не должно повторно освободить резерв. Но это не решает гонку с lifecycle transition и не даёт доказательства фактического provider billing.

## 4. Lifecycle interaction

`SQLiteUserDataLifecycleCapability._REVOKE_TABLES` включает `ai_usage` и `ai_requests`; `_delete_product_rows()` также удаляет reconciliation confirmations, связанные с AI requests. `_CLOSE_TABLES` включает те же AI request/usage данные. Lifecycle переход выполняется через USER_DATA UoW и Authorization Fence.

AI reconciliation functions не используют этот UoW и не берут тот же Fence. Поэтому текущий код не устанавливает явную сериализацию между операторской сверкой и отзывом/закрытием аккаунта. Нельзя утверждать только по статическому чтению, какой из конкурирующих транзакционных сценариев выиграет на каждом backend; доказуемый факт — общий fence-first lock protocol в этих storage functions отсутствует.

Отдельно: `revoke_ai_consent()` в текущем storage path удаляет строку AI consent обычным `get_db()` вызовом. Это ранее известная отдельная область AI dispatch/revoke race (G40/G192), не исправляется этим аудитом.

## 5. Рекомендуемое разделение исправлений

1. **Private-chat guard** для всех трёх handlers: проверить `chat.type == 'private'` и `chat.id == from_user.id` до парсинга и любых storage calls; одинаково закрыть все ветви ответов. Добавить тесты private/group/supergroup и подтвердить, что group invocation не читает и не меняет storage.
2. **Lifecycle-safe reconciliation**: спроектировать purpose-bound AI reconciliation UoW, который блокирует Authorization Fence первым, затем сериализует AI request/confirmation/usage; blocked fence должен fail closed. Нельзя просто вставить отдельный `dispatch_blocked` SELECT перед `get_db()`: это создаст TOCTOU окно.
3. **Provider evidence**: сохранить различие между ручной операторской аттестацией и подтверждённым provider evidence; не считать введённые вручную токены/стоимость machine-verified.
4. **Review metadata**: отдельные prepared_at/claimed_at/completed_at и ссылка/тип evidence требуют отдельного retention decision; не добавлять поля без согласования.

## 6. Approval boundary и не-выполненные действия

G187 прямо требовал отдельного owner approval до изменения handler/source/tests. В этом проходе разрешение на изменение этих трёх AI команд и их lifecycle storage path не предполагалось.

- Никаких source/test/SQL/schema изменений.
- Не запускались pytest, compile или GitHub Actions.
- Не вызывались AI provider или Telegram API; не открывались production DB/Neon.
- Не менялись `main`, тарифы, лимиты, резервы, пользовательские ответы или deployment.
- Документ фиксирует source facts и design gaps, не является legal opinion и не подтверждает фактическую утечку данных.

## 7. G458 correction — message privacy finding withdrawn

A follow-up revalidation found that the original G457 group-chat finding omitted the router-level message filter in the current commercial.py source:

    router = Router()
    router.message.filter(F.chat.type == "private")

All three AI reconciliation commands are registered as message handlers on this router. The filter is therefore applied before these handlers. G188 already documented this behavior and explicitly withdrew the same false-positive G187 group-chat finding. The current G457 statement that these commands can disclose data in group chats is withdrawn and must not be treated as an active vulnerability.

This correction is limited to message-handler group-chat exposure. It does not close the separate AI reconciliation lifecycle-fence gap described in sections 3–4. That gap remains: the reconciliation storage functions use ordinary get_db() calls and do not participate in the fence-first USER_DATA lifecycle UoW.

Current source also contains callback-specific private-chat and chat/user binding checks for the two callback handlers reviewed in G189; tests for non-private or foreign-chat rejection exist in tests/test_commercial_handlers.py. These tests were not executed in this audit.
