# G326 — контракт внедрения жизненного цикла Authorization Fence

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Тип изменения: документация и архитектурная спецификация. Runtime, тесты, SQL/DDL, БД и production не изменялись.

## 1. Зачем нужен отдельный пакет

G325 выявил отсутствие runtime bootstrap для `user_authorization_fences`. Дополнительная сверка показала, что недостаточно просто добавить `INSERT` в обработчик согласия: текущий transaction manager предоставляет fence только в purpose-bound платёжных UoW, а обычные writers финансовых данных используют независимые `get_db()` соединения и commits.

Чтобы закрыть TOCTOU-гонки, нужно внедрить общий fenced user-data transaction boundary, а не добавить разрозненные проверки согласия.

## 2. Текущий код и границы

Подтверждено в текущей ветке:

- `bot.py::cmd_accept_privacy` вызывает `commercial_storage.accept_privacy_consent(user_id)`.
- `commercial_storage.accept_privacy_consent` делает UPSERT в `privacy_acceptances`, не создаёт и не переводит authorization fence.
- `bot.py::confirm_privacy_revoke` вызывает `revoke_privacy_consent`; та удаляет согласие и продуктовые данные одной обычной DB-транзакцией, но не блокирует fence.
- `bot.py::persist_progress` сначала проверяет согласие в handler, затем вызывает `storage.save_progress` в отдельной транзакции.
- `commercial.py::_ensure_premium_plan_for_payment` вызывает `add_plan_tasks`; тот отдельно проверяет payment и active subscription и пишет план/задачи без проверки согласия или fence.
- `TransactionManager.payment_unit_of_work` и специальные payment UoW дают `AuthorizationFenceCapability`, но не предоставляют общий product-data capability.
- `SQLiteAuthorizationFenceCapability` умеет только читать/переходить существующую строку. Отсутствующая строка приводит к fail-closed; bootstrap API отсутствует.
- В SQL-схеме version 0 разрешена только в blocked состоянии. Это подходящая безопасная исходная точка, но runtime её не создаёт.

## 3. Целевой принцип

**Любая запись пользовательских финансовых данных и отзыв/удаление должны сериализоваться через один и тот же fence внутри одной физической транзакции.**

Порядок для всех user-data writers:
1. открыть write UoW;
2. захватить/прочитать fence для одного user_id;
3. проверить, что dispatch не заблокирован и актуальное согласие действительно;
4. выполнить бизнес-запись в том же соединении;
5. commit один раз.

Порядок revoke/delete:
1. открыть тот же write UoW;
2. захватить тот же fence;
3. выполнить CAS-переход в blocked состояние;
4. удалить продуктовые данные и согласие в той же транзакции;
5. commit один раз.

Если writer получил fence первым, revoke ждёт и удаляет результат после writer commit. Если revoke получил fence первым, следующий writer видит blocked fence и отказывает. Не должно существовать третьего варианта, когда writer проходит consent-check до revoke и пишет после удаления.

Внешние вызовы (Telegram, AI provider и другие) никогда не выполняются внутри DB-транзакции. Для in-flight AI требуется отдельный request-generation/cancellation protocol: fence не может физически остановить уже отправленный запрос, но должен запрещать доставку результата и корректно сохранять settlement evidence.

## 4. Bootstrap и явное согласие

### Новый пользователь

Безопасный lifecycle:
1. при первом явном принятии текущей версии уведомления открыть purpose-bound user-data UoW;
2. создать fence только в начальном состоянии version=0, blocked=true, reason=NULL;
3. в той же транзакции прочитать/захватить fence;
4. выполнить CAS-переход с expected_version=0 и reason=AUTHORIZED_RESTORE, dispatch_blocked=false;
5. записать `privacy_acceptances` с точной версией и timestamp;
6. commit.

Нельзя создавать сразу unblocked row без сохранения перехода/версии. Нельзя считать `/start`, открытие уведомления, `/accept_privacy` или отправку произвольного текста согласием. Текущий handler уже требует отдельное нажатие/сообщение, этот пользовательский барьер нужно сохранить.

### Пользователь с действующим consent, но без fence

Fail closed. Не создавать автоматически unblocked fence только по факту наличия строки согласия, пока не утверждён отдельный backfill policy и не проверена история происхождения consent. Безопасный путь на текущем этапе — запросить повторное явное согласие и провести штатный bootstrap в той же транзакции.

### Повторное согласие после revoke

В одной транзакции:
- проверить текущую версию уведомления;
- получить существующую blocked fence;
- CAS-переход с актуальной expected_version в AUTHORIZED_RESTORE;
- записать новое явное согласие;
- commit.

Повторный callback/дубликат не должен увеличивать authorization_version без нового события согласия. Требуется явная идемпотентность по версии согласия/идентификатору события.

## 5. Отзыв и удаление аккаунта

### Отзыв privacy consent

В одной транзакции:
- fence -> PRIVACY_REVOKE, blocked=true;
- удалить privacy_acceptances и все product/AI данные, которые сейчас удаляет `revoke_privacy_consent`;
- сохранить payment ledger, subscription, ExternalOperation и необходимые audit/recovery evidence в соответствии с retention policy.

Отзыв согласия не отменяет Telegram subscription. Текущая пользовательская коммуникация уже это сообщает; сохранить её семантику.

### Удаление аккаунта

Внешняя отмена автопродления остаётся отдельной операцией вне DB-транзакции и должна завершиться подтверждённым терминальным результатом до локального удаления. Затем локальная транзакция:
- fence -> ACCOUNT_CLOSE, blocked=true;
- удалить продуктовые данные и consent;
- сохранить разрешённые финансовые/платёжные evidence;
- пометить локальную подписку cancelled/auto_renew=0.

Fence row не удаляется: она является постоянным tombstone/dispatch barrier. Нельзя при удалении сбрасывать её в version=0 или удалять строку, иначе отсутствие строки и последующее bootstrap могут открыть dispatch.

## 6. AI revoke: обнаружена неоднозначность модели

Текущая `AuthorizationFenceReason.AI_REVOKE` переводит единый boolean `dispatch_blocked` в true. Платёжный reserve, T2 settlement, cancellation/refund используют тот же fence. Поэтому если применить AI_REVOKE к этой общей строке, можно заблокировать не только AI provider dispatch, но и платёжные операции пользователя.

До реализации нужно выбрать и закрепить одну из моделей:
- **A. Раздельные scope fences:** общий product/payment dispatch fence плюс отдельный AI-consent/request fence.
- **B. Scoped capability checks:** fence хранит отдельные блокировки по operation scope, а payment UoW проверяет только PAYMENT/CANCELLATION/REFUND, AI UoW — AI.
- **C. Не использовать общий AuthorizationFence для AI revoke:** AI revoke опирается на отдельный durable AI request state/generation fence, общий fence остаётся для закрытия/отзыва всего финансового контекста.

Нельзя без проверки использовать текущий глобальный boolean для выборочного AI revoke. До решения не переводить общий fence в AI_REVOKE в runtime.

## 7. Минимальный интерфейс следующего implementation packet

Не расширять платёжный UoW до универсального raw SQL доступа. Добавить отдельную узкую композицию:

- `UserDataComposedUnitOfWork`: один user_id, один transaction owner;
- `UserDataAuthorizationCapability`: bootstrap blocked row, lock/read, CAS transition;
- `UserDataConsentCapability`: read/write current privacy consent внутри той же транзакции;
- специализированные capabilities для progress, snapshots, action plans/tasks/reminders и revoke/delete, без выдачи raw connection;
- purpose allowlist отдельно от PAYMENT/REFUND; capability set зависит от purpose;
- SQLite backend implementation с тем же `BEGIN IMMEDIATE` serialization; будущий PostgreSQL adapter обязан иметь row-level locking и ту же семантику.

Не вводить общий `execute(sql)` capability и не отдавать raw connection handler-ам.

## 8. Порядок реализации тонкими срезами

1. **Contract + tests:** новые Protocol/DTO/purpose, проверка runtime structural contracts, fail-closed отсутствующей fence.
2. **SQLite bootstrap/consent UoW:** создание blocked fence и явное разрешение только в одной транзакции с consent; тесты нового пользователя, duplicate consent, stale version, отсутствующей строки.
3. **Revoke/delete UoW:** CAS блокировка + очистка в одной транзакции; тесты сериализации двух SQLite connections.
4. **Diagnostic writers:** `save_progress`, завершение диагностики, snapshots/answers; тесты revoke-vs-write.
5. **Post-payment plan:** `add_plan_tasks` и premium plan creation через fenced product UoW; тест гонки revoke-vs-plan-write.
6. **Остальные product writers/workers:** tasks, reminders, expense breakdown, financial history, AI request/delivery.
7. **Payment regression:** reserve/T1/T2/cancel/refund после consent, revoke, account close; убедиться, что ни один payment путь не получил обход fence.
8. Полный suite, интеграционные тесты на фактическом SQLite backend, затем отдельная проверка PostgreSQL adapter до любого production переключения.

Каждый срез начинается с regression test. Пока Actions quota исчерпана и локальный clone недоступен, новые behavioral commits нельзя объявлять проверенными. Допустимо подготовить тесты/код source-only, но статус verification остаётся NOT RUN до доступного запуска.

## 9. Явные запреты/неизменяемые границы

В этом документальном пакете не выполнялись:
- DDL, миграции и schema changes;
- backfill/seed/DB writes;
- production/Neon/Infrlo/Telegram API изменения;
- включение PostgreSQL;
- deployment, restart, merge в main или PR.

Требуют отдельного решения:
- policy backfill существующих пользователей с consent, но без fence;
- scope модель AI_REVOKE;
- политика retention для payment/recovery/audit evidence;
- разрешение на schema changes, если выяснится, что текущей таблицы недостаточно для scoped fences.

## 10. Источники статической проверки

- `user_authorization_fence.py`: `c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a`
- `sqlite_payment_capabilities.py`: `320371cc5131a41f5d48c3d5c6512cd159594cad`
- `transaction_uow.py`: `6a6527887535e2a2394b271caeb69f9b159572bf`
- `transaction_manager.py`: `cb8dde2a3565778e907ffcfea73b659218c97880`
- `sqlite_transaction_session.py`: `1f75c09336712a8a109b81fe7016c1074fa8e522`
- `commercial_storage.py`: `209d2aaf2858d81439527bbad030ef3b50dc667`
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`
- `bot.py`: `18057f282779b09f4dee41a8a7f896c329f1f01d`
- `commercial.py`: `948ea988934975843c8b161efb2c98e0650be6ab`
- `migrations/sqlite_external_operation_schema_v1.sql`: `595e2cf9d5819cd241e8cb9de8fdf0a53b279624`

