# G89 — Аудит полноты repository/coordinator contracts и gap register

**Статус:** STATIC CONTRACT COMPLETENESS REVIEW  
**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Источники:** текущие pure modules, fakes, tests и G88/G79/G80/G86/G87.  
**Ограничения:** чтение исходников и создание документа. Runtime-код, схемы, БД, тесты, компиляция, Actions, Neon, Infrlo, Telegram, AI provider, production и PR workflow не запускались/не изменялись.

## 1. Цель и критерии

G89 проверяет, закрывают ли существующие Protocols все необходимые операции и можно ли реализовать SQLite/PostgreSQL adapters без неявных допущений.

Оценивались:
1. Полнота методов относительно сценариев и G80 caller inventory.
2. Полнота транзакционных границ/UoW.
3. Наличие owner context, lifecycle/payment lock, fencing и идемпотентности.
4. Возможность восстановления после crash/UNKNOWN.
5. Наличие fake/contract tests для всех публичных интерфейсов.
6. Отсутствие смешения PAYMENT, PRODUCT, AI accounting и CONSENT evidence.

## 2. Проверенная версия источников

| Файл | Blob SHA |
|---|---|
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` |
| `product_repository_contract_fakes.py` | `671f45a647fcd0c94a3bc7fccc71692efb38103f` |
| `tests/test_product_repository_contract.py` | `621038ac1914f046fda5e48cf242366a93cfd36f` |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` |
| `external_operation.py` | `18ab2b92b7b81efc3832c8810d95fb812cead97a` |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` |
| `external_operation_contract_fakes.py` | `1ea53c670a4b769ef6de7f97401324fbd663fb1c` |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` |
| `commercial.py` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` |
| `G88` | `8e8ec6141c4eb9539d0c3622a836dc89930890bc` |

## 3. Общая оценка

| Bounded context | Контракт | Completeness |
|---|---|---|
| Generation lifecycle | `GenerationRepository/UnitOfWork` | PARTIAL — базовые generation/operation records и CAS есть; close saga orchestration, consent evidence and deletion ledger ports отсутствуют |
| Product core | `ProductRepository` и core UoW | PARTIAL — диагностические/задачные операции описаны, но не весь legacy caller surface и не все доменные разделения |
| Product plan | `ProductPlanRepository/UnitOfWork` | PARTIAL — query/progress и task carry-forward есть; нет явного receipt/operation API для ряда повторяемых side effects |
| Expense breakdown | `ExpenseBreakdownRepository/UnitOfWork` | PARTIAL — CRUD есть, но нет полноценного report lifecycle/retention evidence contract |
| Reminder settings | `ReminderSettingsRepository/UnitOfWork` | PARTIAL — settings only; это не durable delivery queue |
| Reminder delivery | `ReminderQueueRepository` + Gateway | PARTIAL — occurrence/lease/auth/receipt contract есть; нет конкретного coordinator/worker API и доказанного lock-sharing с lifecycle fence |
| External operations | Repository/UoW + Coordinator | PARTIAL — state/lease/audit/notification ports есть; нет durable adapters and integrated domain callers |
| Payment | Нет отдельного repository Protocol | MISSING |
| AI global accounting | Нет отдельного accounting repository Protocol | MISSING |
| AI request lifecycle | G44 design contract only | MISSING as runtime Protocol/adapter |
| Startup readiness/migrations | Нет отдельного readiness/migration runner implementation | MISSING |

Наличие pure Protocol не означает, что backend реализован. Ни один concrete SQLite/PostgreSQL adapter в этом scope не найден.

## 4. Generation contract — точные gaps

Текущий Generation UoW поддерживает:
- lock/get exact generation;
- get active generation;
- insert opening generation + operation;
- CAS state transition по row_version;
- read/insert/update operation;
- bounded unresolved scan;
- repository-level schema_ready.

Не хватает для полного OPS1-F/OPS1-C:
1. Атомарного API capture/validate immutable UserDataContext на основании current primary consent evidence.
2. Consent evidence repository: grant/revoke event append, version/policy hash, source and timestamp.
3. Явной операции перехода ACTIVE → CLOSING, которая в одном UoW создаёт close operation, фиксирует reason/procedure version и блокирует новых writers.
4. Процедурного registry interface: immutable procedure key/version + deterministic step definitions/dependencies.
5. Step journal DTO/API: prepare/claim/finish/UNKNOWN/reconcile/checkpoint, exact fencing and evidence refs.
6. Deletion ledger append/get/receipt verification port; внешний ledger не должен исчезать при очистке product rows.
7. Recovery API для bounded step scans, stale leases, operator review and final postconditions.
8. Explicit new-generation creation gate: предыдущий close COMPLETED + fresh explicit consent; нельзя выводить consent из наличия старого профиля.

**Вывод:** текущий GenerationRepository — базовый persistence contract, не lifecycle coordinator и не полный close-saga repository.

## 5. Product contracts — точные gaps

### 5.1 Core Product UoW

Сильные стороны:
- immutable UserDataContext передаётся при создании UoW;
- contract требует одну транзакцию без внутренних commit/second connection;
- есть diagnostic finalization command/receipt;
- complete/reschedule включают точные CAS-предусловия;
- schedule event должен быть атомарен с reschedule;
- fake проверяет rollback, generation isolation и idempotency fingerprint.

Недостающие/неоднозначные части:
1. Не задано универсальное правило exact owner identity для всех DTO: часть DTO несёт только user_id, а generation owner берётся из UoW; адаптер обязан связывать каждую запись с ProductOwnerKey и не доверять полям caller.
2. Нет отдельного command/receipt API для повторяемых plan/task operations вне diagnostic finalization: plan revision, task batch, carry-forward, rebalance.
3. Нет явной операции архивирования/закрытия плана с ожидаемым revision/version и operation receipt.
4. Не все caller операции из G80 представлены отдельными методами: history/snapshot/task operations частично покрыты, но необходимо сверить каждый caller row с методом и статусом миграции.
5. Expense report и debt/savings plan FSM — разные модели хранения. Нельзя считать ExpenseBreakdownRepository контрактом для debt/savings wizard drafts; текущие drafts остаются временными FSM данными.
6. Нет общего contract для consent-gated product delivery; это application-level authorization port, не обязанность обычного Product UoW.
7. Не определено физическое владение и retention для diagnostic operation receipts/HMAC keys, включая rotation и restore.
8. Product UoW не должен включать внешние Telegram/AI вызовы.

### 5.2 Разделённые Product repositories

- ProductPlanRepository содержит план/календарь/историю/прогресс/task reminders.
- ExpenseBreakdownRepository содержит expense breakdown CRUD.
- ReminderSettingsRepository содержит только user reminder settings.
- Эти интерфейсы требуют собственных contract fakes/tests; существующий FakeProductUnitOfWork реализует core ProductUnitOfWork, но не доказывает соответствие трём разделённым UoW.

Нельзя объединять эти fakes в один fake и утверждать, что весь product scope проверен.

## 6. Reminder contract — точные gaps

Существующий ReminderQueueRepository определяет:
- list due occurrences;
- claim с lease;
- authorize_delivery с UserDataContext и fence_version;
- mark_delivered;
- mark_unknown;
- release_confirmed_unsent.

Существующий Gateway определяет send(occurrence, authorization) → receipt.

Для реализации ещё нужно определить:
1. Как occurrence materialized exactly once из user_reminders/task_reminders и какой ключ уникален.
2. Как authorization сериализуется с общим generation lifecycle mutex; отдельная локальная проверка контекста без общей блокировки недостаточна.
3. Как entitlement проверяется через narrow port и повторно проверяется непосредственно перед send.
4. Где хранится содержимое/шаблон сообщения: в очереди только минимальные ссылки, не финансовый текст.
5. Как обрабатывается timeout Telegram send и какие evidence доступны для reconciliation.
6. Как recurrence advancement связывается с exact occurrence, lease token, fence version и delivery receipt.
7. Как отменяются pending occurrences при generation close.
8. Нужен ли общий delivery coordinator для reminder и AI message; общий gateway не должен объединять разные consent/entitlement policies.

**Вывод:** интерфейс задаёт полезные primitives, но end-to-end reminder application contract ещё не завершён.

## 7. External operation contract — точные gaps

Сильные стороны:
- PRODUCT и PAYMENT scope различены;
- lock_product_context и lock_payment_scope отдельные;
- operation status/lease/fencing/CAS заданы;
- audit append-only;
- notifications отдельны от business completion;
- bounded due/unresolved scans;
- UNKNOWN исключён из автоматического due scan;
- fake содержит snapshot rollback, audit and idempotency checks.

Остаётся определить/доказать:
1. Как DB UoW гарантирует один и тот же физический lifecycle mutex с GenerationRepository/Product/AI UoW. Раздельные adapters с разными lock tables не создают общий fence.
2. Как lock order выполняется при одновременной необходимости global AI budget + lifecycle + external operation; согласовать с G41/G42, не менять lock order локально.
3. Внешний operation record должен хранить procedure/handler version и safe payload reference, чтобы recovery после deploy не исполнял новую семантику старой операции.
4. Стабильный provider idempotency/correlation key и пределы гарантий для провайдера, который не поддерживает idempotency.
5. Как доказательство UNKNOWN проверяется до вызова reconcile_unknown; Protocol принимает evidence_ref_hash, но trust/verification policy находится выше.
6. Notification delivery needs its own lease/receipt/UNKNOWN state machine; текущий enqueue_notification — только durable intent.
7. Exact retry classification: только подтверждённое отсутствие side effect переводит UNKNOWN в RETRYABLE_FAILURE.
8. Recovery coordinator must not automatically execute PAYMENT or PRODUCT operations without domain-specific authorization.

## 8. Missing bounded-context contracts

### 8.1 PAY1 — PaymentRepository (новый)

Минимальные DTO/ports:
- PaymentOwnerKey(user_id), без generation_id;
- PaymentOperationEnvelope(operation_id, operation_type, exact charge/payment reference hash, payload fingerprint, procedure version);
- PaymentUnitOfWork:
  - lock_payment_scope(user_id);
  - get/insert/update exact payment intent;
  - get/insert exact Telegram payment inbox event;
  - activate exact payment + subscription projection + subscription chain atomically;
  - record/reconcile refund pending/refunded state;
  - mark cancellation intent/result and sync exact chain;
  - prepare/claim/finish/reconcile payment operation;
  - persist durable post-activation fulfillment job/receipt;
  - append payment audit evidence;
  - preserve confirmed payment history during account deletion.
- PaymentRepository:
  - unit_of_work(write=...);
  - schema_ready() read-only;
  - bounded pending/reconciliation scans.

Invariants:
- no generation_id by default;
- exact charge_id/user_id/payload/currency/amount validation;
- payment history not deleted by product close;
- external Telegram call outside UoW;
- unknown cancellation/refund is never blindly retried;
- activation + local entitlement/chain projection is one UoW;
- inbox processed marker may be a separate commit and must reconcile idempotently.

### 8.2 AIAccountingRepository (новый)

Минимальные DTO/ports:
- immutable provider pricing/model/route version;
- global budget bucket projection;
- append-only provider accounting events;
- stable operation_id, accounting_entry_id, provider_event_key;
- reservation/settlement/no-charge/unknown/adjustment/refund event methods;
- exact provider usage evidence and currency/FX evidence;
- bounded unknown reconciliation scans;
- read-only global budget status.

Invariants:
- global spend is not generation-scoped and survives user deletion;
- per-user quota is separate and generation-scoped;
- unknown exposure remains reserved until evidence;
- no prompt, answer, raw financial profile, token or secret in accounting/audit tables;
- lock order follows G41/G42;
- budget reserve and user quota reserve link by stable operation_id but remain separate accounting facts.

### 8.3 AIRequestCoordinator ports (G44)

Must combine, without merging ownership:
- lifecycle consent/generation fence;
- user quota repository;
- global AI accounting repository;
- external operation repository;
- AI provider gateway;
- delivery authorization/gateway;
- clock and stable ID factory.

Sequence:
capture context → reserve quota/budget → persist external intent → claim/start → provider call outside transaction → settle or UNKNOWN → final delivery fence → Telegram send → delivery reconciliation.

The G44 design is not yet a runtime module. It must not be implemented by adding more ad hoc functions to commercial_storage.py.

## 9. Cross-repository atomicity and shared-lock requirement

A critical design rule for adapters:

- Multiple repository interfaces may be separate at the Python API level but must share the same underlying transaction/connection and lifecycle lock when a use case requires atomicity.
- If AI reservation touches global budget + user quota + generation mutex + external intent, separate independent UoWs cannot safely be committed sequentially and called atomic.
- The application coordinator must acquire resources in the G41/G42 lock order and use a transaction boundary capable of atomically persisting the required local records.
- If an operation deliberately spans multiple commits, it must be represented as a Saga with durable steps, not disguised as a multi-repository UoW.
- Payment scope stays independent and does not acquire generation mutex unless a specifically approved cross-domain operation requires a carefully defined lock order.
- SQLite and PostgreSQL must provide equivalent observable behavior even if their physical lock primitives differ.

This is a blocking adapter design decision, not an implementation detail to guess during coding.

## 10. Fake and test coverage status

Source files present:
- `tests/test_generation_models.py`
- `tests/test_generation_repository.py`
- `tests/test_external_operation.py`
- `tests/test_external_operation_coordinator.py`
- `tests/test_external_operation_repository.py`
- `tests/test_external_operation_contract_harness.py`
- `tests/test_product_repository_contract.py`

Current source-level evidence:
- Product core fake implements core ProductUnitOfWork and has rollback/context/idempotency test functions.
- External operation fake implements in-memory operation UoW methods and rollback/audit/lease logic.
- These are in-memory synthetic contract sources, not database adapters and not concurrency proof.
- No concrete SQLite/PostgreSQL adapter contract tests exist for these new Protocols in the inspected tree.
- Separate ProductPlan/ExpenseBreakdown/ReminderSettings fakes are not established by the current core fake.
- Payment and AI accounting repository contract fakes are absent because their Protocols are absent.
- None of these tests were run in G89.

## 11. Prioritized contract gap register

| ID | Gap | Priority | Required artifact/decision |
|---|---|---|---|
| G89-01 | No shared lifecycle transaction/lock contract across Generation, Product, AI, ExternalOperation | BLOCKER | OPS1-F shared transaction/fence contract |
| G89-02 | GenerationRepository lacks consent evidence, close step journal, deletion ledger and replay ports | BLOCKER | C1/OPS1-C contract set; G34 owner approval |
| G89-03 | No PaymentRepository/Payment UoW/Saga contract | BLOCKER for safe payment adapter cutover | PAY1 contract + owner policy |
| G89-04 | No AIAccountingRepository/global spend ledger runtime contract | BLOCKER for AI production cutover | G42 physical contract + AI accounting Protocol |
| G89-05 | G44 AIRequestCoordinator is design-only | BLOCKER for AI production cutover | canonical coordinator/ports |
| G89-06 | ReminderQueue primitives lack complete materialization, entitlement and coordinator recovery contract | HIGH | P2 end-to-end contract |
| G89-07 | ProductPlan/Expense/ReminderSettings fakes and caller coverage incomplete | HIGH | per-Protocol fakes + G80 caller-to-method trace |
| G89-08 | Product operation receipts beyond diagnostic finalization unspecified | HIGH | stable command/receipt API for retryable plan/task jobs |
| G89-09 | External operation procedure version/handler binding and notification delivery lifecycle incomplete | HIGH | versioned registry + notification worker contract |
| G89-10 | No concrete SQLite/PostgreSQL adapters or parity tests | BLOCKER | adapter implementation after owner gates |
| G89-11 | No read-only startup readiness/migration runner implementation | BLOCKER | S0 contract and explicit migration runner |
| G89-12 | AI global budget + user quota + external intent atomicity/lock order not mapped to one adapter UoW | BLOCKER | shared connection/transaction composition contract |

## 12. Recommended implementation order after owner gates

1. **Owner decision freeze:** G34 + D-01–D-10; do not infer approvals.
2. **S0:** explicit schema version/readiness and migration runner contract.
3. **OPS1-F/C1:** shared per-user lifecycle mutex/transaction boundary, consent evidence and immutable context capture.
4. **PAY1 contract:** independent payment scope, exact payment UoW and Saga.
5. **P1/P2 contract completion:** operation receipts, task/reminder integration, occurrence materialization and delivery coordinator.
6. **AI1/G42/G44:** global accounting, atomic budget+quota+external-intent reservation and final delivery fence.
7. **OPS1-C:** close saga, deletion ledger, bounded cleanup and backup replay.
8. Only after contracts are frozen: SQLite adapter, PostgreSQL adapter, contract parity tests, fault/concurrency tests in an explicitly authorized isolated environment.

## 13. Owner permissions and execution gates

**На этом этапе дополнительное разрешение владельца не требуется:** G89 — статический аудит и документирование существующих контрактов.

Следующие действия потребуют отдельного решения/разрешения:
- approval G34 and D-01–D-10;
- choosing key custody, consent evidence, retention and deletion ledger semantics;
- approval of payment cancellation/refund and paid-access policies;
- approval of AI provider/global budget/pricing and unknown exposure policy;
- any code implementation that changes runtime behavior, database schema or migration path;
- any connection to test/production database, DDL/DML, Neon/Infrlo changes;
- tests/compilation/Actions where previously restricted;
- deployment, restart, merge or PR workflow changes.

Until these permissions are obtained, safe static work can continue without blocking on the owner.

## 14. Итог

G89 подтверждает, что repository contracts уже дают полезную основу для generation/product/reminder/external-operation domain, но пока не образуют complete production persistence architecture. Самые важные недостающие части — общий lifecycle transaction/fence, close-saga and deletion-ledger ports, отдельные PAY1 и AI accounting repositories, полная reminder coordinator contract, а также concrete SQLite/PostgreSQL adapters.

**Release status: NO-GO.** Ни один runtime, DB, test или production gate не был пройден в G89. Никакая функциональность не исключается; gap register уточняет обязательные части полной реализации.

**Изменение репозитория в G89:** только этот документ. Runtime-код и поведение продукта не менялись.
