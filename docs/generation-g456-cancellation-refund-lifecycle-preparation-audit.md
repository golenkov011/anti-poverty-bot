# G456 — аудит lifecycle-границ подготовки отмены и возврата

Дата: 29.12.2026
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`
Базовый HEAD: `1f2de7fced55b723a4096a34976ee20dea38dab2`
Область: read-only audit source call paths `/cancel_chain`, `/confirm_cancel_chain` и `/refund`.

## 1. Итог

Подтверждены две разные границы:
- `/cancel_chain` может создать локальную pending confirmation без Authorization Fence, но фактическая операция отмены проходит через `subscription_cancellation_service`, где Fence проверяется перед резервированием и повторно перед claim. Поэтому подготовка может оставить лишнюю локальную очередь после lifecycle block, но проверенный путь не должен вызвать Telegram cancellation при blocked Fence.
- `/refund` может создать локальную refund-only payment row после точного поиска входящей Stars invoice-транзакции, до вызова fenced refund service. Это сохраняет финансовое доказательство, но не означает, что возврат отправлен. Внешний refund dispatch проверяет Fence и блокируется при `dispatch_blocked`.

Обе подготовительные записи остаются отдельным owner/legal policy вопросом: можно ли создавать/сохранять минимальные financial evidence после `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`, и как такие записи должны отображаться оператору.

## 2. `/cancel_chain`

Текущий handler:
1. проверяет `ADMIN_TELEGRAM_ID`;
2. читает chain через `get_telegram_subscription_chain(charge_id)`;
3. проверяет `auto_renew == enabled`;
4. вызывает `prepare_chain_cancel_confirmation()`;
5. сообщает оператору, что до второй команды Telegram не вызывается.

`prepare_chain_cancel_confirmation()` использует обычный `get_db()` и проверяет только совпадение исходного charge ID, user ID и локального auto-renew state. В этой транзакции Authorization Fence не блокируется и не проверяется. Поэтому при lifecycle block команда может создать или обновить pending confirmation.

На втором шаге `confirm_cancel_chain` атомарно claim-ит confirmation, повторно читает chain и вызывает `execute_subscription_cancellation()`. В `subscription_cancellation_service` обе операции `_reserve()` и `_claim()` используют Subscription Cancellation UoW и `_lock_user(... require_dispatch_allowed=True)`. Fence проверяется до подготовки ExternalOperation и до внешнего вызова. Вызов Telegram выполняется только после успешного claim и commit T2.

Вывод: это не подтверждённый обход Telegram-dispatch fence. Но существует несогласованность между подготовительным локальным шагом и фактическим lifecycle gate: confirmation может быть создана для пользователя, у которого уже заблокирован dispatch. Возможные последствия — лишняя запись в очереди и вводящий в заблуждение операторский prompt; не доказано, что это изменяет подписку или вызывает Telegram.

## 3. `/refund`

Текущий handler:
1. проверяет `ADMIN_TELEGRAM_ID` и принимает user ID + charge ID;
2. читает локальный payment row;
3. если row отсутствует, ищет точную входящую Stars invoice transaction в ограниченной истории Telegram: transaction ID, user, source type, invoice payment type, payload и положительная сумма;
4. вызывает `record_orphan_star_payment_for_refund()` для создания refund-only записи;
5. проверяет владельца и допустимый локальный статус;
6. при необходимости выполняет fenced subscription cancellation;
7. вызывает `execute_payment_refund()`.

`record_orphan_star_payment_for_refund()` использует `payment_user_locks`, проверяет конфликт уже существующего charge ID по user/payload/currency/amount и вставляет строку `plan='unmatched'`, `currency='XTR'`, `status='paid'`. В этой операции Authorization Fence не проверяется. Комментарий и назначение функции ограничивают запись refund-only; сама по себе она не активирует entitlement.

`payment_refund_service._reserve()` использует Refund UoW, блокирует Authorization Fence и payment scope. При `dispatch_blocked` возврат не резервируется и внешний вызов не выполняется. При уже подтверждённом возврате сервис может выполнять локальную reconciliation retained ledger; это отдельный путь и не должен смешиваться с новым dispatch.

Вывод: orphan refund-only row может быть записана даже при lifecycle block, после чего внешний возврат будет остановлен Fence. Это сохраняет локальное доказательство найденной транзакции, но создаёт retained financial record после отзыва/закрытия аккаунта. Допустимость такого хранения, его минимальный набор и срок не определены текущим инженерным контрактом.

## 4. Что не следует менять автоматически

- Не добавлять универсальный запрет на refund reconciliation: подтверждённый Telegram refund должен быть отражён в локальном retained ledger.
- Не считать создание confirmation эквивалентом отправки отмены.
- Не считать orphan refund-only row доказательством успешного возврата или основанием для выдачи доступа.
- Не менять `dispatch_blocked` в универсальную read/write policy без owner/legal решения.
- Не удалять retained payment evidence и не задавать срок хранения самостоятельно.

## 5. Варианты следующего решения владельца

Для `/cancel_chain` отдельно решить: (A) оставить подготовку доступной, понимая, что blocked cases могут создать pending confirmation и будут отклонены на fenced execution; либо (B) добавить fence-aware preparation, чтобы не создавать confirmation после block. Вариант B потребует purpose-bound UoW/контракта и тестов, а не простого чтения `dispatch_blocked` через обычный getter.

Для `/refund` отдельно решить: разрешено ли сохранять минимальную refund-only evidence row после lifecycle block, если она нужна для reconciliation/возврата, и какие поля/retention/access controls для этого требуются. Не объединять этот вопрос с правом выполнять внешний refund dispatch.

## 6. Проверки и ограничения

- Прочитаны handler и source call paths в `commercial.py`, `commercial_storage.py`, `payment_refund_service.py`, `subscription_cancellation_service.py`.
- Тесты, CI и runtime не запускались; вывод основан на статическом чтении исходников.
- Telegram API, Neon/production DB, payment settings, merge и deployment не затрагивались.
- Никаких source/test/SQL/schema изменений в этом аудите не сделано.
- Это технический анализ, не юридическое заключение.