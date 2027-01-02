# G343 — A3: runtime integration of user-data lifecycle

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: source and regression tests authored; execution not verified.

## 1. Цель этапа

Подключить A2 lifecycle UoW к реальным Telegram-командам:
- `/revoke_privacy`;
- `/delete_me`;
- явное повторное принятие privacy consent через существующую кнопку.

Сохранить разделение локальных транзакций и внешнего Telegram-вызова. Не допускать нового разрешённого состояния fence при отсутствии/ошибке lifecycle операции.

## 2. Privacy revoke

`commercial_storage.revoke_privacy_consent()` больше не выполняет самостоятельный legacy SQL transaction. Она вызывает `USER_DATA` UoW и `revoke_privacy_consent_for_user()`.

Lifecycle capability:
1. проверяет user ID и timezone-aware timestamp;
2. при отсутствии fence создаёт только начальную запись version 0 с `dispatch_blocked=1`, никогда не создаёт разрешённый fence;
3. захватывает этот же fence;
4. запрещает перезаписывать уже начатый `ACCOUNT_CLOSE`;
5. переводит fence в `PRIVACY_REVOKE`;
6. удаляет разрешённые финансовые, диагностические, reminder и AI product rows в той же транзакции.

Payment ledger, subscription, ExternalOperation и Telegram payment evidence остаются сохранёнными. Подписка этой командой не отменяется.

## 3. Явное повторное согласие

`commercial_storage.accept_privacy_consent()` переведена на тот же UoW.

В одной транзакции:
- создаётся только blocked version-0 fence, если старой записи ещё нет;
- проверяется, что аккаунт не находится в `ACCOUNT_CLOSE`;
- при необходимости выполняется `AUTHORIZED_RESTORE`;
- записывается/обновляется versioned privacy acceptance.

Повторное согласие после `PRIVACY_REVOKE` восстанавливает разрешённый доступ только после явного пользовательского действия. Закрытие аккаунта необратимо через обычную кнопку согласия.

## 4. Account close — двухфазный runtime flow

### Фаза 1: до внешнего вызова

После подтверждения `УДАЛИТЬ` handler вызывает `begin_account_close()`.

Одна транзакция:
- создаёт blocked fence, если он отсутствовал;
- переводит его в `ACCOUNT_CLOSE`;
- немедленно удаляет privacy acceptance, поскольку пользователь явно запросил закрытие;
- сохраняет финансовые данные до подтверждения внешней отмены.

Повторный вызов идемпотентен по состоянию fence и также гарантирует отсутствие privacy acceptance.

### Фаза 2: отмена и финализация

После commit первой фазы handler читает точную активную subscription и соответствующую provider-chain запись.

- Если активной подписки нет, финализация требует `NO_ACTIVE_SUBSCRIPTION` и проверяет, что ни одна цепочка не имеет состояния `enabled` или `unknown`.
- Если локальная подписка и provider chain уже подтверждённо disabled, используется typed `ALREADY_DISABLED` receipt.
- В остальных допустимых случаях используется существующий unified cancellation service.
- Внешний Telegram-вызов выполняется вне DB transaction.
- Только `SUCCEEDED` или подтверждённый `ALREADY_DISABLED` дают receipt для локального удаления.
- `UNKNOWN`, `IN_PROGRESS`, `NOT_FOUND`, `NEEDS_REVIEW`, несовпадение chain или ошибка хранения оставляют данные на месте и fence заблокированным.

После успешной отмены `finalize_account_close()` повторно блокирует/проверяет fence, сверяет owner, точный charge ID, локальный auto-renew и точную provider-chain запись со статусом `disabled`, затем удаляет продуктовые данные и переводит subscription в `cancelled`. Payment ledger и ExternalOperation сохраняются.

### Специальный cancellation actor

Добавлен `CancellationActorKind.ACCOUNT_CLOSE`. Он разрешён только при одновременно выполненных условиях:
- actor ID совпадает с владельцем подписки;
- Authorization Fence заблокирован;
- причина fence строго `ACCOUNT_CLOSE`.

Только этот protective cancellation flow может резервировать и подтверждать отключение автопродления под account-close fence. Обычный USER/ADMIN cancellation не получает такого обхода. T1/T2/T3 и повторная проверка exact subscription snapshot сохранены; неизвестные операции не redispatch-ятся вслепую.

## 5. Backend boundary

Lifecycle runtime manager сейчас использует существующий SQLite transaction adapter и тот же `SQLITE_DB_PATH`, что и storage layer.

При `STORAGE_BACKEND=postgres` lifecycle-команды fail closed с явной ошибкой: PostgreSQL User Data UoW adapter ещё не реализован. Не выполняется скрытый fallback на SQLite.

Это source-only интеграция; PostgreSQL activation и production DB не менялись.

## 6. Регрессионные тесты

В `tests/test_user_data_uow.py` — 29 тестов, включая:
- blocked-only fence bootstrap для legacy user;
- privacy revoke через реальный storage wrapper;
- запрет privacy revoke поверх ACCOUNT_CLOSE;
- двухфазное account close;
- немедленное удаление privacy acceptance при начале закрытия;
- точный owner/charge/provider-chain validation;
- rollback и сохранение данных при unknown/missing provider chain;
- повторное согласие и атомарный `AUTHORIZED_RESTORE`;
- запрет восстановления закрытого аккаунта;
- fail-closed при отсутствии PostgreSQL adapter.

В `tests/test_subscription_cancellation_service.py` — 25 тестов, включая:
- protective cancellation при заблокированном `ACCOUNT_CLOSE`;
- запрет обычному USER actor обходить этот fence;
- запрет ACCOUNT_CLOSE actor использовать другой blocked fence reason;
- сохранение RUNNING/UNKNOWN/NEEDS_REVIEW без слепого повторного внешнего вызова.

В `tests/test_commercial_privacy_gate.py` — 5 тестов; добавлены проверки запрета paid follow-up без privacy consent и при ошибке проверки согласия.

Всего в трёх указанных тестовых файлах написано 60 тестов. Это количество тестовых функций, а не число успешно пройденных тестов.

## 7. Что остаётся вне A3

- Python tests не запускались; RED/GREEN runtime подтверждения нет.
- PostgreSQL lifecycle adapter отсутствует.
- Другие пользовательские writers и read paths ещё не все используют общий UoW.
- G339: `_require_paid_followup` теперь проверяет privacy consent до entitlement lookup. Но проверка согласия и последующее чтение/изменение продуктовых данных пока не объединены в один UoW; конкурентное окно между проверкой и использованием данных остаётся.
- AI in-flight dispatch/delivery и отдельный `AI_REVOKE` lifecycle не реализованы.
- Reminder worker delivery race и глобальная single-worker гарантия не закрыты.
- Legacy `delete_account_data()` оставлена без удаления; обработчик `/delete_me` больше не вызывает её. Остальные возможные callers требуют отдельной проверки.
- Нет DDL, миграций, bootstrap/backfill запуска, PostgreSQL, Neon, Infrlo, CI, Telegram production call, merge или deploy.

## 8. Проверка

Изменения сверены статически через GitHub connector. GitHub Actions не запускались из-за ранее исчерпанной квоты до её сброса 01.01.2027; локальный checkout недоступен. Поэтому не заявляются успешный pytest, build, lint или runtime test.

## 9. Изменённые файлы

- `bot.py`
- `commercial_storage.py`
- `transaction_uow.py`
- `sqlite_user_data_capabilities.py`
- `subscription_cancellation_service.py`
- `commercial.py`
- `tests/test_user_data_uow.py`
- `tests/test_subscription_cancellation_service.py`
- `tests/test_commercial_privacy_gate.py`
- `docs/generation-g343-a3-runtime-user-data-lifecycle.md`
