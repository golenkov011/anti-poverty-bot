# G340 — единая карта рисков и последовательность закрытия коммерческих блокеров

Дата: 28.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Тип: сводный архитектурный аудит и план. Runtime, тесты, SQL/DDL, БД и production не изменялись.

## 1. Назначение и ограничения

Документ объединяет выводы G323–G339 и сопоставляет их с утверждёнными материалами G326 (lifecycle contract) и G327 (writer coverage).

Основа: статические аудиты исходников и документы активной ветки. Это не подтверждение состояния production. Не проверялись реальные пользовательские записи, конкурентное исполнение в production, Telegram API, Neon/PostgreSQL runtime или фактическая доставка сообщений.

Тесты в рамках G340 не запускались. Actions quota ранее была исчерпана до 01.01.2027, локальный clone ранее был недоступен из-за DNS. Source-level выводы не являются runtime-верификацией.

## 2. Главный архитектурный вывод

Риски нельзя устранять независимыми проверками согласия в handlers. Согласие, право на обработку, пользовательские записи и отзыв/удаление должны иметь общую транзакционную границу.

Базовый принцип G326 для финансовых и продуктовых данных:
1. Открыть purpose-bound write UoW.
2. Захватить тот же Authorization Fence для user_id.
3. Проверить состояние fence и актуальное согласие внутри этой транзакции.
4. Выполнить доменную запись тем же UoW.
5. Сделать один commit.

Для revoke/delete используется тот же fence и тот же порядок сериализации: захватить fence, перевести его в blocked через CAS, удалить разрешённые данные в той же транзакции, commit.

Внешние вызовы Telegram/AI никогда не выполняются внутри DB-транзакции. Для внешних dispatch нужны durable claim/generation и контролируемое состояние неопределённого результата.

Не объединять все домены в один глобальный boolean без scope semantics. Особенно это относится к AI_REVOKE: G326 прямо фиксирует риск блокировки PAYMENT/CANCELLATION/REFUND при использовании общего dispatch_blocked.

## 3. Единая матрица рисков

| ID / источник | Риск и подтверждённое состояние кода | Приоритет | Требуемая граница |
|---|---|---:|---|
| G325–G328, G338 | Revoke privacy и account deletion не устанавливают fence в той же транзакции; payment UoW защищён, но lifecycle writers обходят его | P0 | Общий user-data UoW, bootstrap только blocked, CAS revoke/delete, один lock order |
| G326–G327 | Большинство diagnostic/profile/plan/task/reminder/expense writers используют независимые транзакции и не сериализованы с revoke | P0 | Перенос writers на fenced UoW тонкими срезами с тестами interleaving |
| G338 | AI revoke не синхронизирован с begin/finish AI request; возможен provider dispatch после revoke и доставка ответа после revoke | P0 | Отдельный AI request generation/scoped fence; атомарный claim перед provider; повторная проверка перед delivery |
| G338 | /delete_me не ставит постоянный ACCOUNT_CLOSE fence до внешней отмены; возможна конкуренция с новым payment/renewal | P0 | Durable ACCOUNT_CLOSE до внешнего вызова; saga; неопределённый исход сохраняет blocked fence и данные |
| G337, G331/G332 | Нет отдельного версионированного явного согласия на recurring billing с тарифом, XTR-суммой, периодом и auto-renew disclosure; общий terms acceptance не доказывает informed recurring consent | P0 | Отдельная consent запись, точный текст/hash, plan/amount/interval, timestamp/source/order binding; проверка до invoice/precheckout |
| G334, G336, G335 | Refund текущего/исходного charge требует отключённого auto-renew; уже подтверждённый refund не гарантирует остановку будущих списаний; post-refund recovery пока только design | P0 | Сохранить guard; отдельный admin-only recovery workflow только после отдельного утверждения и тестов |
| G329–G330, G328 | Часть legacy payment paths использует payment_user_locks вместо полного Authorization Fence; recovery требует строгой политики, нельзя blind retry | P0 | Инвентаризация legacy writers; fenced payment UoW; ручное разрешение UNKNOWN/NEEDS_REVIEW |
| G339 | Paid follow-up helper проверяет subscription, но не privacy consent; handlers чтения/изменения финансовых данных не имеют общего consent boundary | P1, зависит от P0 | Разделить entitlement и privacy authorization; использовать fenced UoW, не только helper check |
| G327, G339 | Reminder worker имеет revoke-vs-send окно; daily reminder schedule может сдвигаться при ошибке до попытки send | P1 | Durable dispatch claim/generation, корректный attempt outcome и backoff; не обещать атомарную отмену уже начатого Telegram send |
| G336 | Ops views не связывают SUCCEEDED refund ExternalOperation с chain auto-renew state; recovery после refund отсутствует в обычных cancel commands | P1 | Админская read-only диагностика и отдельно утверждённый recovery protocol |
| G338 | Retention: payment/recovery evidence намеренно сохраняются при revoke/delete; политика хранения не должна случайно уничтожать доказательства внешних операций | P1 | Явная retention policy по классам данных и срокам |
| Generation/backup audits, G322–G330 | Generation Core, concrete adapters, deletion ledger, backup/restore worker, replay gate и runtime integration не завершены | P0 для надёжной эксплуатации и восстановления | Отдельные implementation packets; проверяемые backup/restore и deletion lifecycle |

Приоритеты отражают техническую последовательность до безопасного коммерческого запуска, а не юридическое заключение.

## 4. Что уже существует и что пока только описано

### Уже реализовано в source (по ранее выполненным source-level проверкам)

- Payment UoW требует существующую Authorization Fence запись и fail-closed при её отсутствии.
- Payment lock order: Authorization Fence -> payment scope -> payment data/ExternalOperation.
- T2 проверяет blocked fence и не активирует entitlement при блокировке.
- Admin payment review fenced changes (G329) и read-only ExternalOperation pending view.
- Refund reservation/finalization и G334 guard для исходного/последнего charge при auto_renew enabled/unknown.
- Отдельные privacy/AI consent checks в некоторых handlers/workers.

Этот список не означает, что весь lifecycle безопасен: G338/G339 фиксируют обходы общего fence и транзакционные race windows.

### Только контракт/аудит/дизайн, runtime не внедрён

- Общий user-data UoW для product writers и revoke/delete.
- Безопасный runtime bootstrap fence и согласия в одной транзакции.
- Полный перенос diagnostic/profile/plan/task/reminder/expense writers.
- AI request generation fence и post-provider delivery check.
- ACCOUNT_CLOSE durable saga fence до внешней отмены.
- Отдельное versioned recurring billing consent и precheckout enforcement.
- Post-refund auto-renew recovery workflow G335.
- Durable reminder dispatch protocol.
- Полный Generation Core runtime, deletion ledger и проверяемые backup/restore/replay процессы.

## 5. Зависимости и правильная очередность

### Пакет A — общий lifecycle и fence (P0)

1. Сохранить контракт G326 как единственный базовый lock/transaction contract.
2. Реализовать узкий UserDataComposedUnitOfWork и capabilities, не выдавая raw SQL/connection.
3. Реализовать безопасный blocked bootstrap + явное consent restore в одной транзакции.
4. Перевести privacy revoke и account deletion на тот же UoW; account close должен блокировать dispatch до внешней отмены.
5. Сначала перенести диагностические/profile writers, затем premium plan, tasks/schedule/reminders и expense data.
6. На каждом срезе писать regression tests до изменения поведения; проверить двухсоединённую SQLite сериализацию.

G326 запрещает автоматический unblocked backfill только по наличию старой строки consent. Нужна отдельная backfill policy; до неё отсутствие fence остаётся fail-closed.

### Пакет B — AI consent и запросы (P0, параллельный домен)

1. Выбрать scoped AI generation/fence модель, не включая глобальный AI_REVOKE на общем payment fence.
2. Атомарно проверить privacy + AI consent и создать durable dispatch claim до provider call.
3. При revoke пометить поколение устаревшим/запретить новые claims.
4. После provider response проверить актуальную generation/consent до доставки пользователю.
5. Сохранять необходимое cost/settlement evidence даже при отзыве согласия.
6. Проверить revoke-before-claim, revoke-after-claim, revoke-during-provider, revoke-after-settlement-before-delivery и restart/unknown outcomes.

### Пакет C — recurring billing consent (P0)

1. Утвердить точный пользовательский текст и версию recurring consent.
2. Привязать согласие к конкретному плану, цене XTR, периоду, auto-renew disclosure и заказу/charge.
3. Записывать timestamp, источник и content hash.
4. До invoice и в precheckout fail-closed проверять именно эту запись.
5. Не считать provider active, is_recurring или локальный auto_renew=1 доказательством информированного согласия.
6. Добавить тесты: нет согласия, устаревшая версия, несовпадение суммы/плана, повторный callback, revoke между invoice и precheckout.

### Пакет D — refunds и post-refund renewal recovery (P0/P1)

1. Сохранить G334 блокировку нового refund dispatch, если исходная/последняя цепочка ещё auto_renew enabled/unknown.
2. Не менять подтверждённые refund ledger/evidence ради попытки исправить auto-renew.
3. Не использовать обычный cancel handler после refund: его исходные snapshot assumptions уже нарушены.
4. G335 workflow может быть реализован только после отдельного approval: admin-only, точный chain, только после refund ExternalOperation SUCCEEDED, без изменения entitlement/ledger, один provider call, неопределённый результат -> review.
5. Legacy refund_pending без ExternalOperation не усыновлять искусственным CLAIMED/RUNNING.

### Пакет E — paid follow-up и reminder workers (P1)

1. После A перенести follow-up read/write операции на consent-aware fenced UoW.
2. Оставить доступными без consent/подписки команды удаления, revoke и выключения reminders.
3. Исправить daily reminder advancement: расписание не должно сдвигаться, если send attempt не начинался.
4. Ввести durable reminder claim/generation; определить семантику отправки, уже начатой до revoke.
5. Добавить конкурентные тесты и проверить многорепличный запуск worker.

### Пакет F — recovery, retention, backup/restore (P0 для production readiness)

1. Завершить runtime Generation Core и concrete adapters.
2. Реализовать deletion ledger и контролируемый close saga без уничтожения payment/recovery evidence.
3. Подготовить независимые backup, расписание, restore worker и replay gate.
4. Проверить восстановление на изолированной копии, включая сверку manifest, row fingerprints и callsite coverage.
5. До этого не заявлять полноценную готовность к восстановлению/удалению данных только на основании runbook/spec документов.

## 6. Обязательные тесты до допуска к оплате

- Revoke получает fence первым -> все последующие product/payment/AI claims fail closed.
- Writer получает fence первым -> commit завершён до revoke; revoke затем удаляет разрешённые данные.
- Account close блокирует новые claims до Telegram cancellation.
- Cancellation UNKNOWN/NEEDS_REVIEW сохраняет blocked fence и пользовательские данные для восстановления.
- AI revoke до claim запрещает provider call.
- AI revoke во время provider call запрещает дальнейшую доставку результата, сохраняя разрешённое settlement evidence.
- Active subscription + missing privacy consent -> paid follow-up deny.
- Reminder off/delete/revoke доступны независимо от subscription и consent.
- Recurring invoice/precheckout без отдельного согласия -> deny.
- Изменение тарифа/цены/периода инвалидирует старое recurring consent.
- Refund исходного charge при auto_renew enabled/unknown не отправляется провайдеру.
- Post-refund renewal recovery не изменяет refund/payment ledger или entitlement.
- Duplicate Telegram updates и concurrent admin requests не создают повторных external calls.
- SQLite two-connection interleavings и отдельный PostgreSQL adapter contract suite.

## 7. Границы разрешений и отдельные решения

В рамках G340 не менялись исходники, тесты, DDL, миграции, БД, Neon, Infrlo, Telegram API, CI, production, main; не выполнялись merge/deploy.

Документальная сводка не расширяет ранее выданные approvals. До реализации требуют отдельного решения:
- scoped AI fence/generation model;
- schema/DDL и migrations, если текущей схемы недостаточно;
- policy backfill существующих пользователей без fence;
- retention policy для payment/recovery/audit evidence;
- G335 post-refund auto-renew recovery workflow;
- production PostgreSQL activation и любые внешние действия.

Уже утверждённые source-only boundaries применяются только к указанным в них пакетам и не разрешают автоматически новые внешние workflows.

## 8. Итог

Система имеет отдельные защищённые payment primitives, но пока не имеет единого runtime lifecycle, который гарантированно связывает privacy consent, revoke/delete, все product writers, AI dispatch и recurring billing consent.

Поэтому техническая готовность отдельных payment-компонентов не равна готовности принимать реальные платежи. До закрытия P0 остаются основания удерживать реальные продажи/автопродление выключенными. Следующий безопасный engineering шаг — пакет A, начиная с минимального fenced user-data UoW и его контрактных тестов; не начинать массовый перенос writers одним большим изменением.

## 9. Связанные документы

- G326 — контракт внедрения жизненного цикла Authorization Fence.
- G327 — покрытие пользовательских writers и гонки фоновых workers.
- G334 — refund renewal guard.
- G335 — post-refund auto-renew recovery design.
- G336 — refund messaging/admin recovery audit.
- G337 — recurring billing consent enforcement audit.
- G338 — Authorization Fence, deletion and AI revocation audit.
- G339 — paid follow-up privacy consent gating audit.
