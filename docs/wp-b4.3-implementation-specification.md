# WP-B4.3 — спецификация реализации отмены автопродления

Статус: **техническая спецификация; архитектурные решения C1–C6 утверждены 25.12.2026**.

Репозиторий: `golenkov011/anti-poverty-bot`  
Рабочая ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`

Связанный архитектурный контракт: `docs/wp-b4.3-subscription-cancellation-external-operation-contract.md`.

Этот документ декомпозирует реализацию и критерии приёмки. Он **не разрешает** изменение исходного кода, тестов, SQL/DDL, миграций, БД/Neon/Infrlo, secrets, production, Telegram live state, deployment/restart или merge. Для каждого такого действия требуется отдельное явное разрешение владельца.

## 1. Цель и критерий результата

Пользовательская и административная отмена Telegram Stars auto-renew должны проходить через один application service и одну state machine `ExternalOperation`.

Внешний Telegram вызов выполняется только после durable reservation и успешного перехода операции в `RUNNING`. Локальная финализация результата выполняется атомарно и только для точной подписочной цепочки.

Критерий результата: ни повтор команды, ни параллельный handler, ни timeout, ни устаревший lease не могут привести к слепому повторному внешнему вызову или изменению соседней цепочки.

## 2. Зависимости и предварительные условия

До реализации проверить по исходникам и тестовым контрактам:

1. WP-A2 transaction manager, SQLite UoW и capabilities.
2. WP-B2 PaymentIntent/ExternalOperation coordinator, HMAC keyring, alias lookup и fingerprint schema.
3. WP-B4.1 AuthorizationFence matrix, включая F1/F2.
4. WP-B4.2 durable subscription update inbox, per-chain sequence policy и typed evidence.
5. Существующие методы чтения subscription/chain и их реальные ограничения уникальности.

Если требуемая capability, типизированная ошибка или доказательство lease отсутствуют, не обходить это raw SQL, connection или legacy helper. Сначала подготовить отдельное узкое архитектурное дополнение и запросить решение владельца.

WP-B2 test suite в текущем известном состоянии подготовлен, но запуск не подтверждён. До интеграционной приёмки необходимо получить фактический результат тестов на доступном штатном runtime; не считать статический аудит заменой запуска.

## 3. Реализационные пакеты

### WP-B4.3.1 — типизированный контракт и identity

Добавить узкие типы/контракты для отмены:

- request: точный user ID, исходный Telegram charge ID, actor context (user/admin), подтверждение административной процедуры при необходимости;
- operation identity: `PAYMENT / telegram / telegram_subscription_auto_renew_cancel`;
- reference kind: `telegram_subscription_chain_cancel`;
- fingerprint: только стабильные подтверждённые атрибуты exact chain и действие `disable_auto_renew`;
- aliases: все активные и retained HMAC key versions через существующий keyring;
- audit actor reference: необратимый hash, без открытых Telegram ID.

Запрещено включать изменяемые поля `auto_renew`, `expires_at` и текущий статус в fingerprint. Raw charge ID, HMAC key, alias, lease token и operation internals не должны попадать в пользовательские сообщения или обычные логи.

При конфликте alias → разные operation IDs, неоднозначной цепочке или несовпадении fingerprint — fail closed и review.

### WP-B4.3.2 — единый cancellation application service

Создать один сервис для user/admin flows. Разница между callers ограничивается проверкой полномочий, actor context и текстом ответа.

Транзакционные фазы:

**T1 — reserve**
1. Открыть purpose-bound PAYMENT UoW.
2. Получить AuthorizationFence lock.
3. При отсутствующей fence — fail closed; при blocked fence — запрет новой отмены.
4. Получить Payment scope lock только после fence.
5. Повторно прочитать и проверить ровно одну active subscription и ровно одну chain для user + исходного charge ID.
6. Проверить, что auto-renew включён и обе записи согласованы.
7. Подготовить ExternalOperation и aliases атомарно.
8. Commit.

**T2 — claim**
1. Новый PAYMENT UoW.
2. AuthorizationFence → Payment scope.
3. Проверить, что dispatch не заблокирован.
4. Claim exact operation с lease/fencing.
5. Перевести CLAIMED → RUNNING.
6. Commit.

**External call**
- Вызвать `edit_user_star_subscription(..., is_canceled=True)` ровно один раз для данной попытки и только после commit T2.
- Никаких открытых DB-транзакций во время сетевого вызова.
- `True` — кандидат на подтверждённый успех.
- `False`, timeout, disconnect, отмена coroutine, 5xx и неопределённое исключение — `UNKNOWN`, если нет отдельного доказательства `NO_EFFECT_CONFIRMED`.

**T3 — finalize**
1. Новый PAYMENT UoW.
2. AuthorizationFence → Payment scope.
3. Проверить operation ID, lease token, fencing version и допустимый текущий статус.
4. Для ранее начатой операции разрешить только локальную фиксацию подтверждённого результата при blocked fence; отсутствие fence остаётся fail closed.
5. При подтверждённом успехе обновить ровно одну строку subscriptions и ровно одну строку chain, отключив только auto-renew.
6. В той же транзакции завершить ExternalOperation как SUCCEEDED и записать audit.
7. При UNKNOWN не менять локальное состояние подписки/цепочки и не утверждать, что отмена произошла.
8. Commit; при любой ошибке атомарно откатить все локальные изменения.

Сохранить без изменений оплаченный `expires_at`, entitlement/access, статус доступа, payment ledger и историю платежей.

### WP-B4.3.3 — подключение handlers

Перевести `/cancel_subscription` и административный `/confirm_cancel_chain` на общий сервис.

- Оставить проверку ADMIN_TELEGRAM_ID и двухшаговое административное подтверждение.
- Проверка административного подтверждения должна быть привязана к exact user/chain/charge ID и ограничена сроком действия.
- Legacy `subscription_cancel_confirmations` не должна оставаться параллельной state machine внешней отмены.
- Не удалять таблицу и не выполнять DDL в этом пакете; физическое удаление legacy структуры — отдельное решение/миграция.
- Повторная команда при RUNNING/UNKNOWN/NEEDS_REVIEW не должна инициировать новый Telegram вызов.
- Сообщения пользователю не должны раскрывать operation ID, alias, lease/fencing и внутренние причины.

### WP-B4.3.4 — verifier и reconciliation incoming canceled

Создать отдельный узкий verifier для связи durable `BotSubscriptionUpdated(state='canceled')` с существующей cancellation ExternalOperation.

Verifier обязан доказать:
- exact bot identity + update ID receipt;
- exact user;
- exact subscription chain и invoice reference;
- exact operation identity/provider/reference hash;
- отсутствие sequence/order conflict по утверждённой O2 policy;
- соответствие события ожидаемому desired effect.

Только verifier выпускает typed `VerifiedExternalOperationEvidence`. Handler не может создавать это доказательство сам.

Reconciliation выполняется отдельным purpose-bound UoW с ExternalOperation capability. При blocked AuthorizationFence разрешена только узкая локальная reconciliation по F2; никаких Telegram вызовов. Если evidence неполно, неоднозначно или конфликтует — оставить UNKNOWN/NEEDS_REVIEW.

`NO_EFFECT_CONFIRMED` должен выдаваться только отдельным проверяемым источником доказательства. Отсутствие update, истечение lease или отсутствие локального изменения не являются таким доказательством.

### WP-B4.3.5 — тесты

Подготовить изолированные тесты с временной SQLite DB и поддельным Telegram API. Не использовать production DB, реальные Telegram вызовы или secrets.

Обязательные группы:

1. Identity/fingerprint: exact chain, HMAC rotation, alias collision, mismatch.
2. AuthorizationFence: missing, unblocked, blocked; порядок fence → payment lock.
3. Atomic reservation: операция и audit/aliases создаются вместе; rollback не оставляет частичную запись.
4. Dispatch: Telegram вызывается только после durable RUNNING и вне транзакции.
5. Outcomes: True, False, timeout, disconnect, coroutine cancellation, 5xx, definitive no-effect evidence.
6. Idempotency: повторная user command, admin/user race, duplicate operation, parallel claim.
7. Lease/fencing: stale lease не финализирует новую попытку; истёкший RUNNING становится UNKNOWN без автоматического dispatch.
8. Atomic finalize: chain и subscription обновляются обе или ни одна; ровно одна строка каждой.
9. Preservation: expires_at, entitlement, payment ledger, history и соседние chains не изменяются.
10. Incoming update: exact canceled evidence, duplicate receipt, stale/out-of-order, ambiguous chain, blocked-fence local reconciliation.
11. Privacy: actor audit содержит только hash; секреты и raw charge ID отсутствуют в обычных логах.
12. Legacy admin flow: двухшаговое подтверждение сохраняется, legacy storage не управляет второй state machine.

Тесты должны проверять и положительные, и отрицательные исходы. Для UNKNOWN явно проверять отсутствие второго внешнего вызова.

### WP-B4.3.6 — аудит и приёмка

После реализации:
- статически проверить все call sites обоих handlers и отсутствие обходных legacy dispatch paths;
- проверить lock order, UoW ownership, transaction boundaries и отсутствие сетевых вызовов внутри транзакций;
- выполнить разрешённый тестовый набор на штатном runtime и зафиксировать точные команды/результаты;
- проверить, что не менялись SQL/DDL, БД, secrets, production и Telegram live state, если такие изменения отдельно не разрешены;
- подготовить итоговый diff/commit report и перечень оставшихся рисков.

## 4. Сценарии приёмки — обязательные инварианты

1. Нет AuthorizationFence → нет нового dispatch.
2. Blocked AuthorizationFence → нет нового dispatch.
3. Payment scope lock до AuthorizationFence невозможен.
4. Только один внешний вызов для одной попытки.
5. False/timeout/unknown exception → UNKNOWN, без слепого повтора.
6. Повтор после UNKNOWN возможен только после verifier-issued NO_EFFECT_CONFIRMED.
7. SUCCEEDED означает подтверждённый результат и атомарно синхронизированные локальные записи.
8. Ни один сбой финализации не оставляет только одну из двух локальных записей обновлённой.
9. Ни один stale lease/fencing token не может завершить текущую операцию.
10. Входящий `canceled` update не может подтвердить другую цепочку или операцию; если он подтверждает только целевое состояние, но не авторство нашего API-вызова, соответствующая ExternalOperation переводится в `NEEDS_REVIEW`, не в `SUCCEEDED`.
11. При blocked fence incoming canceled reconciliation меняет только auto-renew; не меняет expiry, entitlement, ledger и историю.
12. Административный и пользовательский пути используют один cancellation service.
13. Legacy confirmation storage не является второй state machine.
14. Audit actor reference не содержит открытый Telegram ID.
15. Никакие соседние подписочные цепочки не затрагиваются.

## 5. Порядок выполнения и точки остановки

Рекомендуемый порядок: 3.1 → 3.2 → 3.3 → 3.4 → 3.5 → 3.6.

После каждого пакета — статический diff review и проверка границ. Если выясняется необходимость новой capability, миграции, изменения schema fingerprint, новых статусов или изменения ранее утверждённого WP-B4.1/WP-B4.2 поведения, остановиться и вынести отдельное решение владельцу.

## 6. Явно исключено

Без отдельного разрешения запрещено:
- выполнять SQL/DDL или миграции;
- менять БД/Neon/Infrlo или production;
- менять secrets/environment;
- отправлять реальные запросы Telegram;
- включать/перезапускать polling или production worker;
- менять deployment, CI workflow или обходить лимиты GitHub Actions;
- выполнять merge или закрывать PR;
- менять сроки хранения receipts/review evidence (R1 остаётся отложенным до WP-B6).

## 7. Разрешение

C1–C6 утверждены владельцем проекта 25.12.2026. **Реализация WP-B4.3, подготовка/запуск тестов, SQL/DDL и любые изменения окружения требуют отдельных явных разрешений с определённой границей.**


## 8. Дополнение: утверждённая capability и ход реализации

25.12.2026 владелец отдельно утвердил узкое архитектурное дополнение: `SubscriptionCancellationCapability`.

Контракт:
- `get_cancellation_snapshot(user_id, initial_charge_id)` возвращает только одну согласованную активную paid-chain вместе с точной активной subscription;
- `disable_auto_renew(snapshot, now)` атомарно отключает только `telegram_subscription_chains.auto_renew` и `subscriptions.auto_renew`;
- `expires_at`, статус доступа, entitlement, платежи и история не изменяются;
- capability доступна через отдельный purpose-bound `SUBSCRIPTION_CANCELLATION` UoW;
- lock order остаётся AuthorizationFence → Payment scope;
- для T3 разрешена локальная финализация ранее подтверждённого внешнего эффекта при blocked fence; отсутствие AuthorizationFence по-прежнему fail closed;
- тот же UoW получает узкую subscription-update capability, чтобы verifier мог сверить durable canceled receipt и ExternalOperation в одной локальной reconciliation-транзакции.
- DDL, миграции и изменение схемы не требуются.

### Зафиксированная реализация WP-B4.3.1–3.4

После отдельного разрешения владельца от 25.12.2026 внесены изменения исходного кода только в ветку `integration/final-diagnostic-polling-postgres-2026-12-21`:

- добавлены типизированные request/result/snapshot contracts, HMAC identity aliases и fingerprint для точной цепочки;
- добавлен единый `subscription_cancellation_service.py` с фазами T1 reserve → T2 claim/RUNNING → внешний вызов вне транзакции → T3 atomic finalize;
- user `/cancel_subscription`, admin `/confirm_cancel_chain` и pre-refund cancellation используют общий сервис;
- Telegram `False`, timeout, disconnect, coroutine cancellation и неопределённые исключения не трактуются как отсутствие эффекта: операция остаётся `UNKNOWN`, локальный auto-renew не меняется;
- T3 при подтверждённом успехе меняет только два auto-renew поля и завершает ExternalOperation в одной транзакции;
- добавлен verifier для уже обработанного durable `state=canceled`: exact bot/update/user, HMAC invoice reference, chain, sequence eligibility, cancellation identity и fingerprint проверяются до typed evidence;
- verifier может завершить текущую `RUNNING` операцию или reconciliate `UNKNOWN/NEEDS_REVIEW`; сетевых вызовов в reconciliation нет;
- ручная команда `/reconcile_chain_cancel ... disabled` больше не меняет локальные записи: ручное утверждение администратора не считается verifier-issued evidence;
- инициатор для ExternalOperation audit записывается только как HMAC-SHA-256 hash с разделением user/admin actor context.

### Ограничения проверки

- Это статическая проверка исходников; тесты не подготовлены и не запускались.
- Python compile, runtime, Telegram API и реальные подписки не проверялись.
- `NO_EFFECT_CONFIRMED` verifier ещё не реализован. Поэтому операция `UNKNOWN` не может автоматически повторно отправляться; до появления отдельного проверяемого доказательства она остаётся заблокированной.
- Не выполнялись SQL/DDL, миграции, доступ к БД/Neon/Infrlo, настройка secrets, production/deployment/restart, merge или реальные Telegram-вызовы.

Отдельное разрешение от 25.12.2026 касается только WP-B4.3.1–3.4 и исходного кода. Подготовка/запуск тестов, SQL/DDL, инфраструктура и deployment по-прежнему требуют самостоятельного разрешения.


## 9. WP-B4.3.5: результат проверки источника NO_EFFECT_CONFIRMED

25.12.2026 проверена актуальная официальная документация Telegram Bot API и MTProto.

Результат: Telegram Bot API документирует команду `editUserStarSubscription`, историю Stars-транзакций `getStarTransactions` и входящие события `BotSubscriptionUpdated`, но не документирует bot-scoped метод чтения текущего флага автопродления точной подписки после неоднозначного вызова. MTProto `payments.getStarsSubscriptions` использует пользовательский `inputPeerSelf`; он не является методом Bot API бота.

Следствие: реализовать надёжный Telegram Bot API `NO_EFFECT_CONFIRMED` verifier сейчас нельзя. Отсутствие update, транзакции, локального изменения или ответ `False` не доказывают отсутствие эффекта. Нельзя подменять отсутствие API предположением или выдуманным verifier.

Создан отдельный контракт:
- `docs/wp-b4.3.5-no-effect-verification-contract.md`

Подготовлены изолированные модельные тесты:
- `tests/test_external_operation_no_effect_evidence.py`
- проверяют только нижний уровень ExternalOperation: exact identity, полное typed evidence, переход `UNKNOWN → RETRYABLE_FAILURE`, retry только после такого evidence, несовпадение operation/provider/reference, stale fencing и запрет claim из UNKNOWN без evidence.
- тесты НЕ реализуют и НЕ подтверждают наличие Telegram provider verifier.

Текущая безопасная политика сохраняется: Telegram cancellation operation с результатом `UNKNOWN` остаётся заблокированной от повторной отправки до появления официального авторитетного источника доказательства отсутствия эффекта.

Утверждённое владельцем проекта решение от 25.12.2026 по причинности входящего события: `BotSubscriptionUpdated(state='canceled')` без доказательства, что изменение вызвано именно нашим API-вызовом, подтверждает только целевое состояние exact subscription. Такая reconciliation должна завершать соответствующую ExternalOperation статусом `NEEDS_REVIEW`, а не `SUCCEEDED`. Это решение требует отдельной сверки/корректировки исходной реализации; текущая запись в спецификации не означает, что исходный код уже приведён в соответствие.

Тесты подготовлены, но не запускались. Реальные Telegram вызовы, SQL/DDL, БД, secrets, production и deployment не затрагивались.
