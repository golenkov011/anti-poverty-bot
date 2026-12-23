# G42 — AI global provider accounting ledger design

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: архитектурный проект для owner/legal review. Документ не разрешает реализацию, DDL, миграцию или изменение production.

## 1. Цель и исходные ограничения

G42 конкретизирует независимый глобальный учёт затрат AI-провайдеров, предусмотренный G37/G41. Он должен сохранять достоверность расходов сервиса независимо от удаления пользовательского профиля, квоты или поколения и поддерживать безопасное восстановление неизвестных исходов внешнего вызова.

Подтверждённое исходное состояние по статическому снимку ветки:
- `ai_usage` одновременно хранит пользовательскую квоту, токены и стоимость/резерв, а глобальные лимиты вычисляются суммированием этих пользовательских строк;
- `begin_ai_request` резервирует сумму в `ai_usage` и создаёт `ai_requests` в одной транзакции;
- `_finish_ai_request` заменяет резерв фактической стоимостью либо освобождает его при известном fail;
- privacy revoke/account deletion удаляют `ai_usage`, `ai_requests` и часть reconciliation metadata;
- поэтому удаление пользовательской строки способно уменьшить глобальную сумму, а удаление request row может уничтожить единственный локальный ключ сверки незавершённого вызова.

Это вывод из исходного кода, не измеренный инцидент. G42 не меняет и не мигрирует текущие таблицы; они остаются MIXED_QUARANTINE до owner-approved ownership и migration plan.

## 2. Четыре независимых bounded contexts

| Контекст | Назначение | Удаляется вместе с пользовательским профилем? |
|---|---|---|
| Generation-scoped user quota | Лимит и использование функции конкретным пользователем/поколением/периодом | Да, по утверждённой политике |
| Global provider accounting | Резервы, подтверждённые расходы и неизвестная экспозиция сервиса по провайдеру/модели/периоду | Нет; не содержит пользовательского идентификатора |
| External operation journal | Попытка внешнего вызова, lease/fencing, UNKNOWN и reconciliation side effect | Нет автоматически; собственная минимизация/retention policy |
| Generation lifecycle journal | Закрытие поколения, revoke/delete workflow, checkpoints и audit | Не является бухгалтерским источником истины |

AI request orchestration связывает контексты стабильными opaque идентификаторами, но не сливает их в одну таблицу:
- `operation_id` — стабильный идентификатор одной логической попытки AI;
- `accounting_entry_id` — идентификатор неизменяемого accounting event;
- `provider_event_key` — идемпотентный ключ фактического provider usage event;
- `quota_entry_id` — отдельная ссылка на изменение пользовательской квоты;
- `external_operation_id` — ссылка на запись внешнего side-effect journal.

Ни один глобальный accounting record не содержит `user_id`, `generation_id`, Telegram ID, prompt, answer, финансовый профиль, charge/payment ID или стабильный пользовательский псевдоним. Связь между request и глобальным accounting event должна быть opaque и минимальной; таблица соответствия/ключи доступа — отдельное owner/legal решение. Не включать в глобальный журнал HMAC от user_id без утверждённой необходимости: детерминированный HMAC всё равно создаёт устойчивый идентификатор пользователя.

## 3. Модель данных — логическая, не физическая схема

### 3.1 Global budget bucket (изменяемая проекция)

Ключ: `(period, provider_code, model_route, currency_basis)`.

Минимальные поля:
- period (UTC calendar month или иной утверждённый бюджетный период);
- provider_code и model_route из allowlist;
- budget_currency (внутренняя валюта лимита, для продукта предполагается RUB);
- settled_cost_minor;
- reserved_cost_minor;
- unknown_exposure_minor;
- row_version;
- updated_at.

Это транзакционная проекция для быстрого решения «можно ли зарезервировать». Она не является append-only доказательством и должна полностью пересчитываться из accounting events. Глобальный request ceiling, если он нужен, учитывается отдельным счётчиком/событиями; его нельзя выводить из удаляемой пользовательской квоты.

### 3.2 Immutable global accounting events

Каждое событие — append-only запись с:
- accounting_entry_id;
- operation_id;
- provider_code, model_route, pricing_version;
- period;
- event_type;
- amount_minor, currency;
- amount_rub_kopecks и FX evidence, если исходная валюта не RUB;
- provider_event_key (nullable только для событий, ещё не подтверждённых провайдером);
- occurred_at и recorded_at;
- reference_to_entry_id для reversal/correction;
- safe evidence code/reference;
- schema_version.

Разрешённые типы:
- `RESERVATION_CREATED`;
- `RESERVATION_RELEASED`;
- `RESERVATION_MOVED_TO_UNKNOWN`;
- `PROVIDER_USAGE_CONFIRMED`;
- `PROVIDER_NO_CHARGE_CONFIRMED`;
- `PROVIDER_USAGE_ADJUSTMENT`;
- `PROVIDER_REFUND_OR_CREDIT`;
- `MANUAL_CORRECTION` (только с отдельной авторизацией и обязательной ссылкой на основание).

События не редактируются и не удаляются обычным lifecycle-кодом. Ошибка исправляется компенсирующим событием с точной ссылкой на исходную запись, причиной-кодом, актором/процессом и аудитом. Запрещены произвольные UPDATE суммы и «перезапись» исторического расхода.

### 3.3 Provider usage identity

Идемпотентность подтверждённого usage обеспечивается уникальностью:
- предпочтительно `(provider_code, provider_event_key)`, если провайдер предоставляет стабильный уникальный usage/event ID;
- иначе `(provider_code, operation_id, usage_component_key)` для компонентного usage, если его состав и повторяемость документированы;
- если провайдер не предоставляет ни стабильного event ID, ни надёжного operation correlation, автоматическая exactly-once атрибуция не доказуема: событие остаётся NEEDS_REVIEW и не создаёт повторное начисление при повторной загрузке одного и того же evidence batch.

Ключ не должен включать секреты или содержимое запроса. Для batch import дополнительно нужен стабильный provider batch ID + row identity/fingerprint, если поставщик их документирует.

### 3.4 Accounting operation state (проекция)

Состояния одной операции:
- `RESERVED`;
- `PROVIDER_STARTED`;
- `UNKNOWN`;
- `SETTLED`;
- `RELEASED`;
- `NEEDS_REVIEW`.

Состояние — проекция событий и CAS, не замена external operation state. `UNKNOWN` означает, что денежная экспозиция не определена; не является нулевой стоимостью или подтверждённым отказом.

## 4. Инварианты и расчётные уравнения

Все суммы в расчётах хранятся целыми minor units. Для RUB — целые копейки. Никаких float/REAL для денег.

Для каждого bucket:
- `settled_cost = Σ(PROVIDER_USAGE_CONFIRMED) + Σ(PROVIDER_USAGE_ADJUSTMENT) - Σ(PROVIDER_REFUND_OR_CREDIT)` с учётом корректирующих ссылок и правил знака;
- `reserved_cost = Σ(open reservation balances)` только по операциям в RESERVED/PROVIDER_STARTED;
- `unknown_exposure = Σ(conservative outstanding exposure)` по UNKNOWN/NEEDS_REVIEW, если исход не подтверждён;
- `budget_consumption = settled_cost + reserved_cost + unknown_exposure`;
- `available_budget = max(0, configured_budget - budget_consumption)`.

Каждое событие применяется к проекции не более одного раза. Повторный accounting_entry_id или provider_event_key не меняет сумму. Сумма проекции обязана равняться replay суммы immutable events + открытых резервов/unknown exposures; mismatch блокирует новые резервы до reconciliation.

Для одного operation:
1. При резервировании: увеличить reserved на `R`, добавить RESERVATION_CREATED.
2. При подтверждённом usage `A`: уменьшить open reserve на `R`, увеличить settled на `A`, добавить PROVIDER_USAGE_CONFIRMED; при `A > R` bucket проверяет фактическую экспозицию и переводит превышение в over-budget incident, но не скрывает реальную стоимость.
3. При доказанном отсутствии provider charge: уменьшить reserved на `R`, добавить RESERVATION_RELEASED и PROVIDER_NO_CHARGE_CONFIRMED.
4. При неизвестном исходе: перенести `R` из reserved в unknown_exposure; общий budget_consumption не уменьшается.
5. При последующем подтверждении неизвестного исхода: списать unknown exposure и одновременно учесть фактический settled cost либо доказанный нулевой charge в одной транзакции.
6. Частичный usage/несколько компонентов: каждый компонент имеет собственный stable component key; сумма компонентов должна быть согласована с provider invoice/evidence. Нельзя считать несколько повторно полученных snapshot как несколько расходов.

Резерв — оценка/верхняя граница, а не расход. Settled cost — подтверждённый расход. Unknown exposure — консервативная оценка риска. Эти три величины показываются раздельно в операционной диагностике.

## 5. Валюта и тарификация провайдера

- Внутренний лимит сервиса предполагается в RUB minor units (копейки), но это решение требует утверждения владельца.
- Если провайдер выставляет usage в другой валюте, сохраняются исходные amount/currency и точный FX conversion evidence: rate, source, timestamp, rate version и округление.
- Конвертация в RUB производится детерминированно через Decimal/целочисленную арифметику; правило округления фиксируется версией.
- Не использовать текущий рыночный курс для пересчёта исторического расхода.
- Pricing version и модельный маршрут фиксируются на момент reservation/usage. Изменение прайса не пересчитывает прошлые события.
- Налоги, VAT, минимальные платежи, бесплатные квоты, кредитные лимиты, скидки и провайдерские кредиты отражаются отдельными компонентами, только если подтверждены документами провайдера.
- Нельзя подменять фактический provider invoice расчётом по токенам, если invoice/usage evidence доступен. Токенная оценка допустима только как provisional estimate и не должна называться подтверждённым расходом.

## 6. Транзакционные границы и lock order

### 6.1 Reservation

Одна короткая транзакция, без сети:
1. Получить global bucket lock первым (period/provider/model route).
2. Получить общий generation per-user mutex, exact generation row и consent/entitlement/quota locks в порядке G41.
3. Проверить budget bucket и user quota.
4. Создать user quota reservation, AI request intent, external operation PREPARED и global RESERVATION_CREATED event.
5. Обновить global bucket projection с exact row_version/CAS.
6. Commit всех записей атомарно в рамках поддерживаемого adapter/UoW boundary.

Если невозможно обеспечить атомарность между bounded contexts в одной БД, это должно быть решено явным coordinator+saga с durable compensation и UNKNOWN semantics; нельзя молча делать последовательные независимые commits и считать их атомарными.

### 6.2 Provider call

- Claim/start внешней операции и переход accounting state в PROVIDER_STARTED фиксируются до network call.
- Вызов провайдера выполняется вне DB transaction и без удержания global/user locks.
- В provider request передаётся стабильный correlation/idempotency key только при подтверждённой поддержке и документированном семантическом контракте провайдера.

### 6.3 Settlement / known no-charge / unknown

- Взять global bucket lock первым.
- Затем exact operation/accounting request locks и требуемые user quota records в утверждённом общем lock order.
- В одной транзакции append event(s), обновить global projection, operation/accounting state и user quota usage; все CAS/rowcount должны совпасть.
- Если user/generation linkage уже закрывается или удаляется, global accounting settlement всё равно завершается по минимальному operation/accounting identity. Отсутствие product profile не может блокировать учёт реального расхода.
- При stale token/version, duplicate event или mismatch не повторять внешнюю операцию; отклонить mutation и отправить запись на reconciliation.

G41 lock order уточняется: global bucket lock остаётся первым только для транзакций, меняющих global reserve/settlement. Revoke/delete не берёт global lock, если не меняет глобальные accounting balances. Любая операция, которой нужны оба lock domain, обязана брать global bucket → generation_user_locks → generation → consent → quota → AI request → external operation → accounting rows. До реализации порядок должен быть сверен с G34 и реальными payment/storage locks.

## 7. UNKNOWN, timeout и reconciliation

- Timeout после возможной отправки провайдеру переводит reserve в unknown exposure, а external operation — в UNKNOWN/NEEDS_REVIEW.
- Неизвестный reserve не освобождается по TTL, перезапуску процесса, истечению lease, закрытию поколения или удалению аккаунта.
- Lease expiry означает необходимость reconciliation, а не доказательство отсутствия provider charge.
- Release допускается только при доказанном not-sent либо authoritative provider evidence of no charge.
- Если usage evidence найден, settle по exact operation/provider event identity.
- Если provider usage history недоступна или неоднозначна, сохранить NEEDS_REVIEW и консервативную unknown exposure; оператор не может вручную объявить zero-cost без evidence.
- Admin correction требует отдельной роли, двухэтапного подтверждения, основания/evidence reference и append-only audit. Оператор не может менять raw totals.
- Reconciliation не повторяет provider call и не доставляет старый AI ответ.
- Неизвестные записи не должны автоматически списываться из пользовательской квоты после закрытия поколения без утверждённой policy; глобальная экспозиция остаётся независимо от quota lifecycle.

## 8. Удаление данных и минимизация

Глобальный ledger не содержит прямых или стабильных косвенных пользовательских идентификаторов. При удалении:
- пользовательская квота и product profile очищаются по approved lifecycle procedure;
- global provider events и bucket projection остаются неизменными;
- unresolved operation/reconciliation identity сохраняется только в минимальном виде и только в рамках approved retention/legal basis;
- таблица связи opaque operation_id с user/generation (если она вообще необходима) имеет отдельный доступ, ключ custody, срок хранения и процедуру crypto-detach/deletion;
- после detach глобальная бухгалтерская сумма и provider invoice reconciliation остаются возможными;
- deletion replay после backup restore выполняется до запуска workers и не пересоздаёт user linkage.

Нельзя утверждать, что глобальный журнал автоматически освобождён от требований персональных данных только потому, что в нём нет user_id: корреляция, контекст и возможность повторной идентификации должны быть проверены legal review.

## 9. Доступ, retention и контроль

Предлагаемые роли:
- runtime bot: создавать reservation и подтверждать обычные provider outcomes только через coordinator; читать минимальную проекцию для лимита;
- background worker: обрабатывать только выданные ему lease/operation scope;
- finance/owner reviewer: читать bucket totals, provider evidence references и unresolved counts; без доступа к prompt/answer;
- reconciliation operator: выполнять двухэтапное подтверждение и corrections в пределах отдельной роли;
- migration operator: временный ограниченный доступ к schema/migration evidence.

Сроки хранения, удаление provider evidence, backup TTL, audit retention и основания обработки не задаются техническим документом. Они требуют D-02/D-09/D-10 owner/legal approval. Не использовать «хранить всегда» как технический default.

Обязательные операционные сигналы:
- budget consumption, settled/reserved/unknown split;
- количество и возраст UNKNOWN/NEEDS_REVIEW;
- projection-vs-event replay mismatch;
- duplicate provider event;
- provider actual > reserve;
- over-budget incident;
- failed/partial transaction;
- missing pricing/FX evidence;
- unlinked/ambiguous provider event.

## 10. SQLite/PostgreSQL parity и acceptance tests

До изолированной реализации определить одинаковые контракты для обоих backend. Требуемые тесты (не запускались в рамках G42):
1. Reservation атомарно создаёт quota reserve, AI request, external operation, global event и bucket projection.
2. Любая ошибка на каждом шаге откатывает все связанные изменения.
3. Два независимых PostgreSQL connection не превышают один global bucket budget при конкурентном reserve.
4. Два разных пользователя корректно конкурируют за один provider/model/period bucket.
5. Конкурентный settlement/release одного operation создаёт ровно один terminal accounting event.
6. Повторный provider_event_key не удваивает settled cost.
7. Повторная загрузка одного usage batch идемпотентна.
8. Stale lease/fencing token не может settle/release/resolve unknown.
9. Lease expiry переводит в reconciliation, не освобождая unknown exposure.
10. Known-not-sent release уменьшает reserve ровно один раз.
11. UNKNOWN → confirmed usage атомарно переносит unknown в settled без промежуточного освобождения бюджета.
12. UNKNOWN → confirmed no-charge освобождает exposure ровно один раз.
13. Actual cost выше reserve отражается полностью и вызывает over-budget alert.
14. FX conversion воспроизводится точно и не использует float.
15. Reversal/correction ссылается на original event и не переписывает его.
16. Удаление user quota/profile не меняет global settled/reserved/unknown totals.
17. Закрытие generation во время provider call подавляет delivery, но не блокирует accounting settlement.
18. Deletion/restore replay не удаляет global ledger и не возрождает user linkage.
19. Schema repeated-init и interrupted migration не создают дубли и не теряют события.
20. SQLite BEGIN IMMEDIATE и PostgreSQL row locks/CAS дают одинаковые бизнес-результаты.
21. Projection rebuild из immutable events совпадает с текущей bucket projection.
22. Неизвестная валюта, pricing version или provider event identity блокирует автоматическое settlement и отправляет запись в review.
23. Роль runtime не может выполнять manual correction или читать user linkage.
24. Сбой после provider acceptance, но до local commit, восстанавливается по reconciliation без повторного provider call.

Тесты должны использовать disposable isolated DB, независимые соединения, fault injection и deterministic barriers. Никаких runtime/pytest/Actions запусков до существующего разрешительного окна и отдельной авторизации.

## 11. Owner decisions и блокирующие вопросы

G42 не принимает решения вместо владельца. До физической схемы/кода требуется:
- D-02: утвердить глобальный accounting ledger, opaque identity strategy, key custody, access и retention;
- D-05: утвердить reserve policy, provider event identity, unknown exposure и invoice reconciliation;
- D-08: утвердить связь settlement/delivery и поведение после revoke;
- D-09: утвердить backup/restore/deletion replay и retention;
- D-10: legal review персональных данных, бухгалтерских/налоговых доказательств, provider processors и потребительских требований;
- G34/G41: owner approval canonical lifecycle state machine, operation protocol и общий lock order;
- утвердить RUB как внутреннюю валюту лимита и конкретную FX/pricing evidence policy;
- решить, какие provider/model routes поддерживаются и какие источники usage evidence считаются authoritative.

До этих решений запрещены: DDL, backfill, перенос текущих AI таблиц, изменение revoke/delete handlers, удаление/перенос unresolved request records, изменение global budget runtime path, provider calls, production rollout и заявления о готовности платного AI.

## 12. Порядок дальнейшей работы

1. Получить owner/legal решения и утвердить G34/G41/G42 boundaries.
2. Завершить полный repository caller inventory и классификацию legacy AI APIs (B13).
3. Утвердить версионированный event catalog, DTO/UoW и projection rebuild contract.
4. Сверить G25 ownership manifest и G36 access/retention register; разрешить MIXED_QUARANTINE только после evidence.
5. Разработать versioned expand-only SQLite/PostgreSQL schema/migration matrix.
6. Реализовать pure accounting transition model и synthetic tests; затем isolated DB adapters.
7. Интегрировать coordinator с generation mutex и external operation fencing.
8. Добавить deletion/restore, provider reconciliation и concurrency fault-injection suites.
9. Выполнять runtime tests только по действующему разрешительному правилу проекта.
10. Production rollout — только после owner approval, release evidence, backup/restore/rollback rehearsal и отдельного разрешения.

## 13. Проверка и неизменённые области

- G42 — только архитектурный документ.
- Python source, тесты и исполняемые схемы не менялись.
- pytest/runtime tests и GitHub Actions не запускались.
- Не подключались SQLite/Neon/production DB; DDL, migration и backfill не выполнялись.
- Не вызывались AI providers или Telegram API.
- Infrlo, production environment, secrets, deployment и PR workflow не затрагивались.
- PR #8 остаётся Draft/open/unmerged; topology не изменялась.
