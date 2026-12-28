# G344 — A4 baseline audit: user-data access, AI dispatch and reminder delivery

Дата: 28.12.2026
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`
Статус: static source audit; no runtime behavior changed.

## 1. Цель и границы

A4 продолжает A3: устранить окна между проверкой согласия и последующим использованием пользовательских данных, отдельно синхронизировать отзыв AI consent с резервированием/отправкой AI-запроса, а также определить безопасную границу доставки напоминаний.

Проверены актуальные файлы активной ветки:
- `commercial.py`
- `commercial_storage.py`
- `transaction_uow.py`
- `sqlite_user_data_capabilities.py`
- `tests/test_commercial_privacy_gate.py`
- `tests/test_user_data_uow.py`

В этой итерации не менялись runtime-код, схема БД, DDL, миграции, конфигурация CI, production, Neon, Infrlo или Telegram API. Тесты не запускались.

## 2. Подтверждённое состояние

### 2.1 Paid follow-up

`_require_paid_followup()` сначала отдельно вызывает `has_privacy_consent()`, затем отдельно `get_subscription()`. После возврата `True` handlers независимо читают/изменяют продуктовые данные через storage-функции.

Примеры:
- `/calendar`: `rebalance_overdue_tasks()`, затем `get_plan_calendar()`;
- `/done`: чтение календаря, `complete_task()`, адаптация и чтение прогресса;
- `/reschedule`: отдельный `reschedule_task()`;
- `/progress`: несколько независимых чтений задач, истории, snapshots и adherence;
- `/reminders`: проверка согласия/entitlement и отдельная запись настроек.

Следствие: отзыв privacy consent может завершиться после предварительной проверки, но до последующего чтения или изменения данных. Текущая проверка fail-closed при ошибке, однако она не образует атомарную границу с использованием данных.

### 2.2 AI consent и запрос

Текущий `/ai_revoke` вызывает `revoke_ai_consent()`, которая удаляет строку из `ai_consents` отдельной транзакцией. Отдельная операция `begin_ai_request()` резервирует квоту и создаёт `ai_requests` в собственной транзакции. Она не перепроверяет privacy acceptance и AI consent внутри этой транзакции.

`/ask` проверяет privacy consent, подписку и AI consent до чтения профиля, формирования summary и вызова `begin_ai_request()`. После reservation вызывается внешний AI provider; затем выполняется settlement; затем ответ отправляется пользователю. Между первоначальными проверками и reservation, а также между provider response и отправкой ответа, нет повторной проверки актуального consent/fence.

Это статически подтверждённые окна гонки, не свидетельство произошедшего инцидента.

Важное архитектурное ограничение: общий Authorization Fence с причиной `AI_REVOKE` нельзя механически использовать для AI-only отзыва, если он блокирует все виды authorized dispatch, включая платежи. AI-only revoke должен иметь собственную purpose-bound границу и не менять разрешения платёжного контура.

### 2.3 Reminder delivery

Worker повторно проверяет privacy consent, entitlement и due state непосредственно перед отправкой. Это полезная защита, но проверки и `bot.send_message()` разделены по времени и транзакциям.

Между последней проверкой и Telegram send пользователь может отозвать consent или выключить напоминания. После отправки worker отдельно продвигает расписание. Для task reminder есть `delivery_attempted` backoff, но нет durable claim/lease, связывающего проверку права, попытку отправки и advance. Докстринг worker описывает single-process запуск, но статически не доказывает глобальную единственность процесса.

Нельзя обещать строгую отмену уже начавшейся внешней отправки без provider-side idempotency/cancellation semantics. Реалистичная цель: атомарно claim-ить доставку при актуальном consent и настройках, не начинать новые отправки после успешного revoke, а неопределённые внешние результаты фиксировать безопасно без повторной рассылки.

## 3. Целевой порядок A4

1. **A4.1 Paid follow-up capability:** определить purpose-bound UoW для операций с задачами/планами и privacy acceptance. Проверка fence + consent должна происходить в той же транзакции, что и конкретное чтение/изменение. Не объединять несколько независимых команд в универсальный мощный capability.
2. **A4.2 AI-only consent fence:** отдельный AI authorization state/capability. Атомарно проверить privacy consent + AI consent и зарезервировать AI request до provider dispatch. Отзыв AI consent должен сериализоваться с reservation и запрещать новые dispatch. Не использовать общий payment Authorization Fence для AI-only revoke.
3. **A4.3 AI result delivery:** после ответа provider повторно проверить, что согласия действуют и запрос всё ещё разрешён к доставке. Если consent отозван, не отправлять содержимое пользователю; сохранить корректный учёт уже понесённой стоимости и безопасный статус запроса. Не удалять платёжные/аудиторские evidence.
4. **A4.4 Reminder claim:** спроектировать durable delivery claim/lease с owner, reminder identity и ограниченным состоянием. Claim проверяет privacy consent, entitlement, enabled и due в одном UoW; внешняя отправка выполняется вне DB transaction; результат фиксируется отдельной транзакцией. Нельзя считать claim гарантией отмены внешнего send после его начала.
5. **A4.5 Writer/reader inventory:** проверить оставшиеся handlers, storage writers, фоновые задачи и legacy `delete_account_data()` callers. Переводить по вертикальным срезам, с тестом до изменения поведения.

## 4. Порядок реализации и проверки

- Сначала контракт и регрессионные тесты на конкурентные interleavings: revoke-before-reservation, reservation-before-revoke, revoke-during-provider-call, revoke-before-delivery, reminder disable/revoke-before-claim и неопределённый send result.
- Затем минимальный source slice для одного сценария; не менять сразу все handlers.
- SQLite adapter может использовать существующую транзакционную инфраструктуру, но контракт должен быть backend-neutral.
- PostgreSQL adapter остаётся отсутствующим и должен fail closed до отдельной реализации и проверки.
- Не добавлять DDL/миграции без отдельного согласования.
- Тесты можно авторить, но до сброса Actions quota нельзя заявлять RED/GREEN или успешный запуск. На 28.12.2026 CI не запускался.

## 5. Риски и запрещённые упрощения

- Не вводить AI revoke через общий fence, если это блокирует платежи и другие не-AI операции.
- Не держать DB transaction открытой во время вызова AI provider или Telegram.
- Не освобождать AI reservation после неопределённого provider outcome: возможная тарификация требует сверки.
- Не удалять AI request evidence, если оно нужно для reconciliation; определить privacy-minimizing retention отдельно.
- Не заявлять, что Telegram send можно отменить атомарно после dispatch.
- Не создавать фиктивную гарантию единственного reminder worker без распределённого lease/claim.
- Не считать локальные тесты или статический анализ подтверждением production behavior.

## 6. Итог

A3 защитил основные lifecycle-команды и добавил предварительный paid-follow-up consent gate, но не сделал gate атомарным с data use. AI revoke и AI request reservation остаются независимыми транзакциями; reminder worker имеет повторные проверки, но не атомарный claim перед внешней отправкой.

Следующий безопасный шаг — A4.1/A4.2 contract-first: зафиксировать отдельные capability boundaries и написать interleaving tests до изменения runtime.

## 7. A4.1 follow-up

A4.1 has now implemented one concrete vertical slice for `/progress`. See `docs/generation-g345-a4-1-atomic-paid-progress.md`.

The `/progress` handler now obtains one immutable projection through the USER_DATA UoW. SQLite checks the same user's unlocked/blocked fence state, current privacy version, active unexpired subscription, and progress data in one transaction. Other paid follow-up handlers remain outside this migration and are not represented as fixed by A4.1. Tests were authored but not executed.
