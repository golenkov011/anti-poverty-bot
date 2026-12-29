# G455 — аудит `/subscription_chains`, `/payment_reconcile` и `/subscription_audit`

Дата: 29.12.2026
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`
Базовый HEAD: `f54af0bb2f52239e168d5f9d06c4a3597c7272ef`
Область: read-only source audit; runtime, DB и Telegram не изменялись.

## 1. Итог

Три команды остаются глобальными административными read surfaces. Все три проверяют `ADMIN_TELEGRAM_ID`, но ни одна из проверенных цепочек чтения не применяет Authorization Fence как lifecycle read policy. Это не доказывает, что чтение после `PRIVACY_REVOKE` или `ACCOUNT_CLOSE` юридически допустимо или недопустимо: соответствующее owner/legal решение отсутствует (см. G432/G451).

В этом проходе код не менялся. Причина: уменьшение раскрытия charge/user identifiers и изменение lifecycle-доступа требуют отдельного решения владельца; G452 явно не разрешал удалять примеры charge ID из `/subscription_audit`.

## 2. `/subscription_chains`

Handler `admin_subscription_chains`:
- проверяет точный `ADMIN_TELEGRAM_ID`;
- читает до 100 локальных subscription chain rows через `list_telegram_subscription_chains(limit=100)`;
- выводит максимум 20 строк;
- показывает Telegram user ID, тариф, initial charge ID, last charge ID, срок, auto-renew и состояние;
- не выполняет Telegram API-вызов, изменение доступа или отмену подписки.

Риск: это глобальное чтение retained chain ledger с прямыми user/provider identifiers. В просмотренном handler/storage path lifecycle read gate не обнаружен. Поля могут быть полезны для ручной сверки, поэтому удалять их без согласованного минимального набора и операторского workflow нельзя.

## 3. `/payment_reconcile`

Handler `admin_payment_reconcile` вызывает `_scan_unrecorded_paid_invoices`:
- читает Telegram Stars history страницами до 100 транзакций; максимум 100 страниц за один проход;
- рассматривает только входящие invoice payments с положительной суммой, user и invoice payload;
- сверяет payload с локальным payment intent: user, plan, XTR currency и amount;
- исключает charge ID, уже присутствующие в локальном payment ledger;
- выводит максимум 20 кандидатов: charge ID, user ID, тариф, сумму и дату;
- явно сообщает, что автоматическая активация не выполняется; неполный scan помечается как неполный.

Внутренний invoice payload используется для корреляции, но handler не выводит его. Чтение локальных intent/payment rows происходит через существующие getters; отдельный lifecycle read gate в этой цепочке не обнаружен. Telegram Stars history является внешним источником персональных платёжных данных.

Риск: оператор получает глобальный список user/charge identifiers и платёжных атрибутов без локальной lifecycle policy. Скан ограничен 10 000 транзакций; достижение предела не выдаётся за полный результат.

## 4. `/subscription_audit`

Handler вызывает `_scan_multiple_paid_invoice_payloads`:
- сканирует Telegram Stars history с тем же пределом до 100 страниц;
- группирует валидные оплаченные invoice payload по user и payload;
- показывает только пользователей с более чем одной различной оплаченной payload;
- ограничивает вывод 10 пользователями, 5 цепочками на пользователя и максимум 3 примерами charge ID на цепочку;
- показывает тариф, сумму, число платежей и последнюю дату;
- предупреждает, что разные payload не доказывают активность/автопродление, а повторное использование одного payload может скрыть отдельные подписки.

После G452 raw invoice payload удалён из пользовательского вывода, но остаётся внутри сканирования и корреляции. Примеры charge ID остались в отчёте. Это соответствует узкому утверждённому изменению G452; удаление этих примеров отдельно не утверждалось.

Риск: отчёт по-прежнему раскрывает user IDs и sample charge IDs, не применяя lifecycle read gate. Одновременно это диагностический инструмент для поиска нескольких оплаченных цепочек, поэтому изменение детализации требует согласованного альтернативного способа точечной сверки.

## 5. Сравнение и рекомендации

| Команда | Источник | Поля в ответе | Lifecycle read gate |
|---|---|---|---|
| `/subscription_chains` | Локальный chain ledger | user ID, initial/last charge ID, plan, expiry, auto-renew, state | Не обнаружен |
| `/payment_reconcile` | Telegram Stars + локальные intent/payment getters | user ID, charge ID, plan, amount, date | Не обнаружен |
| `/subscription_audit` | Telegram Stars + локальные intents | user ID, plan, amount, payment count, sample charge IDs, latest date | Не обнаружен |

Рекомендуемый следующий порядок:
1. Зафиксировать owner/legal policy для доступа к retained payment evidence после `PRIVACY_REVOKE` и `ACCOUNT_CLOSE` и цель каждого вида чтения.
2. Утвердить минимальные поля для `/subscription_chains` и `/payment_reconcile`, включая необходимость прямых идентификаторов.
3. Отдельно решить, нужны ли sample charge IDs в `/subscription_audit`; G452 не разрешал их удаление.
4. Только после этого проектировать единый purpose-bound admin read policy и regression tests. Не использовать `dispatch_blocked` как универсальный запрет чтения без отдельного контракта.

## 6. Что не менялось и ограничения проверки

- Код, тесты, SQL, schema и migrations не менялись.
- Не обращались к Neon/production DB и не вызывали Telegram API; анализировались только исходники и тесты в GitHub.
- Не запускались pytest, GitHub Actions, merge или deployment.
- Не менялись `main`, payment settings, refund/recovery/cancellation logic или entitlement.
- Это source audit, а не legal opinion и не доказательство production runtime behavior.