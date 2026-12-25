# WP-B4.3.5 — контракт доказательства NO_EFFECT_CONFIRMED

Дата проверки: 25.12.2026

## Вывод

Для Telegram Stars subscription cancellation через Telegram Bot API на текущем наборе публичных методов нет доступного боту метода чтения точного состояния автопродления конкретной цепочки после неоднозначного вызова `editUserStarSubscription`.

Официальный Bot API документирует:
- `editUserStarSubscription(user_id, telegram_payment_charge_id, is_canceled)` — команда изменения автопродления, возвращающая `True` при успехе;
- `getStarTransactions` — историю Stars-транзакций, а не состояние флага отмены конкретной подписки;
- входящее `BotSubscriptionUpdated` с состояниями `canceled`, `active`, `failed` — событие об изменении, но не синхронный read-back API.

Официальные источники:
- https://core.telegram.org/bots/api#edituserstarsubscription
- https://core.telegram.org/bots/api#getstartransactions
- https://core.telegram.org/bots/api#botsubscriptionupdated
- https://core.telegram.org/api/subscriptions

MTProto описывает `payments.getStarsSubscriptions` для получения подписок пользователя через `inputPeerSelf`. Это пользовательский MTProto-контекст, а не метод Telegram Bot API для чтения состояния подписки бота. Нельзя подменять им Bot API-интеграцию или использовать пользовательскую авторизацию без отдельного проекта и разрешения.

## Что НЕ является NO_EFFECT_CONFIRMED

Нельзя выпускать отрицательное доказательство на основании:
- `False` из `editUserStarSubscription`;
- timeout, disconnect, отмены coroutine, 5xx или отсутствия HTTP-ответа;
- отсутствия `BotSubscriptionUpdated` в polling/webhook за период ожидания;
- отсутствия новой транзакции в `getStarTransactions`;
- локального состояния `auto_renew`, если оно не было изменено;
- истечения lease или перезапуска процесса.

Эти факты не доказывают, что Telegram не применил отмену.

## Разрешённый контракт на текущем Bot API

1. Только подтверждённое `True` от `editUserStarSubscription` даёт положительный результат; локальная фиксация выполняется атомарно в T3.
2. Достоверное входящее `BotSubscriptionUpdated(state='canceled')` может подтвердить эффект и сверяться с exact chain/operation через существующий verifier.
3. Все неопределённые исходы остаются `UNKNOWN`; повторный вызов заблокирован.
4. `NO_EFFECT_CONFIRMED` не выпускается текущим Telegram Bot API verifier: надёжного read-back источника нет.
5. Возможность будущего verifier пересматривается только если Telegram добавит официальный bot-scoped read API либо предоставит отдельный документированный механизм доказательства отклонённой операции с гарантией отсутствия side effect.

## Изоляция доказательства

Любой будущий verifier должен:
- получать данные только из документированного авторитетного источника;
- привязывать доказательство к operation UUID, provider, external reference hash, user и точной subscription chain;
- фиксировать complete query scope, время наблюдения и хеш ссылки на доказательство;
- выпускать typed evidence только после проверки полноты и однозначности;
- при частичном ответе, конфликте, недоступности или неоднозначности возвращать NOT_PROVEN, не создавая evidence;
- не считать произвольное исключение, локальную запись или текст администратора доказательством.

Нельзя создавать фиктивный verifier, который всегда превращает таймаут/ошибку/отсутствие события в `NO_EFFECT_CONFIRMED`.

## Тестовый контракт

Подготовлены модельные тесты перехода `UNKNOWN → RETRYABLE_FAILURE` только при полном, typed, точном verifier-issued evidence, а также отказа при несовпадении identity и fencing version.

Эти тесты проверяют нижний уровень ExternalOperation state machine. Они НЕ доказывают наличие Telegram no-effect verifier и не дают права на повтор реальных Telegram-вызовов. Пока Telegram не предоставляет подходящий read-back источник, эксплуатационный путь для UNKNOWN остаётся fail-closed.


## Важное уточнение по положительному событию

Официальное описание `BotSubscriptionUpdated.state` говорит, что `canceled` означает отмену подписки пользователем, а `active` — повторное включение пользователем ранее отменённой подписки. Само событие не содержит actor/cause, доказывающего, что изменение выполнил именно вызов нашего бота.

Поэтому такое событие подтверждает только наблюдаемое целевое состояние exact subscription (автопродление выключено), но не причинную связь «именно наш API-вызов выполнил отмену». Утверждённое владельцем проекта решение от 25.12.2026: если событие подтверждает целевое состояние, но не авторство нашего API-вызова, соответствующая `ExternalOperation` переводится в `NEEDS_REVIEW`, а не в `SUCCEEDED`. Аудит и метрики не должны трактовать reconciliation как доказательство авторства вызова. Для `SUCCEEDED` по-прежнему требуется подтверждение результата именно нашей внешней операции в соответствии с её контрактом.

## Ограничение Python issuer boundary

Текущий `_issue_verified_external_operation_evidence` защищён приватным issuer sentinel и соглашением внутреннего API, но underscore-функция Python не является криптографической или процессной границей доверия: другой модуль того же процесса технически может её импортировать. Будущая реализация должна держать issuer только внутри узкого verifier-модуля и не предоставлять его handler-слою. Модельные тесты используют этот helper напрямую исключительно для проверки state-machine контракта.
