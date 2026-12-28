# G325 — bootstrap authorization fence и блокировка платежного контура

Дата аудита: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Тип изменения: только документация. Код, схема БД, миграции, production, Neon, Infrlo и Telegram API не изменялись.

## 1. Вывод

**В текущем исходном коде ветки не найден runtime-путь, который создаёт или восстанавливает строки `user_authorization_fences`.** При этом платёжные операции требуют существующую строку fence и работают fail-closed при её отсутствии.

Следствие: если в фактической рабочей БД строки для пользователя не были созданы отдельной ручной процедурой вне репозитория, пользователь не сможет пройти резервирование платёжного счёта или T2 settlement. Это не предположение о фактической production-БД: её содержимое в рамках аудита не читалось.

Это блокер готовности платежей, пока не доказано наличие корректных fence-записей для всех нужных пользователей и документированного lifecycle их создания/разблокировки.

## 2. Доказательства в исходниках

### 2.1. Миграция только создаёт пустую таблицу

`migrations/sqlite_external_operation_schema_v1.sql` (blob SHA `595e2cf9d5819cd241e8cb9de8fdf0a53b279624`) содержит `CREATE TABLE user_authorization_fences` и ограничения значений:
- версия 0 допустима только при `dispatch_blocked=1` и `reason IS NULL`;
- `authorized_restore` допускает `dispatch_blocked=0`;
- `privacy_revoke`, `ai_revoke`, `account_close` требуют `dispatch_blocked=1`.

В этом SQL-файле нет `INSERT INTO user_authorization_fences`, seed-процедуры или начального набора пользователей. В каталоге `migrations/` активной ветки находятся только SQL-схема ExternalOperation и её SHA-256 receipt.

### 2.2. Отсутствующая строка блокирует платёж

`sqlite_payment_capabilities.py` (blob SHA `320371cc5131a41f5d48c3d5c6512cd159594cad`):
- `SQLiteAuthorizationFenceCapability._read(user_id)` выбирает строку по user_id;
- если строки нет, выбрасывает `AuthorizationFenceConflict("authorization fence is missing; dispatch is blocked")`;
- capability не создаёт строку автоматически.

`payment_intent_service.py` (blob SHA `cbf8202fc7674f1ccae1d7b6e4d13af1ade4d345`) вызывает `_lock_payment_user` при резервировании, claim и завершении invoice operation. `_lock_payment_user` первым действием вызывает `uow.authorization_fence.lock_authorization_fence(user_id)`. Поэтому отсутствие строки останавливает создание/обработку платёжной операции до обращения к Telegram.

`payment_confirmation_service.py` (blob SHA `453431e31a6a91da407a5613e6f94337d323104e`) также вызывает `lock_authorization_fence` перед T2 settlement. Отсутствующая строка приводит к исключению; durable T1 receipt остаётся в inbox, а entitlement не активируется.

### 2.3. Переход в authorized_restore не подключён к пользовательскому lifecycle

`user_authorization_fence.py` (blob SHA `c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a`) определяет чистую модель переходов, включая `AUTHORIZED_RESTORE`.

`SQLiteAuthorizationFenceCapability.transition_authorization_fence` реализует compare-and-swap UPDATE существующей строки. Он не вставляет отсутствующую строку.

Статический поиск по Python-файлам активной ветки обнаружил вызов/реализацию `transition_authorization_fence` только в capability/контракте и тестовых проверках. В runtime-модулях не обнаружены:
- `INSERT INTO user_authorization_fences`;
- вызов `AuthorizationFenceTransition(...)`;
- вызов перехода с `AuthorizationFenceReason.AUTHORIZED_RESTORE`;
- интеграция создания/разблокировки fence с принятием privacy consent.

### 2.4. Тестовые фикстуры создают fence вручную

Тесты `tests/test_payment_confirmation_service.py` (blob SHA `1a53bfd8c17e76b7067e9ac54cd58ee130ce48b0`) и `tests/test_payment_intent_service.py` (blob SHA `b9f6c4b3ae596e48c4b0aca1a6ebd18e8d2f3e3c`) прямо вставляют строку со значениями `authorization_version=1`, `dispatch_blocked=0`, `reason='authorized_restore'`.

Отдельные тесты удаляют эту строку и проверяют fail-closed поведение. Это подтверждает контракт отсутствующей строки, но не подтверждает bootstrap в реальном приложении.

## 3. Backend boundary

`storage.py` поддерживает выбор SQLite/PostgreSQL для legacy storage. Но `payment_confirmation_service._connection_factory` явно выбрасывает ошибку, если `_backend() != "sqlite"`, с сообщением, что WP-B3 пока требует утверждённый SQLite payment adapter.

Следовательно, текущий T1/T2 payment service в этой ветке не является PostgreSQL-адаптером. Не считать, что включение `STORAGE_BACKEND=postgres` автоматически переносит payment settlement на PostgreSQL.

## 4. Что нужно сделать до включения платежей

Отдельный implementation packet должен определить и покрыть тестами:

1. **Bootstrap:** в какой разрешённой транзакции создаётся fence для нового пользователя; начальное состояние должно соответствовать контракту и не открывать dispatch до явного согласия.
2. **Consent grant:** атомарный переход существующей строки в `AUTHORIZED_RESTORE` только после явного актуального согласия; повторное согласие должно быть идемпотентным или иметь чёткую версионную семантику.
3. **Consent revoke / account close:** атомарный переход в заблокированное состояние вместе с удалением пользовательских данных и блокировкой всех writers.
4. **Existing users:** безопасная процедура для пользователей, у которых строка отсутствует; нельзя автоматически считать отсутствие строки доказательством согласия.
5. **Payment path:** доказать, что reserve, claim, T2 settlement, cancellation и refund используют один и тот же fence lifecycle и согласованный порядок транзакций.
6. **Recovery:** предусмотреть безопасный ручной/автоматический путь для уже сохранённых T1 inbox событий, оставшихся в `received` или `needs_review` из-за отсутствующей строки. Не запускать повторные платежи и не создавать повторные счета.
7. **Verification:** тесты на нового пользователя, существующего пользователя без строки, явное согласие, отзыв согласия, удаление аккаунта, одновременные операции и восстановление после ошибки.

Не решать это автоматическим `INSERT ... ON CONFLICT DO UPDATE SET dispatch_blocked=0`: такой fallback превратил бы отсутствие доказательства согласия в разрешение на платёжный dispatch.

## 5. Ограничения

- Не читалась фактическая production-БД, поэтому наличие вручную созданных fence rows не подтверждено и не опровергнуто.
- Не запускались тесты и GitHub Actions. Ветка проверена статически через чтение файлов; Actions quota остаётся исчерпанной до 01.01.2027, локальный clone ранее не удавался из-за DNS.
- Не выполнялись DDL, миграции, bootstrap, seed, DB writes, production/Neon/Infrlo изменения, Telegram API, deploy, merge или PR.

**Статус:** блокер платёжной готовности по исходникам; требуется отдельный согласованный lifecycle/bootstrap implementation и проверка фактической БД до включения продаж.
