# G335 — Контракт восстановления автопродления после подтверждённого возврата

Статус: проектный контракт для отдельного согласования; runtime-реализация не выполнена.
Дата: 28.12.2026.
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.

## 1. Зачем нужен отдельный путь

G334 подтвердил, что новый refund dispatch теперь блокируется при chain `auto_renew`, отличном от `disabled`, если возвращается исходный или текущий последний charge.

Остаётся legacy/recovery-сценарий:
1. Refund уже был отправлен до нового guard либо Telegram подтвердил его, но локальная финализация была отложена.
2. История Telegram даёт точное положительное доказательство возврата.
3. Refund ledger необходимо завершить, даже если provider-chain всё ещё показывает `auto_renew='enabled'`.
4. Обычный cancellation service не может закрыть эту цепочку после refund: snapshot требует subscription `status='active'`, chain `state='active'` и исключает платежи `refund_pending/refunded`; refund finalizer переводит chain в `review_required`, а текущая подписка может стать `cancelled`.
5. Cancellation claim также блокирует workflow, если refund ExternalOperation уже существует.

В результате доказанный возврат можно корректно записать, но штатного bot recovery пути для последующего выключения внешнего автопродления сейчас нет.

## 2. Предлагаемая граница

Добавить отдельный административный post-refund cancellation workflow, не расширять молча обычную пользовательскую отмену.

Вход:
- user_id;
- initial_charge_id;
- подтверждённый refund ExternalOperation того же workflow;
- точный snapshot цепочки и исходного payment ledger.

Допуск только если:
- refund ExternalOperation находится в `SUCCEEDED`;
- refund operation точно совпадает по domain/provider/user/workflow/fingerprint;
- chain однозначна, immutable поля совпадают;
- chain `auto_renew='enabled'`;
- нет cancellation ExternalOperation в UNKNOWN/RUNNING/NEEDS_REVIEW/legacy-conflict;
- исходный payment row и chain остаются доступными для проверки владельца и invoice payload.

Если chain `auto_renew='disabled'`, результат — только read-only `ALREADY_DISABLED`.
Если состояние `unknown`, неоднозначно или отсутствует доказательство refund SUCCEEDED — `NEEDS_REVIEW`, без Telegram API.

## 3. Состояния и внешняя операция

- Использовать ту же стабильную идентичность cancellation workflow для конкретной chain, чтобы повторные admin-команды не создавали независимые отмены.
- Сначала создать/зарезервировать ExternalOperation и атомарно перевести её в RUNNING.
- Только после commit вызывать Telegram cancellation ровно один раз.
- Подтверждённый `True` -> атомарно записать chain `auto_renew='disabled'` и cancellation ExternalOperation `SUCCEEDED`.
- False, exception, timeout, cancellation coroutine или потеря ответа -> `UNKNOWN`; не повторять внешний вызов автоматически.
- Если внешний успех подтверждён, но локальный finalize не удался -> `NEEDS_REVIEW`; не делать повторный provider call.
- Telegram `BotSubscriptionUpdated(state='canceled')` без причинной связи с нашим operation не является доказательством, что именно этот вызов вызвал отмену. Такое событие не должно автоматически завершать UNKNOWN.

## 4. Что этот workflow может и не может менять

Разрешённая цель — выключить будущие списания конкретной цепочки.

Нельзя:
- менять payment ledger или отменять подтверждённый refund;
- повторно выдавать доступ;
- менять `expires_at`;
- восстанавливать `subscriptions.status='active'`;
- отзывать более поздний entitlement, относящийся к другому charge;
- менять другие цепочки того же пользователя;
- считать refund подтверждением отключения автопродления.

После подтверждённой cancellation локальный entitlement остаётся таким, каким его определяет refund/settlement ledger; изменяется только chain auto-renew и журнал cancellation operation.

## 5. Конкурентность и взаимные блокировки

- Refund и cancellation должны использовать общий Authorization Fence + payment lock в одном и том же порядке.
- Post-refund cancellation допускается только после refund ExternalOperation `SUCCEEDED`; UNKNOWN/RUNNING/NEEDS_REVIEW не разблокируются.
- Новый refund не может начаться параллельно с post-refund cancellation той же chain.
- Проверка refund SUCCEEDED, snapshot chain, reserve cancellation operation и запрет конфликтующей операции должны происходить в одном UoW.
- Никакой DB transaction не удерживается во время Telegram network call.
- Lease expiry для RUNNING cancellation переводит operation в UNKNOWN, не даёт redispatch.

## 6. Обязательные regression/fault-injection тесты

1. Confirmed refund + chain enabled -> post-refund cancellation разрешена один раз.
2. Refund UNKNOWN/NEEDS_REVIEW/RUNNING -> cancellation provider call запрещён.
3. Chain already disabled -> ALREADY_DISABLED без provider call.
4. Chain auto_renew unknown -> NEEDS_REVIEW без provider call.
5. Другой charge/другой user/другой workflow -> отказ до provider call.
6. Duplicate admin command while RUNNING -> IN_PROGRESS, второй provider call отсутствует.
7. Telegram call True + DB finalize failure -> NEEDS_REVIEW, повторный provider call запрещён.
8. Timeout/exception/False -> UNKNOWN, повторный provider call запрещён.
9. Canceled Telegram update без causal proof не закрывает UNKNOWN.
10. Более поздний entitlement, иной charge и иная chain остаются неизменными.
11. Refund и post-refund cancellation race тестируются на одной payment lock.
12. Успешный сценарий не меняет refund ledger, entitlement expiry и subscription plan.

## 7. Что требуется до реализации

Это изменение расширяет внешний provider workflow и требует отдельного согласования границ реализации. До такого согласования:
- не добавлять новый handler или команду;
- не вызывать Telegram cancellation из reconciliation refund;
- не менять cancellation snapshot/adapter;
- не менять schema/DDL/migrations;
- не менять production, Neon, Infrlo или Telegram;
- сохранять текущий fail-closed/manual-review режим.

G335 — только архитектурный контракт. Runtime, tests, DB, provider и deployment не менялись.
