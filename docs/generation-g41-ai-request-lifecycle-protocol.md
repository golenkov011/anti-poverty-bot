# G41 — AI request lifecycle protocol: generation fence, provider operation and accounting

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: архитектурный контракт для owner review. Не является разрешением на реализацию, DDL, миграцию или изменение production.

## 1. Цель и границы

G41 объединяет результаты G18, G33, G37–G40 в целевой протокол одного платного AI-запроса:
- точная привязка запроса к одному immutable UserDataContext;
- атомарная проверка privacy consent, AI consent, generation и entitlement перед резервированием;
- безопасный вызов провайдера без удержания DB-транзакции;
- отдельный учёт пользовательской квоты и глобальных затрат провайдера;
- timeout/UNKNOWN без слепого повторного вызова;
- финальная проверка контекста и согласия перед отправкой ответа в Telegram;
- гонки с AI-only revoke, privacy revoke и удалением аккаунта;
- PostgreSQL/SQLite parity.

Документ не меняет текущий код. До owner review G34 и решений D-01…D-10 запрещены AI lifecycle adapters, DDL и handler integration.

## 2. Нормативные архитектурные принципы

1. **Один контекст на весь сценарий.** UserDataContext захватывается при начале операции и не перечитывается как «текущий» в середине диалога. Он содержит user_id, generation_id, generation_no, consent_version и captured_at. AI consent policy/event identity должна быть добавлена к контекстному доказательству отдельным immutable полем или ссылкой после согласования модели.
2. **Нет согласия — нет запроса.** Проверяются точные действующие privacy и AI consent для захваченного поколения. Entitlement не заменяет consent.
3. **Reservation и revoke сериализуются.** Одна durable per-user lifecycle mutex/fence используется резервированием, AI-only revoke, privacy revoke, account deletion и generation close.
4. **Нет сети внутри транзакции.** Провайдер вызывается только после commit durable request intent и reservation.
5. **Неизвестный исход не равен ошибке без списания.** Timeout после возможной отправки переводит provider operation в UNKNOWN/NEEDS_REVIEW; повторный вызов запрещён без проверяемого доказательства, что первый вызов не был принят.
6. **Разделены журналы.** Generation lifecycle journal, external side-effect journal, AI request/accounting ledger, consent evidence и deletion ledger — разные bounded contexts. Нельзя использовать один вместо другого.
7. **Удаление продукта не должно искажать общий бюджет провайдера.** Глобальная сумма расходов не вычисляется из удаляемой пользовательской квоты.
8. **Доставка ответа — отдельный fenced side effect.** Успешный ответ провайдера и списание не дают автоматического права отправить ответ после отзыва согласия/закрытия поколения.
9. **Fail closed.** Недоступность consent store, generation repository, accounting ledger, неизвестная версия политики, mismatch или stale fence блокируют новые вызовы и доставку.
10. **Никакого неявного согласия.** /start, оплата, активная подписка, наличие старых данных и продолжение диалога не создают privacy/AI consent.

## 3. Область и связь журналов

### 3.1 Generation lifecycle journal
Используется для открытия/закрытия поколения и длительных privacy/delete операций:
- user_data_generations;
- generation_user_locks (durable PostgreSQL per-user mutex; SQLite BEGIN IMMEDIATE);
- generation_operations, steps, audit, lifecycle notification outbox.

Он решает, активно ли поколение и можно ли выполнять product операции.

### 3.2 External side-effect journal
external_operations хранит lifecycle конкретного внешнего вызова, с domain=PRODUCT, точным generation_id, lease owner/token, fencing_version и UNKNOWN/NEEDS_REVIEW. Для одного AI запроса операция должна иметь стабильный operation_id и fingerprint, не содержащий prompt/answer.

external_operation_notifications остаётся notification-intent ledger; он не является полноценным delivery outbox.

### 3.3 AI request/accounting ledger
Отдельная bounded context отвечает за request identity, reserved/provider_started/unknown/settled/failed/needs_review, резерв/фактическую стоимость, токены, generation_id и policy evidence reference, provider correlation metadata и settlement/reconciliation identity.

AI ledger не заменяет external operation journal: первый — финансовый учёт и пользовательская квота, второй — fencing и доказательство попытки внешнего side effect. Связь между ними — один стабильный operation_id/request_id.

### 3.4 Независимый глобальный бюджет
Глобальные затраты/резервы провайдера должны храниться в отдельном operational accounting ledger, не удаляемом при удалении пользовательского product data. Уникальность provider usage event предотвращает повторное начисление. Текущий SUM(ai_usage.cost_kopecks) не может оставаться единственным источником global spend ceiling, поскольку ai_usage удаляется при revoke/delete.

### 3.5 Consent evidence и deletion ledger
- Consent evidence фиксирует явное предоставление/отзыв конкретной версии политики и область действия.
- Deletion ledger/tombstone фиксирует закрытие/удаление поколения и предотвращает воскрешение данных после restore.
- Ни один из этих журналов не должен содержать prompt, answer, диагноз, финансовые ответы или секреты.
- Сроки хранения, поля доказательства, права доступа и законные основания требуют owner/legal approval.

## 4. Стабильная идентичность AI запроса

Предлагаемый immutable request envelope:
- operation_id UUID — один идентификатор во всех связанных AI request/external operation/accounting records;
- user_id;
- generation_id UUID + generation_no;
- captured consent policy version/digest;
- AI consent event/reference + policy version/digest;
- tariff/feature code and quota period;
- request fingerprint (hash of approved normalized request metadata; never persist raw prompt in journals);
- provider/model route code;
- created_at UTC.

Запрещено сохранять в operation fingerprint, audit, generic metadata или логи исходный вопрос/ответ, полный финансовый профиль/диагноз, BOT_TOKEN, DATABASE_URL, API key, платёжные payload/charge IDs и необработанные provider request/response bodies.

Если для поддержки или reconciliation требуется минимальный provider request ID, он хранится как opaque reference с ограниченным доступом и утверждённым retention.

## 5. Канонический жизненный цикл запроса

| Этап | Транзакция/внешний вызов | Условия и результат |
|---|---|---|
| 0. Capture | read/fenced context | Захватить один UserDataContext и точные consent evidence refs; не использовать mutable «latest» позже |
| 1. Reserve | DB transaction | Под общей per-user fence проверить generation ACTIVE, privacy+AI consent, policy versions, subscription/feature entitlement, quota; создать AI request + external operation PREPARED + user quota reserve + global budget reserve |
| 2. Claim | DB transaction | Получить lease с owner/token/fencing_version; проверить точное состояние и context |
| 3. Start | DB transaction | Записать, что внешний вызов разрешён/начат, до сети; операция RUNNING |
| 4. Provider call | network, no DB lock | Один вызов с bounded timeout; idempotency/correlation передавать только если поддерживается и документировано провайдером |
| 5a. Known success | DB transaction | Сверить exact operation/fence; записать provider usage event и user quota settlement exactly once; operation SUCCEEDED |
| 5b. Known not sent | DB transaction | Освободить соответствующий reserve exactly once; operation RETRYABLE_FAILURE/CANCELLED по доказанному исходу |
| 5c. Unknown | DB transaction | Зафиксировать UNKNOWN/NEEDS_REVIEW; удержать консервативный резерв; запретить автоматический повтор |
| 6. Delivery fence | DB transaction/read under same user lifecycle fence | Проверить exact captured generation ACTIVE, privacy+AI consent still effective, entitlement/policy still valid; создать durable delivery intent |
| 7. Telegram send | network | Отправить только при положительном final fence; не держать DB lock |
| 8. Delivery result | DB transaction | Подтвердить delivered либо DELIVERY_UNKNOWN; reconciliation не повторяет provider call и не пересчитывает usage |

Никакой этап не подменяет доказательство другого: provider success ≠ accounting settled ≠ Telegram delivered.

## 6. Сериализация и lock order

### 6.1 Предлагаемый единый порядок блокировок

Чтобы избежать deadlock между глобальным бюджетом и per-user lifecycle:
1. global AI budget period row/lock (только операции, меняющие глобальный reserve/settlement);
2. generation_user_locks(user_id) persistent mutex;
3. exact user_data_generations row;
4. consent current projection/event scope;
5. generation-scoped user quota row;
6. exact AI request row;
7. external operation row;
8. accounting event row.

Все операции, которые берут несколько этих блокировок, соблюдают один порядок. Revoke/delete не должны брать global budget lock, если они не изменяют глобальный бюджет; они берут user lifecycle mutex и закрывают возможность новых reservations. Provider network и Telegram send выполняются вне транзакции.

Это предложение должно быть сверено с G34 coordinator, текущими payment locks и фактическими SQL adapters до реализации. Не создавать альтернативную AI-only per-user mutex, если generation_user_locks будет утверждён как общий fence.

### 6.2 PostgreSQL
- Persistent per-user mutex row: INSERT ON CONFLICT DO NOTHING, затем SELECT FOR UPDATE.
- Затем exact generation row FOR UPDATE и consent/quota/request rows в согласованном порядке.
- Глобальный AI budget row/period lock берётся первым только в reserve/settle, не в revoke.
- Каждый переход — exact expected state + row_version/fencing_version CAS, rowcount=1; mutation + audit/accounting event — одна транзакция.
- Advisory lock по периоду может остаться для сериализации общего лимита, но он не заменяет user lifecycle mutex.

### 6.3 SQLite
- BEGIN IMMEDIATE до первого lifecycle/consent/quota read.
- Те же state transitions, CAS predicates, rowcount assertions и видимые результаты, что и PostgreSQL.
- Нельзя считать SQLite write serialization достаточным тестом PostgreSQL lock correctness.

## 7. Поведение при AI consent revoke

1. Получить explicit confirmation от пользователя в существующем UX; не считать команду/открытие меню подтверждением, если текущий flow требует отдельного действия.
2. В одной fenced транзакции записать withdrawal event/effective state и запретить новые AI reservations для точного generation/policy scope.
3. Уже подготовленный запрос, доказанно не отправленный провайдеру, можно отменить и освободить резерв.
4. CLAIMED/RUNNING/UNKNOWN запрос нельзя автоматически объявить неотправленным. Он проходит reconciliation по точному operation_id.
5. Если provider outcome confirmed, accounting settlement обязателен независимо от того, разрешена ли доставка ответа.
6. Final delivery fence не пропустит ответ после revoke.
7. AI revoke не обязательно закрывает всё generation, если privacy consent остаётся активным; он закрывает только AI capability для соответствующего scope.
8. Повторный AI consent создаёт новое событие и policy evidence; не переоткрывает автоматически старые UNKNOWN requests и не отправляет старые ответы.

## 8. Поведение при privacy revoke и account deletion

1. Закрытие generation и создание lifecycle operation должны происходить атомарно под общим user mutex, согласно owner-approved G34 procedure.
2. Сразу блокируются новые AI/product reservations.
3. Уже начатые provider calls не отменяются предположением. Их состояние сохраняется в bounded reconciliation records.
4. Product prompts/answers/financial summaries очищаются согласно approved retention; если не сохранялись — не создавать их ради аудита.
5. Минимальный accounting evidence и global provider spend сохраняются отдельно от user product profile, если это разрешено утверждённой политикой.
6. Deletion tombstone/ledger receipt должен быть подтверждён до очистки и replayed before workers after restore.
7. AI request rows, нужные для unresolved billing reconciliation, нельзя физически удалять до разрешения retention/reconciliation policy. Их следует отделить от user-owned quota/projection и минимизировать идентифицирующие поля.
8. После завершения revoke/delete старый context никогда не становится ACTIVE снова; новое поколение возможно только по отдельному явному согласию и новым UUID.

Точный баланс «право на удаление / минимальное финансовое доказательство / провайдерская сверка» — обязательное legal/owner decision, не решается этим техническим документом.

## 9. Provider outcome и retry matrix

| Evidence | Operation state | Reserve/accounting | Повтор provider call |
|---|---|---|---|
| Не вышли из PREPARED; provider start не фиксировался | CANCELLED | reserve можно release exactly once | Допустим только как новый явный запрос при active consent |
| Provider call точно не отправлен | RETRYABLE_FAILURE | release reserve exactly once | Только с новым или approved same operation policy после доказательства not-sent |
| Provider подтвердил успех и usage | SUCCEEDED | settle actual cost exactly once | Запрещён |
| Provider явно подтвердил отказ без биллинга | RETRYABLE_FAILURE/FAILED | release reserve exactly once | Новый запрос после проверки лимита/согласия |
| Timeout после возможной отправки | UNKNOWN | reserve удерживается; global budget conservatively reserved | Запрещён до reconciliation |
| Provider ответ есть, локальный settlement не завершён | UNKNOWN/NEEDS_REVIEW | не освобождать reserve; reconcile by exact operation_id | Запрещён |
| Telegram delivery timeout | delivery UNKNOWN | provider usage остаётся settled | Provider call не повторять; доставка — отдельная approved duplicate policy |

Provider idempotency не предполагать. Даже если SDK поддерживает request IDs, использовать их можно только после проверки документации конкретного provider/model route и фактического поведения.

## 10. Global spend и user quota — две независимые метрики

- User quota: лимит пользователя/тарифа за период, scoped to generation; удаление product data не меняет факт использования глобальных ресурсов.
- Global budget: общий денежный лимит сервиса за период; начисляется по immutable provider usage events и не зависит от наличия пользовательской строки ai_usage.
- Reservation: global reserved amount учитывается до provider call; settlement переводит reserve в actual cost; known-not-sent release возвращает reserve.
- Unknown: резерв не снимается до reconciliation/approved conservative expiry policy.
- Идемпотентность: один provider usage event per operation_id/provider event identity; повторное получение не удваивает сумму.
- Тарифный user quota reset не сбрасывает global budget ledger.
- Deletion/revoke не удаляет глобальные accounting events; доступ к деталям и retention определяются отдельно.

## 11. Admin reconciliation

Операторский процесс остаётся двухэтапным и требует независимой проверки provider outcome:
- bounded list unresolved requests (без prompt/answer);
- exact request/operation ID review;
- подтверждение admin identity, timestamp, outcome и evidence reference;
- fresh claim lease + fencing token;
- exact CAS на operation/request/confirmation;
- settled/failed/unknown исход;
- audit event в той же транзакции, что и accounting update;
- повторное подтверждение с другим payload или stale fencing version отклоняется;
- неопределённый исход остаётся NEEDS_REVIEW, а не превращается в «failed» для освобождения денег.

PostgreSQL должен иметь тесты полной parity с SQLite: prepare, claim, expiry, stale admin, settle, fail, reserve mismatch, rollback и конкурентный revoke/delete.

## 12. Telegram delivery

Ответ AI может быть отправлен только после final fence:
- точный UserDataContext всё ещё совпадает;
- generation ACTIVE;
- privacy consent и AI consent не отозваны;
- версия policy и provider route всё ещё разрешены;
- operation/accounting outcome settled;
- пользовательский entitlement действителен по утверждённой policy.

Перед network send фиксируется notification intent. После timeout фиксируется DELIVERY_UNKNOWN. Повторная доставка регулируется отдельной политикой duplicate-safe message delivery; она не должна запускать AI provider повторно.

Если lifecycle fence нельзя удерживать на время Telegram API (не удерживать DB lock через сеть), delivery intent должен включать точный generation/consent fence version, а результат отправки после сети принимается только при точном CAS. Вопрос, допустимо ли завершить отправку, если revoke случился уже после final check, требует owner/legal выбора семантики (linearization point: durable delivery authorization vs actual Telegram acceptance).

## 13. Обязательные acceptance criteria

1. Один immutable context используется от входа до доставки.
2. Нельзя резервировать без точных active privacy + AI consent и active generation.
3. AI revoke и reserve имеют единую сериализацию; в гонке существует ровно один допустимый serial order.
4. Privacy revoke/delete и reserve имеют единую сериализацию; после close fence старый context не резервирует запросы.
5. Нет provider network call внутри DB transaction.
6. Timeout/unknown никогда не освобождает reserve автоматически и не повторяет provider call.
7. Settlement и provider usage event exactly-once по stable operation identity.
8. Удаление пользовательской квоты не изменяет global spend total.
9. После revoke/close final delivery fence suppresses stale answer.
10. PostgreSQL и SQLite дают одинаковые бизнес-результаты под независимыми соединениями.
11. Admin reconciliation работает на обоих backend с exact fencing/CAS.
12. Старый backup + deletion replay не восстанавливает доступ и не запускает worker до replay.
13. Ни один журнал/лог не содержит prompt, answer, финансовый профиль или секрет.
14. Все transitions имеют append-only audit codes/references, не raw payload.
15. Повторное согласие открывает новый generation и не наследует AI consent/requests.

## 14. Owner decisions required before implementation

G41 не закрывает следующие решения:
- G34: утвердить canonical lifecycle states, transition matrix, procedure graphs, skip rules и legacy APPLIED handling.
- D-02: утвердить отдельный глобальный accounting ledger и его retention/access.
- D-03: утвердить consent evidence schema, AI consent scope и policy versioning.
- D-05: определить in-flight provider call behavior on revoke/delete и неизвестные исходы.
- D-08: утвердить delivery linearization semantics и дублирующую отправку.
- D-09: утвердить key/identifier custody and minimization.
- D-10: утвердить deletion ledger, legal retention, provider processors, controller/operator and recovery obligations.
- Утвердить lock order с GenerationRepository, payment bounded context и существующими transaction helpers.

До утверждения нельзя добавлять новый AI-specific mutex вместо общего generation fence; менять consent/revoke/delete handlers; физически удалять или переносить AI request/reconciliation rows; добавлять global budget/consent DDL; запускать provider calls или реальные оплаты; объявлять AI paid feature production-ready.

## 15. Work sequence after approval

1. Owner records decisions and approves G34 + G41 contract.
2. Update immutable consent event and generation-context domain types.
3. Define AI request/accounting DTOs, repository/UoW protocols and state transition functions (pure only).
4. Define exact physical schema/migration matrix for SQLite/PostgreSQL and access/retention classes.
5. Implement isolated disposable DB adapters with row locks/CAS and schema fingerprints.
6. Implement coordinator integration with generation lifecycle mutex; no network inside UoW.
7. Integrate /ask, /ai_revoke, /revoke_privacy, /delete_me, admin reconciliation and Telegram delivery final fence.
8. Add deterministic concurrency/fault-injection tests on both backends.
9. Run full tests only under the project's approved test window/explicit permission; no Actions before permitted date/approval.
10. Owner review, release evidence, backup/replay/rollback rehearsal; only then consider production rollout.

## 16. Verification and non-changes

- This document is design-only.
- No Python source or tests changed.
- No pytest/runtime tests or GitHub Actions run.
- No database/Neon/SQLite production connection, DDL, migration or backfill.
- No AI provider or Telegram API call.
- No Infrlo, production environment, secrets, deployment or PR workflow changes.
- Existing PR topology remains unchanged.
