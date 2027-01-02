# WP-B4.1 — аудит Telegram Bot API и aiogram для жизненного цикла подписок

Статус: **статический анализ завершён частично; код и БД не изменялись**.  
Дата фиксации: 25.12.2026.  
Репозиторий: `golenkov011/anti-poverty-bot`.  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.

## 1. Объём и ограничения

Проверены:
- исходники проекта на указанной ветке: `commercial.py`, `commercial_storage.py`, `external_operation.py`, `external_operation_coordinator.py`, `requirements.txt`;
- официальный Telegram Bot API;
- исходники aiogram tag `v3.30.0`: `aiogram/types/bot_subscription_updated.py`, `aiogram/types/update.py`, `aiogram/dispatcher/dispatcher.py`.

Не выполнялись:
- изменение исходного кода или тестов;
- запуск кода/компиляции/тестов;
- SQL, DDL, миграции, доступ к SQLite/Neon;
- изменение secrets, Infrlo, Telegram live state или production;
- deploy/restart/merge.

## 2. BotSubscriptionUpdated: точная структура

В Telegram Bot API объект содержит:
- `user`;
- `invoice_payload`;
- `state`, документированные значения: `canceled`, `active`, `failed`.

Внутри самого объекта отсутствуют:
- собственный event ID;
- timestamp;
- sequence/version number;
- идентификатор исходного charge.

Следовательно, комбинация `user_id + invoice_payload + state` не является уникальным ключом события: два самостоятельных события могут иметь одинаковые значения этих полей.

Источник: https://core.telegram.org/bots/api#botsubscriptionupdated

## 3. Родительский Update и aiogram 3.30.0

Telegram `Update` содержит `update_id`:
- уникальный идентификатор Update;
- обычно идентификаторы последовательно увеличиваются;
- Telegram прямо указывает применение для игнорирования повторных updates и восстановления правильной последовательности, если они пришли не по порядку;
- если новых updates не было не менее недели, следующий ID может быть выбран случайно, а не последовательно.

В aiogram tag `v3.30.0`:
- `Update.update_id` присутствует в модели;
- `Dispatcher._listen_update` получает родительский `Update`;
- перед передачей вложенного event диспетчер делает `kwargs.update(event_update=update)`;
- поэтому handler, зарегистрированный на `BotSubscriptionUpdated`, может получать родительский Update через аргумент `event_update`, если его явно добавить в сигнатуру.

Проверенные исходники:
- https://github.com/aiogram/aiogram/blob/v3.30.0/aiogram/types/bot_subscription_updated.py
- https://github.com/aiogram/aiogram/blob/v3.30.0/aiogram/types/update.py
- https://github.com/aiogram/aiogram/blob/v3.30.0/aiogram/dispatcher/dispatcher.py

### Вывод по idempotency

Рекомендуемый ключ receipt: `(bot_identity, update_id)` (если в системе один bot, bot_identity может быть фиксированной областью ключа). В receipt также фиксировать immutable fingerprint полей `user_id`, `invoice_payload`, `state`.

Правила:
1. Повторный receipt с тем же update_id и тем же fingerprint — идемпотентный duplicate.
2. Тот же update_id с другим fingerprint — конфликт, fail closed и review; исходную запись не перезаписывать.
3. Не использовать `user_id + payload + state` в качестве единственного event key.
4. Использовать update_id для ordering только внутри непрерывной последовательности. Не сравнивать числовые ID через подтверждённую недельную discontinuity как будто это единая возрастающая шкала.
5. До определения безопасной политики sequence epoch нельзя разрешать старому/неупорядоченному событию перезаписывать более новое локальное состояние.

Это логическая рекомендация для будущего интерфейса и схемы; она не разрешает добавление таблиц/DDL или runtime integration.

## 4. editUserStarSubscription: возможности и пределы

Официальный Bot API указывает:
- метод позволяет отменить или повторно включить продление Telegram Stars subscription;
- принимает `user_id`, `telegram_payment_charge_id`, `is_canceled`;
- возвращает `True` при успехе;
- при отмене подписка должна быть активна до конца текущего периода.

Документация не задаёт:
- idempotency key/request ID;
- query/status method для чтения текущего auto-renew state;
- универсальную гарантию, что конкретный API error означает отсутствие побочного эффекта;
- механизм получения результата запроса после потерянного ответа.

Источник: https://core.telegram.org/bots/api#edituserstarsubscription

### Классификация исходов

| Ситуация | Безопасная классификация |
|---|---|
| Локальная проверка не пройдена до вызова Telegram | Внешний вызов не выполнялся; операция может быть безопасно завершена локально |
| Telegram вернул `True` | Внешний эффект подтверждён; требуется локальная финализация |
| Timeout, disconnect, отмена task после отправки, потеря ответа | `UNKNOWN` |
| Ошибка Telegram API с ответом сервера | Не считать автоматически retryable; нужна точная method-specific классификация, которой официальная документация не задаёт |
| Процесс завершился после перехода в RUNNING | `UNKNOWN`, если нет доверенного доказательства, что вызов не начинался |

До появления доказанной семантики конкретной ошибки safest default — fail closed, не повторять запрос автоматически.

## 5. Reconciliation через Bot API

`getStarTransactions` возвращает финансовые Telegram Stars transactions в хронологическом порядке, с offset/limit. Это полезно для сверки платежей и возвратов, но документация не определяет этот список как источник текущего состояния auto-renew конкретной подписки.

Проверенный Bot API не предоставляет отдельный метод вида `getUserStarSubscription` или иной documented read API для текущего флага продления.

Источник: https://core.telegram.org/bots/api#getstartransactions

Следствие:
- отсутствие `BotSubscriptionUpdated(canceled)` не доказывает, что отмена не состоялась;
- отсутствие соответствующей записи в Star transaction history также не доказывает, что отмена не состоялась, поскольку отмена продления не является возвратом/новым платежом;
- если запрос отмены вернул UNKNOWN, автоматический повтор запрещён;
- достоверный matching `BotSubscriptionUpdated(canceled)` может стать evidence подтверждённого эффекта;
- если событие не поступило и состояние нельзя запросить через Bot API, операция остаётся UNKNOWN/ручной сверкой. Внутренний ledger не должен придумывать результат.

Telegram хранит incoming updates не дольше 24 часов; следовательно, долгий простой приложения может привести к утрате возможности получить соответствующий update из очереди. Это ещё одна причина не считать отсутствие события доказательством отсутствия эффекта.

## 6. Сопоставление с текущим кодом проекта

На ветке `integration/final-diagnostic-polling-postgres-2026-12-21` обнаружено:

### Пользовательская отмена
`commercial.py::cancel_subscription`:
1. читает подписку;
2. вызывает `edit_user_star_subscription`;
3. только после подтверждения вызывает legacy `mark_subscription_cancelled`.

До внешнего вызова нет durable ExternalOperation reservation. Существует окно crash/timeout, в котором Telegram мог выполнить отмену, но локальный журнал не знает об операции.

### Административная отмена
`admin_confirm_chain_cancellation`:
- использует `subscription_cancel_confirmations.status='processing'` как блокировку повторного вызова;
- вызывает Telegram вне DB-транзакции;
- при неопределённом исходе оставляет confirmation в processing;
- после успеха отдельно обновляет subscription/chain и удаляет confirmation.

Это частично защищает от слепого повторного вызова, но не является общим ExternalOperation lease/fencing/audit механизмом.

### Telegram update handler
`subscription_updated(event)`:
- получает только `BotSubscriptionUpdated`;
- не принимает `event_update`;
- вызывает legacy `sync_subscription_auto_renew`.

Для реализации следует получать родительский Update, сохранять `update_id` и передавать событие через новый узкий сервис/UoW.

### Legacy storage
Методы:
- `mark_subscription_cancelled`;
- `sync_subscription_auto_renew`;
- `recover_confirmed_first_payment`;
- `recover_confirmed_renewal_payment`;

самостоятельно открывают DB connection/transaction и используют `payment_user_locks`. Их перенос на общий Transaction Manager необходим по A1/A2.

### AuthorizationFence и dispatch_blocked
В текущем WP-B2 `payment_intent_service.py` helper `_lock_payment_user` сначала вызывает `lock_authorization_fence`, затем по умолчанию запрещает операцию при `dispatch_blocked=True), и только после этого берёт Payment scope lock. Для локальной финализации уже начатой операции используется явный `require_dispatch_allowed=False`.

В SQLite adapter:
- `lock_authorization_fence` fail-closed при отсутствии строки и фиксирует состояние `dispatch_blocked` в lock-order tracker;
- `lock_payment_scope` проверяет, что fence того же пользователя взят первым;
- settlement capability отдельно блокирует entitlement settlement при blocked fence, кроме явно разрешённого review path;
- ExternalOperation coordinator для PAYMENT проверяет user scope и требует caller-owned UoW/взятый payment lock, но сам по себе не задаёт универсальную политику `dispatch_blocked`.

Вывод: порядок fence → payment lock уже механически защищён, но политика blocked/unblocked остаётся обязанностью purpose-specific service. Для WP-B4 нельзя полагаться на один общий default:
- отмена автопродления должна иметь возможность безопасно зафиксировать прекращение будущих списаний, если это совместимо с текущим authorization/delete fence;
- восстановление/выдача или продление entitlement при blocked fence должны fail closed;
- входящее событие о том, что пользователь сам включил продление, нельзя игнорировать без отдельной политики, но его нельзя превращать в выдачу доступа;
- финализация ранее начатой внешней операции должна быть отделена от права начинать новый внешний вызов.

Эти пункты требуют отдельного purpose-by-purpose contract matrix до реализации; они не меняют ранее утверждённые AuthorizationFence semantics.

### Inbox capability boundary
Текущий `PaymentEventCapability` WP-B3 предназначен для receipt успешного платежа: его контракт требует `charge_id`, currency, amount, recurring flags и expiry. Он не подходит напрямую для subscription Update receipt, где естественный provider key — `update_id`, а поля — user, invoice_payload и state.

Необходимо спроектировать отдельную узкую capability/receipt contract для subscription updates либо явно дискриминированное расширение inbox, не превращая его в универсальный raw event repository. Решение о физической таблице/DDL не принято. Рекомендуемая безопасная форма — durable receipt (T1, без entitlement mutation) и отдельная fenced application transaction (T2), по аналогии с WP-B3; это проектное предложение, а не разрешение на схему/код.

## 7. Зависимость aiogram

Текущий `requirements.txt`:
`aiogram>=3.30,<4`.

Проверка исходников tag `v3.30.0` подтверждает наличие нужных моделей и передачи `event_update` уже в минимально заявленной версии. Однако диапазон dependency не фиксирует фактическую версию, установленную в конкретном production runtime. До реализации нужно проверить фактическую runtime/lock version; не менять зависимости в рамках этого аудита.

## 8. Результат WP-B4.1

### Подтверждено
- Поля BotSubscriptionUpdated проверены.
- Родительский Update.update_id доступен в aiogram 3.30.0 handler context как event_update.
- Дедупликация по update_id технически реализуема.
- Внешняя операция editUserStarSubscription не имеет documented idempotency key.
- Bot API не документирует способ читать текущее состояние auto-renew после потерянного ответа.
- Общий ExternalOperation ledger подходит как основа; новые persisted statuses не нужны.

### Открытые вопросы

- Точная fence/dispatch_blocked policy matrix для cancel, sync и recovery.
- Контракт отдельной узкой durable receipt capability для subscription Update и её T1/T2 граница.
- Runtime aiogram version в конкретном production окружении.
- Консервативная классификация API error responses; официальная документация не даёт универсальной гарантии отсутствия side effect.
- Правило sequence epoch для update_id после длительного отсутствия updates.
- Точная совместимость существующих PaymentExternalOperationCapability и lifecycle capabilities; требует отдельного интерфейсного проектирования.


## 9. Рекомендуемое продолжение

1. Отдельно спроектировать durable receipt для subscription Update с `update_id`, immutable fingerprint и защитой от конфликтов.
2. Согласовать sequence epoch/order semantics до реализации.
3. Спроектировать cancellation ExternalOperation с caller-owned composed payment UoW, reserve → claim → RUNNING → Telegram → finalize.
4. Сохранить UNKNOWN как ручное/событийное reconciliation, без слепого повтора.
5. Отдельно закрыть fence policy и recovery UoW contract.
6. После этого запросить отдельное разрешение на source implementation.

## 10. Границы разрешения

Этот отчёт фиксирует результаты статического анализа и рекомендации. Он не разрешает:
- изменение исходного кода или тестов;
- компиляцию или запуск тестов;
- SQL/DDL/миграции и доступ к БД;
- настройку secrets;
- изменения Infrlo/Neon/production/Telegram live state;
- deployment/restart/merge.
