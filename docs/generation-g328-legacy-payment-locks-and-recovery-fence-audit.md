# G328 — аудит legacy payment_user_locks и административного восстановления платежей

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `507ce2192cb1de8e08dd696c6c2861c71184be85`

## Область и метод

Проверены актуальные исходники ветки: `commercial_storage.py`, `commercial.py`, `payment_confirmation_service.py`, `payment_intent_service.py`, `sqlite_payment_capabilities.py`, `transaction_uow.py`, `transaction_manager.py`, `subscription_cancellation_service.py`, `bot.py`. Проверялись определения legacy-функций, фактические вызовы из runtime-модулей и SQL-границы административного восстановления.

Это статический аудит исходников. База данных, production, Telegram API и окружение Infrlo не проверялись. Тесты не запускались.

## Главный вывод

`payment_user_locks` сериализует ряд платёжных записей по `user_id`, но не заменяет `UserAuthorizationFence`. Legacy-функции могут корректно защищаться от параллельной платёжной записи и одновременно не иметь защиты от закрытия аккаунта или отзыва согласия.

Основной runtime-путь успешного платежа уже разделён на durable receipt и fenced settlement через `payment_confirmation_service.py`. Платёжный invoice flow использует `payment_intent_service.py`; возврат — `payment_refund_service.py`; отмена автопродления — `subscription_cancellation_service.py`. Их не следует смешивать с legacy-хранилищем без отдельной миграции и тестов.

## Подтверждённые legacy-вызовы из runtime

| Функция | Runtime-вызов | Наблюдаемая граница |
|---|---|---|
| `record_confirmed_payment_for_review` | `commercial.py::admin_payment_event_review` | Прямая транзакция с `payment_user_locks`; нет вызова fenced payment UoW |
| `prepare_payment_recovery_confirmation` | `commercial.py::admin_prepare_payment_recovery` | Создаёт операторское подтверждение; не выдаёт доступ |
| `claim_payment_recovery_confirmation` | `commercial.py::admin_confirm_payment_recovery` и renewal recovery handler | Меняет статус подтверждения; сама по себе не выдаёт доступ |
| `recover_confirmed_first_payment` | `commercial.py::admin_confirm_payment_recovery` | Создаёт/восстанавливает платёжную запись, intent, подписку и цепочку в одной транзакции; использует только `payment_user_locks` |
| `prepare_payment_renewal_recovery_confirmation` | `commercial.py::admin_prepare_payment_renewal_recovery` | Создаёт операторское подтверждение; не продлевает подписку |
| `recover_confirmed_renewal_payment` | `commercial.py::admin_confirm_payment_renewal_recovery` | Продлевает подписку и цепочку в одной транзакции; использует только `payment_user_locks` |
| `release_payment_recovery_confirmation` | обработчик первого восстановления после ошибки | Возвращает processing в pending при сохранённой review-записи |
| `record_orphan_star_payment_for_refund` | `commercial.py::admin_refund` | Создаёт refund-only ledger marker; использует `payment_user_locks`, не выдаёт подписку |
| `reconcile_payment_event_as_processed` | `commercial.py::admin_reconcile_payment_event` | Меняет статус inbox только после проверки уже существующего точного entitlement; не создаёт доступ |

## Критическая граница: восстановление доступа после revoke/delete

`revoke_privacy_consent(user_id)` и `delete_account_data(user_id)` удаляют `payment_recovery_confirmations`, но намеренно сохраняют `confirmed_payment_reviews`, `telegram_payment_events`, платёжный ledger и историю подписки. При удалении аккаунта текущая подписка помечается cancelled и auto_renew=0.

После этого администраторский сценарий восстановления может быть запущен заново: подготовка подтверждения читает сохранённые платёжные review/event данные, а `recover_confirmed_first_payment` повторно проверяет charge, event, intent и цепочку, затем может создать или активировать подписку. Для продления аналогично `recover_confirmed_renewal_payment` может изменить срок действующей подписки.

В этих двух функциях есть повторное чтение и блокировка `payment_user_locks`, но нет блокировки `user_authorization_fences`, проверки `dispatch_blocked` или проверки актуального privacy consent. Поэтому подтверждённый source-level риск: административное восстановление может повторно выдать/продлить платный доступ после revoke/delete, если сохранённые платёжные доказательства всё ещё удовлетворяют recovery-предикатам. Фактическое наличие таких записей в production не проверялось.

Это не доказывает, что любое восстановление после revoke/delete запрещено бизнес-правилами. Требуется явно определить политику: должно ли восстановление entitlement быть разрешено после отзыва согласия и после удаления аккаунта. До решения и реализации общего fence нельзя считать этот путь согласованным с G326.

## Дополнительный legacy путь: перевод события в ручную проверку

`admin_payment_event_review` вызывает `record_confirmed_payment_for_review` напрямую. Функция использует per-user lock, проверяет immutable event identity и при совпадающем invoice intent может записать строку `payments` со статусом `paid`, пометить intent как paid и создать запись `confirmed_payment_reviews`. Она не активирует подписку, но подготавливает доказательства, которые затем используются recovery-процедурами.

Этот путь не проходит через `review_telegram_payment_event` из fenced payment confirmation service. Поэтому он остаётся отдельной legacy write-boundary и должен быть включён в миграцию на общий payment UoW/fence, а не считаться уже защищённым из-за наличия `payment_user_locks`.

## Legacy-функции без подтверждённых runtime-вызовов

В проверенных runtime-модулях не найдено прямых вызовов следующих старых API; наличие определения не доказывает их использование в production:

- `create_payment_intent` — создание intent через старую транзакцию с `payment_user_locks`;
- `claim_payment_intent_for_checkout` — старый checkout claim;
- `activate_subscription` — старый прямой путь активации;
- `mark_payment_refund_pending` и `mark_payment_refunded` — старые отдельные стадии возврата;
- `mark_subscription_cancelled` и `sync_subscription_auto_renew` — старые прямые изменения подписки.

Основные runtime-потоки используют специализированные сервисы/Capabilities. Эти функции не удалялись: сначала требуется полный поиск ссылок, включая тесты, скрипты, динамические импорты и внешние операционные вызовы. Неиспользуемый код не удалять без отдельной проверки.

## Оценка по риску

1. **Высокий, требует решения до включения Generation Core:** first-payment и renewal recovery могут восстановить entitlement без Authorization Fence.
2. **Средний/высокий:** `record_confirmed_payment_for_review` напрямую изменяет payment ledger и intent, минуя fenced review UoW; сейчас это административная команда, а не обычный webhook путь.
3. **Ограниченный:** orphan refund marker и reconcile processed используют только payment lock, но не выдают entitlement. Их нужно учесть в границе платёжных записей; они не эквивалентны recovery-путям.
4. **Технический долг:** старые неиспользуемые API остаются доступными для случайного повторного подключения.

## Рекомендуемый порядок исправления

1. Зафиксировать отдельное бизнес-решение для восстановления после privacy revoke и account delete. Не выводить это решение из текущего поведения БД.
2. Ввести общий fenced payment recovery UoW: блокировка пользователя, проверка fence/политики восстановления, повторная проверка event/review/intent/chain и все изменения entitlement в одной транзакции.
3. Перевести `record_confirmed_payment_for_review` на fenced review capability, сохранив текущие side effects и идемпотентность.
4. Добавить регрессионные тесты на revoke/delete между подготовкой и подтверждением recovery, конкуренцию recovery с revoke/delete, повторное подтверждение и чужого владельца.
5. Только после этого решать судьбу старых прямых API: удалить либо оставить явно маркированные compatibility-only функции после полного поиска callers.
6. Не менять production/Neon/Infrlo, схему или миграции в рамках этого аудита. Это требует отдельного одобрения и проверяемого плана развёртывания.

## Что не менялось

- Не менялись Python-код и тесты.
- Не менялись схема, DDL, миграции или база данных.
- Не менялись Neon, Infrlo, Telegram API, production, CI или deployment.
- Не запускались GitHub Actions; тесты не запускались.
- Ветка не сливалась в main.


## Проверка существующего тестового покрытия

Проверены имена и содержимое целевых тестовых модулей на активной ветке: `tests/test_commercial_storage.py`, `tests/test_commercial_handlers.py`, `tests/test_postgres_integration.py`.

Имеются тесты на двухшаговое восстановление, повторную проверку цепочки после claim, atomicity, explicit auto-renew и отказ при конфликтующей/неподходящей подписке. Есть отдельный тест, подтверждающий, что privacy revoke сохраняет платёжные audit-записи и подписку. PostgreSQL integration suite также содержит тесты атомарного first-payment и renewal recovery.

В просмотренных тестовых модулях не обнаружены тесты на:
- recovery после `revoke_privacy_consent` или `delete_account_data`;
- гонку между подтверждением recovery и revoke/delete;
- запрет повторного entitlement при закрытом Authorization Fence;
- повторное восстановление после account-close tombstone.

Это вывод по целевым тестовым модулям и именам/сценариям найденных тестов, а не утверждение о полном отсутствии таких проверок во всём репозитории. Тесты не запускались.


## Уточнение по first-payment и renewal recovery (G330, 28.12.2026)

Предыдущая формулировка о возможности обоих recovery-путей вернуть entitlement после account delete была слишком широкой. Точная матрица вынесена в `docs/generation-g330-recovery-post-revoke-delete-policy-matrix.md`.

Кратко:
- после privacy revoke подписка остаётся active; оба recovery пути могут оставаться допустимыми без Authorization Fence. First-payment path может переписать auto-renew; renewal path может продлить активную подписку и переписать auto-renew;
- после account delete подписка переводится в cancelled. First-payment recovery может UPSERT-ом вернуть её в active при наличии валидного доказательства; renewal recovery требует текущую active subscription и поэтому после штатного delete не проходит свой предикат.

Таким образом, подтверждённый риск повторной активации после account delete относится к first-payment recovery. Для renewal подтверждены отсутствие fence и post-revoke риск, но не восстановление после cancelled account-close состояния.
