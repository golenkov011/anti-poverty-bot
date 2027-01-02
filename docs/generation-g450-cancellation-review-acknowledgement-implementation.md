# G450 — реализация operator acknowledgement для неопределённой отмены

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Предыдущий контракт: G449  
Исходный HEAD поколения: `d5d8f7b9c18fc0d408974e4bfbe74cd1f9fdf1f1`

## 1. Реализовано в исходном коде

Добавлена команда:

`/ack_chain_cancel_review ORIGINAL_CHARGE_ID UNRESOLVED`

Команда доступна только ID из `ADMIN_TELEGRAM_ID`. Третий аргумент `UNRESOLVED` обязателен: он отделяет закрытие очереди от подтверждения фактической отмены.

При успешном acknowledgement:
- одна запись `subscription_cancel_confirmations` меняет статус `processing` → `acknowledged_unresolved`;
- сохраняются исходные `admin_id` и `created_at`;
- записываются `reviewed_by_admin_id` и `reviewed_at`;
- запись остаётся в БД и исключается из активной очереди;
- `ExternalOperation` не изменяется и остаётся `NEEDS_REVIEW`;
- Telegram API не вызывается;
- подписка, оплаченный доступ, срок действия, автопродление и платежи не меняются.

## 2. Проверки перед переходом

Сервис использует существующий purpose-bound Subscription Cancellation UoW и порядок блокировок:

1. Минимальный locator-read получает только `user_id`, необходимый для выбора Authorization Fence. Это значение не считается доказательством и повторно проверяется внутри транзакции.
2. Блокируется Authorization Fence. Любой `dispatch_blocked=true` возвращает `FENCE_BLOCKED`; в частности, acknowledgement запрещён после `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`.
3. Берётся payment lock.
4. В том же UoW проверяется точная запись очереди и её текущий статус.
5. Проверяется точная платная цепочка и совпадение идентичности внешней операции: HMAC identity aliases, fingerprint, workflow ID, user ID, provider, operation type и домен.
6. Допускается только `ExternalOperationStatus.NEEDS_REVIEW`.
7. Атомарно обновляется только запись очереди. Capability повторно проверяет владельца, статус `processing` и отсутствие прежних reviewer/time полей.

`UNKNOWN`, `RUNNING`, `PREPARED`, `SUCCEEDED`, отсутствующая или конфликтующая операция не допускают первичного acknowledgement. `UNKNOWN` не продвигается автоматически в `NEEDS_REVIEW`.

## 3. Идемпотентность и история

- Повторный запрос возвращает `ALREADY_ACKNOWLEDGED` и не перезаписывает reviewer/time.
- Идемпотентность сохраняется и если внешняя операция позднее отдельно получила другой допустимый терминальный исход: уже закрытая очередь не переоткрывается.
- `prepare_chain_cancel_confirmation()` не может переоткрыть `acknowledged_unresolved`.
- `/chain_cancel_pending` показывает активную очередь и отдельную историю рассмотренных неопределённых случаев.
- История включает только записи с заполненными reviewer/time и исключает пользователей с заблокированным Authorization Fence. Это не расширяет доступ к retained payment evidence после lifecycle fence.

## 4. Схема

Добавлены nullable-столбцы:
- `reviewed_by_admin_id BIGINT`;
- `reviewed_at TEXT`.

`init_commercial_db()` содержит additive migration для старых SQLite и PostgreSQL таблиц. Никакая миграция не применялась к реальной БД в этом поколении.

PostgreSQL acknowledgement остаётся fail-closed: runtime-сервис требует утверждённый SQLite backend, а отдельного PostgreSQL capability adapter для этого перехода пока нет.

## 5. Тесты, добавленные к реализации

Подготовлены регрессионные тесты для:
- успешного acknowledgement только при точной `NEEDS_REVIEW` операции;
- сохранения исходного admin ID и записи reviewer/time;
- сохранения `ExternalOperation` и неизменности entitlement;
- повторного и конкурентного acknowledgement;
- запрета для `UNKNOWN` и неподходящего статуса очереди;
- блокировки при `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`;
- сохранения записи в истории и запрета повторного открытия через prepare;
- скрытия истории для lifecycle-blocked пользователя;
- additive migration старой SQLite таблицы;
- проверки admin authorization, обязательного токена `UNRESOLVED` и текстов результата handler.

**Тесты не запускались.** Локального клона/исполняемой тестовой среды в текущем рабочем контексте нет; GitHub Actions ранее исчерпал месячный лимит. До восстановления доступного runner нельзя утверждать, что тесты проходят.

## 6. Обзор рисков и границ

- Предварительный locator-read выполняется до получения fence только для получения owner ID; authoritative status/owner check и изменение происходят внутри одного fenced UoW.
- Действие не пишет в ExternalOperation audit ledger, потому что не меняет саму внешнюю операцию; reviewer/time фиксируются в исходной записи очереди.
- Существующие другие административные платёжные команды и их lifecycle read policy не менялись. G445 остаётся актуальным для общего аудита админских поверхностей.
- Нет PG adapter parity и тестов PostgreSQL.
- Нет runtime, production DB, Telegram API, payment settings, CI, merge или deployment verification.

## 7. Статус поколения

G450 — source implementation + authored tests + code review. Изменения сохранены только в ветке `integration/final-diagnostic-polling-postgres-2026-12-21`. Основная ветка не менялась. Реальное применение миграции, запуск тестов, live Telegram и rollout требуют отдельной проверки/разрешения.
