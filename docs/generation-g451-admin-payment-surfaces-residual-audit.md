# G451 — остаточный аудит административных платёжных поверхностей после G446–G450

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `2bb862ab98e5e6dc284a9d3490dddd8f306bc115`  
Область: read-only проверка актуального runtime-кода и тестов после исправления очереди recovery, обработки неопределённой отмены и operator acknowledgement.

## 1. Итог

G446–G450 закрыли три узких дефекта:
- очередь `/payment_recovery_pending` больше не показывает терминальные recovery confirmations;
- неопределённый результат отмены не закрывает confirmation как завершённую;
- оператор может отдельно отметить проверенный неопределённый случай как рассмотренный, не превращая его в подтверждённую отмену и не повторяя Telegram-вызов.

Эти изменения **не решают общую lifecycle read policy** административных команд. Проверка роли через `ADMIN_TELEGRAM_ID` не отвечает на вопрос, какие сведения и для каких целей допустимо читать после `PRIVACY_REVOKE` или `ACCOUNT_CLOSE`. Универсальный запрет сейчас также опасен: он может мешать возврату и учёту уже совершённых платежей.

## 2. Остаточные поверхности и фактическое поведение

| Поверхность | Что подтверждено кодом | Остаточный риск |
|---|---|---|
| `/payment_events` | Читает received/needs_review inbox; выводит charge ID, user ID, raw invoice payload, сумму, валюту, срок, статус и failure reason | Raw payload не нужен для обычного первичного triage; глобальное чтение без lifecycle gate |
| `/payment_review` | Читает needs_review rows; выводит charge ID, user ID, сумму, срок и reason | Свободный reason выводится напрямую; глобальное чтение без lifecycle gate |
| `/payment_recovery_pending` | После G446 storage query ограничен pending/processing | Всё ещё содержит user/charge/admin identifiers; lifecycle read policy не определена |
| `/chain_cancel_pending` | После G450 показывает активную очередь и acknowledged history; история скрывает lifecycle-blocked users | Активные pending/processing rows по-прежнему читаются без общего read gate; отдельная история не решает политику остальных команд |
| `/subscription_chains` | Выводит user ID, plan, initial/last charge IDs, expiry, auto-renew и state | Глобальный retained chain ledger доступен без lifecycle read policy |
| `/payment_reconcile` | Сканирует Telegram Stars history и выводит user/charge/plan/amount/date; не активирует доступ | Внешние платёжные данные раскрываются без локальной lifecycle policy; ограничение страниц делает неполный результат возможным |
| `/subscription_audit` | Сканирует историю Stars и выводит user ID, raw invoice payload и примеры charge IDs | Самая широкая детализация среди проверенных отчётов; payload и charge examples избыточны для первичного списка кандидатов |
| `/ops_external_pending` | Выводит ограниченные operation metadata без user ID и provider payload | Относительно низкая чувствительность; не является заменой профильной сверки |
| `/ops_status` | Выводит только агрегированные counts и возраст очередей | Низкая чувствительность; сохранять агрегированный формат |

Все перечисленные команды проверяют ID администратора. Это подтверждает роль оператора, но не задаёт цель, основание, минимальный набор полей или допустимость доступа после lifecycle fence.

## 3. Подготовка отмены и возврат

### 3.1 `/cancel_chain`

Первый шаг по-прежнему:
1. читает chain через `get_telegram_subscription_chain()`;
2. создаёт confirmation через `prepare_chain_cancel_confirmation()` на обычном `get_db()`.

В этом read/prepare path нет Authorization Fence. Само внешнее выполнение отмены использует fenced cancellation service, поэтому это **не подтверждённый обход Telegram-dispatch fence**. Но подготовительная запись может создаваться после lifecycle block. Решение о допустимости такого действия требует отдельной owner policy.

### 3.2 `/refund`

До fenced refund service handler:
- читает локальную payment row;
- при её отсутствии сверяет exact Stars transaction в Telegram;
- может создать refund-only orphan ledger row через `record_orphan_star_payment_for_refund()`, используя payment lock, но не Authorization Fence.

Внешний refund dispatch выполняется через сервис с Fence. Orphan row не выдаёт entitlement, но это retained financial-evidence write после provider lookup. Нужна отдельная policy для accounting/compensation evidence после revoke/close. Нельзя автоматически запрещать и reconciliation уже подтверждённого возврата: это может оставить локальный журнал несогласованным с Telegram.

## 4. Что не следует менять без решения владельца

Не вводить общий запрет чтения/записи для всех admin payment commands при blocked Fence. Сначала требуется определить:
- доступ к минимуму данных для refund и dispute после `PRIVACY_REVOKE`;
- доступ после `ACCOUNT_CLOSE`;
- отдельную цель и минимальные поля для accounting/reconciliation;
- можно ли создавать cancellation confirmation после lifecycle block;
- можно ли сохранять refund-only orphan evidence после lifecycle block;
- какие sensitive reads должны журналироваться и как долго хранить доказательства.

Это юридико-продуктовая политика, а не техническая константа. G432 и G445 остаются действующими источниками открытых owner decisions.

## 5. Низкорисковые технические кандидаты

Следующие изменения уменьшают раскрытие полей, не меняя lifecycle policy, но всё равно требуют отдельной source change + regression tests:
1. Убрать raw invoice payload из обычного вывода `/payment_events`; оставить charge ID и безопасные атрибуты для triage.
2. Убрать raw payload и примеры charge IDs из первичного `/subscription_audit` отчёта; оставить агрегированные признаки нескольких цепочек. Для дальнейшего разбора оператор может использовать отдельный точный workflow после утверждения его цели и доступа.
3. Исследовать происхождение всех значений `confirmed_payment_reviews.reason` до введения allow-list; не обрезать и не нормализовать reason вслепую, пока не установлена его семантика.

Не изменять SQL, схему, Telegram API calls, payment state, refund dispatch, entitlement или lifecycle fence в рамках этих кандидатов.

## 6. Проверка границ и доказательность

- Проверены актуальные `commercial.py`, `commercial_storage.py`, `subscription_cancellation_service.py` и относящиеся тесты на ветке.
- G446 status filter подтверждён в storage query.
- G450 acknowledgement использует fenced cancellation UoW; не вызывает Telegram и не меняет ExternalOperation/entitlement.
- У других перечисленных admin read surfaces lifecycle read gate не обнаружен в проверенных call paths.
- Тесты не запускались; CI/Actions не запускались.
- Production DB, Neon, Telegram, payment settings, merge и deployment не затрагивались.
- Это source audit, а не legal opinion и не доказательство корректности production runtime.

## 7. Рекомендуемый следующий шаг

Продолжить техническую минимизацию вывода без изменения lifecycle policy: сначала отдельный TDD-проход по удалению raw invoice payload из `/payment_events` и `/subscription_audit`, затем проверка всех consumers и регрессионных тестов. Подготовку `/cancel_chain` и orphan refund evidence оставить отдельным owner-decision track.
