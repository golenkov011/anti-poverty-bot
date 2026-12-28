# G329 — административная ручная проверка платежа: обход fenced review service

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `e7c47ebbf6de13c7efd97c58213ef6b90773d771`

## Область проверки

Сопоставлены:
- runtime handler `commercial.py::admin_payment_event_review`;
- legacy storage API `commercial_storage.record_confirmed_payment_for_review`;
- существующий fenced service `payment_confirmation_service.review_telegram_payment_event`;
- `PaymentSettlementCapability.record_confirmed_payment_review` и SQLite реализация в `sqlite_payment_capabilities.py`;
- целевые handler/storage tests.

Проверка статическая. Тесты, БД и production не запускались и не проверялись.

## Подтверждённое расхождение

В коде уже существует правильная fenced операция ручного перевода durable Telegram event в review:

`review_telegram_payment_event(charge_id, user_id, reason)`:
1. открывает payment UoW с `TransactionPurpose.FINALIZE`;
2. блокирует Authorization Fence пользователя;
3. блокирует payment scope;
4. вызывает `PaymentSettlementCapability.record_confirmed_payment_review`;
5. capability повторно читает durable event по `charge_id` и проверяет точного владельца;
6. атомарно сохраняет review/необходимые платёжные evidence records и переводит inbox event в `needs_review`.

При этом runtime-команда `/payment_event_review` не вызывает этот service. Она:
1. отдельно читает event через `get_telegram_payment_event`;
2. передаёт поля прочитанного event в legacy `record_confirmed_payment_for_review`;
3. legacy-функция блокирует только `payment_user_locks`, не Authorization Fence;
4. после возврата отдельно вызывает `mark_telegram_payment_event_review`.

Следовательно, наличие fenced service не означает, что административный runtime-путь защищён им. Это конкретный обход уже реализованной границы.

## Риск и последствия

**Высокий архитектурный риск для согласованности с G326.** Администраторский путь может изменять payment ledger, intent и review evidence, не сериализуясь с privacy revoke/account-close через Authorization Fence.

Второй риск — две отдельные записи вместо одной атомарной fenced операции. Legacy-функция и последующий `mark_telegram_payment_event_review` выполняются раздельно. При ошибке второй операции review evidence уже может быть создана, а inbox status остаться прежним. Идемпотентность legacy-функции смягчает повтор, но не делает две транзакции атомарными.

Существующий service специально решает обе задачи: получает event по ключу внутри fenced UoW и фиксирует review evidence вместе с inbox status. Поэтому это не гипотетическая новая архитектура, а уже существующий целевой путь, который handler пока не использует.

## Рекомендуемое исправление

1. Перевести `admin_payment_event_review` на `review_telegram_payment_event(charge_id, user_id, reason)`.
2. Сохранить admin-only gate и предварительный read-only ответ для отсутствующего/уже processed event, но окончательное решение принимать по результату fenced service.
3. Удалить из этого handler передачу payload/currency/amount/expiry из отдельного предварительного чтения в legacy write API.
4. Обработать результат `False` как отсутствие подходящего незавершённого event/уже обработанное событие; не выполнять отдельный `mark_telegram_payment_event_review` после успешного service вызова.
5. Добавить тесты:
   - handler вызывает fenced service, а не legacy storage функцию;
   - чужой user_id не может быть подставлен;
   - processed/missing event не меняется;
   - при закрытом fence review остаётся допустимым, но entitlement не выдаётся;
   - сбой service не оставляет частично созданный review через этот handler.
6. Старую `record_confirmed_payment_for_review` не удалять в этом изменении: сначала проверить все callers, включая тесты, scripts и динамические ссылки.

## Проверка тестов и callers

В целевом handler test module есть тесты admin-only и проверки review команды, которые сейчас подменяют legacy `record_confirmed_payment_for_review`. Их следует переориентировать на fenced service при исправлении.

В runtime import/call scan на активной ветке найден один прямой вызов legacy-функции: `commercial.py::admin_payment_event_review`. Это ограниченный поиск по runtime-модулям, не доказательство отсутствия ссылок в остальных файлах репозитория.

## Границы

- Не менялись Python-код и тесты.
- Не менялись схема, DDL, миграции и данные.
- Не менялись Neon, Infrlo, Telegram API, production, CI или deployment.
- GitHub Actions не запускались; тесты не запускались.
- Ветка не сливалась в `main`.

## Следующий шаг

Сначала устранить этот локальный обход через уже существующий fenced service с regression tests. После него отдельно рассматривать fenced recovery UoW для first-payment/renewal recovery. Это разные изменения: review не должен автоматически выдавать entitlement, а recovery выдаёт/продлевает entitlement и требует отдельной политики для revoke/delete.


## Статус исправления (28.12.2026)

Локальный обход устранён в runtime handler и зафиксирован в этой же рабочей ветке:

- `commercial.py::admin_payment_event_review` теперь вызывает только `review_telegram_payment_event(charge_id, user_id, reason)`;
- предварительное чтение оставлено только для UX-проверок отсутствующего и уже processed события; service повторно читает durable event внутри fenced UoW;
- удалён legacy write вызов `record_confirmed_payment_for_review` из handler;
- удалены отдельные вызовы `mark_telegram_payment_event_review` после записи, так как inbox status и review evidence меняются атомарно внутри service;
- при отказе service handler не пытается перейти к legacy write пути;
- удалены больше не используемые импорты legacy функций из `commercial.py`.

Тесты обновлены в `tests/test_commercial_handlers.py`:
- admin-only и вызов fenced service с точными `charge_id/user_id/reason`;
- processed event не передаётся в service;
- отказ fenced service не вызывает legacy fallback и не заявляет об изменении данных.

Проверка после изменения: исходники повторно загружены из активной ветки; в `commercial.py` больше нет ссылок на две legacy write-функции, а handler вызывает fenced service. Это статическая проверка содержимого GitHub, не запуск тестов.

**Тесты не запускались.** Локальный clone/pytest по-прежнему недоступен из-за DNS-сетевого ограничения, GitHub Actions quota остаётся исчерпанной до 01.01.2027. Нельзя считать regression tests прошедшими до реального запуска.

Не затрагивались schema/DDL/migrations, Neon, Infrlo, Telegram API, production и deployment. Ветка не сливалась в `main`.
