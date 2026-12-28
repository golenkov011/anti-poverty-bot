# G342 — A2: atomic privacy revoke and account-close lifecycle capability

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: source and regression tests authored; execution not verified.

## 1. Цель

A2 расширяет A1 узкой capability для двух локальных lifecycle-операций:
- отзыв privacy consent;
- финальное локальное закрытие аккаунта после отдельного терминального результата отмены автопродления.

Операции выполняются в уже открытом `USER_DATA` UoW. Отдельное соединение, самостоятельный commit, raw SQL API для handler-ов и новый lock не вводятся.

## 2. Контракт UoW

Добавлены:
- `UserDataLifecycleCapability`;
- `UserDataComposedUnitOfWork.lifecycle`;
- `UserDataCapabilitySet.lifecycle`;
- runtime structural validation в `DefaultTransactionManager.user_data_unit_of_work()`;
- `AccountCloseCancellationOutcome`;
- `AccountCloseCancellationReceipt`.

Lifecycle capability принимает явный `AuthorizationFenceTransition`. До любой записи она требует:
- активную транзакцию;
- корректный тип перехода;
- точный ожидаемый reason (`PRIVACY_REVOKE` либо `ACCOUNT_CLOSE`);
- `dispatch_blocked=True`;
- предварительно захваченный fence именно того же пользователя.

Далее CAS-переход fence и очистка выполняются в одном UoW. Ошибка очистки должна приводить к rollback как перехода fence, так и всех удалений.

## 3. Privacy revoke

`revoke_privacy_consent()`:
1. проверяет, что вызывающий UoW захватил fence пользователя;
2. применяет CAS-переход в `PRIVACY_REVOKE`;
3. удаляет те же пользовательские продуктовые и AI-данные, которые удаляла прежняя функция `commercial_storage.revoke_privacy_consent`;
4. удаляет reconciliation confirmations до удаления соответствующих AI request rows.

Сохраняются:
- payments;
- subscriptions и их auto-renew state;
- ExternalOperation records;
- Telegram payment inbox/evidence;
- необходимые audit/recovery records, не входящие в прежний список удаления.

Семантика отзыва не превращена в отмену подписки. Это отдельное действие.

## 4. Account close

`close_account()`:
1. требует `ACCOUNT_CLOSE` и заблокированный fence;
2. требует типизированный `AccountCloseCancellationReceipt`;
3. связывает receipt с тем же user_id;
4. для `SUCCEEDED` / `ALREADY_DISABLED` сверяет точный `initial_charge_id` с текущей локальной subscription, требует локальный `auto_renew=0`, а при наличии chain row требует `auto_renew='disabled'`;
5. для `NO_ACTIVE_SUBSCRIPTION` проверяет, что локальная подписка не active и не auto-renewing, а в provider-chain registry нет состояния `enabled` или `unknown`;
6. переводит fence в постоянное blocked-состояние `ACCOUNT_CLOSE`;
7. удаляет продуктовые данные и terms/privacy acceptance;
8. переводит локальную subscription в `cancelled`, `auto_renew=0`;
9. сохраняет payment ledger и ExternalOperation/audit evidence.

Receipt является внутренним typed handoff-контрактом. Его должен формировать только доверенный application orchestration слой после результата существующего cancellation workflow либо после отдельной проверки отсутствия active subscription. Сам DTO не является криптографическим доказательством и не должен конструироваться Telegram handler-ом из пользовательского ввода.

Внешняя Telegram-операция остаётся вне DB-транзакции. Нельзя удерживать SQLite/PostgreSQL transaction во время сетевого вызова. Если cancellation outcome UNKNOWN / IN_PROGRESS / NEEDS_REVIEW, receipt для финализации закрытия не выдаётся.

## 5. SQLite adapter

`SQLiteUserDataLifecycleCapability` использует:
- то же соединение, которое принадлежит `SQLiteTransactionSession`;
- тот же `SQLiteTransactionLockOrder`;
- существующий `SQLiteAuthorizationFenceCapability`;
- фиксированные allowlists таблиц для revoke и account close;
- параметризованные user_id значения.

Нет generic `execute(sql)` capability. Имена таблиц не поступают от пользователя. Отсутствие таблицы или другая ошибка приводит к исключению, а transaction manager выполняет rollback.

## 6. Тестовое покрытие

Добавлены сценарии:
- UoW и capability set предоставляют lifecycle capability;
- privacy revoke блокирует fence и удаляет продуктовые/AI rows;
- payment ledger, subscription и ExternalOperation сохраняются при privacy revoke;
- account close блокирует fence, удаляет account/product data, отменяет локальную подписку;
- payment ledger и ExternalOperation сохраняются после account close;
- lifecycle mutation запрещена до lock того же user fence;
- ошибка во время удаления откатывает fence transition и предыдущие удаления;
- cancellation receipt другого пользователя отклоняется;
- cancellation receipt с другим subscription charge отклоняется;
- ложный `NO_ACTIVE_SUBSCRIPTION` receipt отклоняется при active subscription;
- account close отклоняется, если локальная подписка отменена, но provider-chain state остаётся `unknown`;
- базовые A1 проверки read/write purpose, missing fence, consent read и UoW rollback сохранены.

Всего в `tests/test_user_data_uow.py` — 17 тестов; в `tests/test_user_data_uow_contracts.py` — 2 теста. Итого 19 тестов написано.

## 7. Что намеренно не входит в A2

- `bot.py` handlers не переведены на новый UoW;
- текущие `commercial_storage.revoke_privacy_consent` и `delete_account_data` не переключены и не удалены;
- account-close orchestration и создание receipt ещё не подключены к handler;
- обычные diagnostic/profile/task/reminder/expense writers ещё не переведены на fence;
- AI in-flight dispatch/delivery fencing не реализован;
- AI_REVOKE не использует общий boolean fence;
- no bootstrap/backfill, DDL, migrations, PostgreSQL adapter, production DB, Neon, Infrlo, Telegram API, CI, merge, PR или deploy.

Поэтому A2 создаёт и проверяет новый узкий persistence seam, но не закрывает полностью runtime privacy lifecycle. До миграции всех writers и переключения handlers старые пути остаются действующими и известные G338/G339 race windows не считаются устранёнными.

## 8. Проверка и ограничения

Тесты написаны, но не запускались. Локальный checkout недоступен; GitHub Actions quota ранее была исчерпана до 01.01.2027. Выполнена только статическая сверка исходников через GitHub connector. Это не pytest pass и не runtime verification.

Не заявляются успешный build, lint, pytest, PostgreSQL integration, production/Telegram verification.

Все изменения сделаны только в `integration/final-diagnostic-polling-postgres-2026-12-21`. Нет изменений `main`, merge, deploy, schema/DB writes или внешних действий.

## 9. Изменённые файлы

- `transaction_uow.py`
- `transaction_manager.py`
- `sqlite_user_data_capabilities.py`
- `sqlite_payment_capabilities.py`
- `tests/test_user_data_uow.py`
- `docs/generation-g342-user-data-lifecycle-uow-a2.md`
