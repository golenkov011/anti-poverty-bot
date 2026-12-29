# G445 — административные платёжные поверхности: read access и подготовительные операции

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `dc26234a6e878590d684bcb139c16c30adb6332e`  
Область: read-only аудит обработчиков и storage call sites; без изменения runtime-кода.

## 1. Итог

G433 остаётся полезной картой поверхностей, но его первоначальное утверждение об отсутствии Authorization Fence в recovery paths устарело после G442–G443. Текущий код `prepare_payment_recovery_confirmation()`, `claim_payment_recovery_confirmation()`, `release_payment_recovery_confirmation()`, `recover_confirmed_first_payment()` и соответствующие renewal paths использует purpose-bound recovery UoW, сначала блокирует Authorization Fence, затем payment scope. При blocked fence операция прекращается. PostgreSQL adapter для recovery по-прежнему fail-closed.

Оставшийся P1 — не recovery mutation, а политика чтения retained payment evidence. Большинство административных очередей проходят только sender-ID проверку и читают глобальные платёжные данные без lifecycle read policy. Это не означает, что чтение автоматически незаконно: правовое основание, минимизация и срок хранения требуют отдельного решения владельца и legal review.

## 2. Проверенные read surfaces

| Команда | Фактические данные | Наблюдение |
|---|---|---|
| `/payment_events` | charge ID, user ID, invoice payload, amount/currency, recurring flags, expiry, status, failure reason, timestamp | Payload и пользовательские идентификаторы выводятся в общей очереди; Authorization Fence не проверяется |
| `/payment_review` | charge ID, user ID, recurring type, amount/currency, expiry, reason | Свободный reason выводится без отдельного output allow-list; Fence не проверяется |
| `/payment_recovery_pending` | charge ID, user ID, admin ID, auto-renew choice, status, timestamp | Storage query выбирает все строки без WHERE по статусу, хотя handler описывает очередь pending/interrupted; Fence не проверяется |
| `/chain_cancel_pending` | initial charge ID, user ID, admin ID, timestamp, status | Retained identifiers доступны без Fence |
| `/subscription_chains` | user ID, plan, initial/last charge IDs, expiry, auto-renew, state | Глобальный chain ledger доступен без Fence |
| `/payment_reconcile` | Telegram Stars charge ID, user ID, plan, amount, paid date | Сканирует историю Telegram и выводит персональные платёжные данные без локального lifecycle gate |
| `/subscription_audit` | user IDs, plans, amounts, payment counts, invoice payloads, sample charge IDs, dates | Наиболее широкое раскрытие: глобальный поиск нескольких invoice payload и вывод payload/charge examples |
| `/ops_external_pending` | operation ID, domain, operation type, provider, status, timestamps | Не выводит user ID/provider payload; bounded queue, меньшая чувствительность |
| `/ops_status` | агрегированные counts и возраст записей | Наименее чувствительная платёжная поверхность; прямые идентификаторы не выводятся |

Все проверенные handlers проверяют `ADMIN_TELEGRAM_ID`. Эта проверка подтверждает роль оператора, но сама по себе не задаёт lifecycle policy для доступа к retained evidence.

## 3. Подготовительные и изменяющие операции

### 3.1 Подготовка отмены цепочки

`/cancel_chain` сначала читает chain через `get_telegram_subscription_chain()`, затем вызывает `prepare_chain_cancel_confirmation()`. Последняя функция использует обычный `get_db()`, проверяет exact chain и создаёт короткоживущее подтверждение; Authorization Fence в этом storage path не проверяется.

Фактическое внешнее действие выполняется позже через `execute_subscription_cancellation()`, где для ADMIN actor обязательна открытая Fence и соблюдается порядок Fence → payment lock. Поэтому найденный дефект ограничен предварительным чтением и созданием confirmation record; он не доказывает обход Fence при Telegram cancellation. Нужна отдельная policy-оценка, можно ли создавать такие confirmation records после PRIVACY_REVOKE/ACCOUNT_CLOSE.

### 3.2 Возврат orphan Stars payment

Если `/refund` не находит локальную payment row, handler сверяет точный incoming invoice transaction в Telegram Stars history и вызывает `record_orphan_star_payment_for_refund()`. Эта функция создаёт `plan='unmatched'` payment ledger row под legacy `payment_user_locks`, но не использует Authorization Fence.

Эта запись не создаёт entitlement, subscription или chain; её назначение — сохранить refundable payment evidence. Сам внешний refund затем проходит через `execute_payment_refund()`, который проверяет Fence до dispatch. Следовательно, это не обнаруженный путь выдачи доступа, но это отдельная retained-ledger write после provider lookup без lifecycle UoW. Разрешённость такой compensation/accounting записи после revoke/close должна быть утверждена как отдельная policy, а не выводиться из разрешения на recovery.

### 3.3 Refund reconciliation

`reconcile_confirmed_payment_refund()` берёт Fence и payment lock, но не требует dispatch permission. Это соответствует узкому назначению: завершить локальную сверку уже подтверждённого Telegram refund; новый внешний refund dispatch здесь не выполняется. Не следует заменять это на общий запрет при blocked Fence без риска потерять подтверждение уже совершённого возврата.

### 3.4 Review-only payment event

`payment_event_review` проходит через `promote_payment_event_to_review()` и fenced payment UoW. Этот путь уже защищён; не следует повторно отмечать его как открытый bypass.

## 4. Приоритеты

### P1 — единая read policy для retained payment evidence

До коммерческого запуска определить и документировать:
- какие поля оператору действительно нужны для refund, dispute, reconciliation и accounting;
- какие read operations разрешены после PRIVACY_REVOKE;
- какие read operations разрешены после ACCOUNT_CLOSE;
- какие narrow purpose-bound workflows могут читать минимум данных для законного возврата/учёта;
- кто и как фиксирует факт sensitive read без копирования payload/charge ID в обычные логи;
- срок хранения и правовое основание для каждой retained категории.

До принятия решения не расширять read surfaces и не делать общий blanket-deny, который может заблокировать законный refund/accounting.

### P2 — точечная минимизация

1. Убрать invoice payload из обычного `/payment_events` вывода, если оператору достаточно charge ID и короткого безопасного reference.
2. Ограничить `/subscription_audit` минимальными полями; payload не нужен для первоначального списка кандидатов.
3. Применить безопасный форматтер/allow-list к review reason.
4. Исправить `list_payment_recovery_confirmations()`: добавить фильтр по фактически отображаемым статусам либо изменить название/описание команды. Сейчас query возвращает все статусы.
5. Перенести подготовку chain cancellation на purpose-bound UoW с явной lifecycle policy, если владелец решит, что blocked fence должен запрещать создание подтверждения.

Эти изменения не внесены: P1/P2 затрагивают политику доступа, retained data и operator runbook; текущие approvals G433/G434 не дают основания самостоятельно выбирать юридическую политику.

## 5. Проверенные границы

- Runtime handlers: `commercial.py` payment/recovery/refund/cancellation/admin queue slices.
- Storage: recovery UoW wrappers, payment/review/inbox queues, chain cancellation confirmation, orphan refund ledger.
- Services: payment confirmation, refund reconciliation, subscription cancellation.
- Не проверялись реальные Telegram admin logs, production DB contents, provider dashboard, legal basis or retention schedules.
- Тесты не запускались; CI/Actions не запускались.
- Не изменялись runtime code, SQL/DDL, DB/Neon, Telegram, payment settings, merge или deployment.

## 6. Следующий безопасный шаг

Составить короткую owner decision sheet для двух lifecycle states (PRIVACY_REVOKE и ACCOUNT_CLOSE) и трёх целей (read-only accounting, refund/compensation, subscription cancellation). После решения — отдельные небольшие source changes и regression tests. До этого сохранять существующие fenced mutation boundaries и не вводить универсальный запрет на refund reconciliation.
