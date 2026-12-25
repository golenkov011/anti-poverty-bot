# G91 — Shared transaction composition contract for OPS1-F, PAY1 and AI1

**Статус:** STATIC ARCHITECTURE CONTRACT / NOT IMPLEMENTED  
**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Основа:** G41, G42, G44, G79, G86, G87, G89, G90.  
**Ограничения:** только проектирование контракта. Runtime-код, схемы, БД, тесты, компиляция, Actions, Neon, Infrlo, Telegram, AI provider, production и PR workflow не запускались/не менялись.

## 1. Цель

G89/G90 показали, что отдельные Protocols недостаточны, если use case должен атомарно записать несколько bounded contexts или сериализоваться с отзывом согласия. G91 определяет общий механизм композиции локальных транзакций без объединения доменного владения.

Основной вопрос: как AI reservation может согласованно работать с global provider budget, user quota, generation lifecycle fence и external operation intent, не используя несколько независимых commits?

Ответ: application coordinator получает один transaction scope от composition-level transaction manager и передаёт один и тот же UoW/connection-backed context нескольким узким repository ports. Доменные репозитории сохраняют разные владельцы и API, но локальная атомарная запись происходит в одном DB transaction. Сетевой вызов выполняется только после commit и выхода из UoW.

## 2. Термины

- **Domain repository** — API конкретного bounded context (Generation, Consent, Product, Payment, AI Accounting, External Operation).
- **Transaction scope** — одна физическая транзакция БД и один набор lock/fencing ресурсов.
- **Composed UoW** — объект, предоставляющий несколько domain ports, привязанных к одной транзакции.
- **Coordinator** — application service, задающий порядок шагов и side effects.
- **Saga** — долговечная последовательность нескольких transaction scopes и внешних эффектов с журналом/reconciliation.
- **Lifecycle fence** — общий per-user generation mutex, сериализующий product writes, AI reservation/delivery authorization и revoke/delete.
- **Payment fence** — отдельный per-user payment lock, не равный generation fence.
- **Global budget fence** — lock бюджетного периода AI provider, независимый от user generation.

## 3. Базовые правила

1. Один локальный атомарный шаг — один transaction scope.
2. Если два domain ports должны commit-иться атомарно, они обязаны получить один transaction scope, а не создавать собственные соединения.
3. Репозитории не открывают nested UoW и не выполняют независимый commit.
4. Ни один UoW не удерживается во время Telegram/AI network call.
5. Application coordinator задаёт lock order и передаёт immutable context; repository adapter исполняет локальные SQL/CAS.
6. PRODUCT operations обязаны иметь UserDataContext; PAYMENT operations используют PaymentOwnerKey и exact charge/payment identity без generation_id по умолчанию.
7. Global AI budget accounting не принадлежит generation и переживает удаление пользовательских product data.
8. Неопределённый внешний результат — отдельная Saga state, а не rollback локального reservation как будто side effect точно не состоялся.
9. SQLite и PostgreSQL должны иметь одинаковые наблюдаемые гарантии; физические lock primitives могут отличаться.
10. Нельзя добавлять cross-context transaction semantics «по умолчанию» без явного use-case contract.

## 4. Composition API — предлагаемый контракт

Логический интерфейс, не готовый код:

```python
class TransactionManager(Protocol):
    def unit_of_work(
        self,
        *,
        write: bool,
        purpose: TransactionPurpose,
    ) -> AbstractContextManager[ComposedUnitOfWork]:
        ...

class ComposedUnitOfWork(Protocol):
    generation: GenerationUnitOfWork
    consent: ConsentUnitOfWork
    product: ProductUnitOfWork
    payment: PaymentUnitOfWork
    ai_accounting: AIAccountingUnitOfWork
    external_operations: ExternalOperationUnitOfWork

    def lock_global_ai_budget(self, period_key: str) -> None: ...
    def lock_lifecycle(self, user_id: int) -> None: ...
    def lock_payment(self, user_id: int) -> None: ...
```

Это capability view, а не требование всегда создавать все repositories или все locks. Реализация должна предоставлять только разрешённые ports для выбранного purpose; например PAYMENT use case не получает Product UoW, если ему не нужен продуктовый контекст.

### 4.1 Важное уточнение по композиции

Один Python объект ComposedUnitOfWork может экспонировать несколько Protocols, но:
- все write ports внутри одного атомарного шага должны использовать одну физическую connection/transaction;
- readonly ports могут быть привязаны к той же транзакции, если use case требует согласованного snapshot;
- порт, который не используется, не должен открывать таблицы или брать lock;
- отдельный coordinator не может вызвать `repository.unit_of_work()` внутри уже открытого ComposedUnitOfWork;
- transaction manager не принимает бизнес-решения и не содержит SQL-правил домена.

## 5. Lock order — обязательная согласованность с G41/G42

### 5.1 AI reservation/settlement

Для reservation, требующего global budget + user quota + generation/consent + external intent, сохранить G41/G42 порядок:

1. global AI budget period row;
2. shared generation lifecycle mutex for user;
3. exact generation row;
4. consent evidence/current consent projection;
5. user AI quota row;
6. AI request row;
7. external operation row;
8. global accounting event/entry rows.

Любое изменение этого порядка требует отдельного deadlock analysis и повторного согласования G41/G42.

### 5.2 Product write / privacy revoke

- lifecycle mutex → generation row → consent evidence → product rows → product operation receipt/journal rows.
- Product writers and privacy revoke/delete must acquire the same lifecycle mutex implementation.
- Product writer must reject CLOSING/CLOSED/REPLAY_REQUIRED states.
- Close saga may use allow_closing only for exact close operation steps and must not reopen product writes.

### 5.3 Payment

- payment mutex → exact payment intent/payment event/payment/chain/subscription projection rows.
- Payment UoW does not acquire generation mutex.
- If account deletion needs subscription cancellation, it is a Saga with separate payment transaction and lifecycle transaction; never hold both locks across Telegram API.
- If a single local step truly needs both scopes, it requires explicit cross-scope lock order and owner approval; current design does not assume this.

### 5.4 Reminder authorization

- lifecycle mutex → generation/consent/entitlement validation → exact occurrence/lease row.
- Authorization transaction commits before Telegram send.
- Send does not hold lifecycle mutex or DB transaction.
- Because consent may change after authorization, delivery authorization must be short-lived and the policy must define whether the final fence is an immediately preceding atomic claim or a delivery gateway check. A local check far before send is insufficient.
- If product revoke must prevent every post-revoke send, the close procedure must serialize against delivery authorization and define the boundary for already-authorized in-flight sends.

## 6. Atomic use-case matrix

| Use case | One transaction scope contains | Outside transaction | Recovery model |
|---|---|---|---|
| Capture generation context | lifecycle lock + generation + consent evidence read | none | fail closed on ambiguity |
| Product diagnostic finalization | lifecycle lock + generation validation + product writes + diagnostic receipt | Telegram response after final delivery fence | receipt/idempotent retry |
| Product task completion/reschedule | lifecycle lock + task + schedule/reminder rows | user notification | local UoW; notification separate |
| AI request reservation | global budget + lifecycle + consent + quota + AI request + external intent | provider call | external Saga |
| AI settlement | accounting event + budget projection + request state + quota settlement + external operation state | Telegram delivery | UNKNOWN reconciliation, final delivery fence |
| Payment activation | payment lock + payment event + intent + payment ledger + subscription + chain | inbox processed marker may be a subsequent idempotent step | durable inbox reconciliation |
| Payment refund finalization | payment lock + exact payment/refund/review/inbox/subscription/chain writes | Telegram refund request/history check | refund Saga |
| Reminder delivery authorization | lifecycle lock + generation/consent/entitlement + exact lease/occurrence | Telegram send | receipt/UNKNOWN |
| Account deletion | each local step in its own bounded transaction | Telegram cancellation / ledger service as applicable | lifecycle Saga and deletion replay |

## 7. AI request — canonical transaction phases

### T1: reserve (single transaction)

Required local records:
- exact active generation and current primary consent;
- current AI consent evidence;
- active subscription entitlement snapshot;
- user quota reservation;
- global provider budget reservation;
- AI request record;
- external operation intent;
- audit evidence linking stable operation_id.

All records commit atomically under the G41/G42 lock order. If any condition fails, none of the reservations/intents are committed.

### T2: provider execution (no DB transaction)

- claim external operation and persist RUNNING in a short transaction;
- close transaction;
- call provider with stable correlation/idempotency key if supported;
- timeout/ambiguous result becomes UNKNOWN;
- no automatic provider retry unless evidence proves no charge/no acceptance and provider semantics make retry safe.

### T3: settlement (single transaction)

- lock global budget and exact operation scope in canonical order;
- record actual provider usage/cost evidence or known no-charge;
- update global budget projection;
- settle/release/move user quota according to approved product policy;
- update AI request;
- transition external operation;
- append audit event.
- If transaction commit result is ambiguous, re-read exact operation/accounting entry IDs; never insert a new logical event.

### T4: delivery authorization (new short transaction)

- revalidate same generation ID/no, primary consent version/state, AI consent, entitlement and operation state;
- produce one short-lived delivery authorization bound to request/operation/fence;
- commit and release locks.

### T5: Telegram delivery (no DB transaction)

- send the response only if authorization remains valid by defined policy;
- record delivered/UNKNOWN separately;
- if generation/consent/entitlement check fails, mark DELIVERY_BLOCKED and do not send;
- provider cost remains settled even when delivery is blocked.

## 8. SQLite/PostgreSQL adapter obligations

### SQLite

- Use injected connection factory; never infer production path from environment inside repository.
- Write transaction must acquire SQLite write lock before reading lifecycle/budget state (BEGIN IMMEDIATE or proven equivalent).
- One composed UoW uses one connection and one transaction.
- No nested UoW or independent commits.
- Lock order represented by explicit repository calls and deterministic tests.
- Busy/locked errors mapped to typed retryable persistence errors; retry only before any external side effect.
- Readiness is read-only and cannot create schema.

### PostgreSQL

- Use injected connection factory; explicit isolation level.
- Use durable mutex rows for lifecycle/payment/global budget scopes.
- Lock rows in canonical order with SELECT ... FOR UPDATE or equivalent.
- Every state mutation uses exact CAS/rowcount and verifies expected version/status.
- Unique constraints enforce operation/event/receipt idempotency.
- One composed UoW uses one connection and one transaction.
- Deadlock/serialization errors are mapped and retried only when the transaction contained no external side effect.
- Readiness is read-only.

### Cross-backend parity

For every contract scenario assert:
- final persisted records are equivalent;
- rollback is all-or-nothing for local transaction;
- lock order is equivalent;
- exact CAS/rowcount conflicts are equivalent;
- idempotency receipts match;
- no network call occurs before durable intent commit;
- UNKNOWN never enters ordinary due scan;
- lifecycle close fences all product/AI writes;
- PAYMENT remains separate from generation.

## 9. Contract test matrix to add after authorization

1. AI T1: quota succeeds but global budget fails → no reservation committed.
2. AI T1: external intent insert fails → no quota/budget/request partial commit.
3. AI T1 concurrent same user requests → quota and lifecycle serialization.
4. AI T1 concurrent different users same global period → global budget ceiling respected.
5. AI T1 vs privacy revoke → exactly one wins under lifecycle fence; no stale request accepted.
6. AI T2 timeout → UNKNOWN; no due auto-retry.
7. AI T3 exact settlement retry → one accounting entry.
8. AI T3 stale fencing token → all writes rollback.
9. AI T4 after revoke → DELIVERY_BLOCKED.
10. AI T4 after subscription expiry → DELIVERY_BLOCKED.
11. Product finalization vs revoke → no late product write.
12. Reminder authorization vs close → serialized outcome.
13. Payment activation and inbox processed crash window → reconciliation idempotent.
14. Payment cancellation external success/local sync failure → local-only recovery, no repeated Telegram call.
15. SQLite/PG same scenarios produce same logical state.
16. Commit response lost → deterministic read-after-commit reconciliation by stable IDs.

These are proposed acceptance cases; none were executed in G91.

## 10. Decision points not to guess

The following still require explicit owner approval:
- G34 lifecycle states/procedure registry and close behavior;
- D-01–D-10 owner decision register;
- D-02 key custody/HMAC and global accounting evidence identity;
- D-03 consent-generation binding and policy;
- D-05 AI provider, pricing, unknown exposure and budget ceiling;
- D-06 reminder delivery semantics/duplicate trade-off;
- D-08 AI consent and accounting lifecycle details;
- D-09 provider retention/data handling;
- D-10 shared lock and lifecycle fencing acceptance;
- payment refund/cancellation and paid-access policy;
- deletion ledger operator/service, retention and restore semantics.

G91 documents technical dependencies but does not approve any of these.

## 11. Implementation readiness

| Area | G91 outcome |
|---|---|
| Transaction composition contract | PROPOSED, not implemented |
| Shared lifecycle mutex | MISSING in runtime |
| PaymentRepository | MISSING |
| AIAccountingRepository | MISSING |
| AIRequestCoordinator | G44 design only |
| Concrete SQLite/PG adapters | MISSING |
| Readiness/migration runner | MISSING |
| Contract/concurrency tests | Source plans only, not run |

## 12. Owner permissions and next step

G91 is static design; no additional owner permission was needed to write it.

The next safe task is G92: refine exact transaction-scope DTOs and shared connection/UoW ownership for SQLite/PostgreSQL, and produce adapter constructor/contract tables. It must not instantiate adapters or connect to a database.

When an action crosses an owner gate, pause before execution and request approval with the exact scope, target, impact, risk, and rollback plan.

## 13. Итог

G91 sets a single composition rule: independent domain repositories can remain independently owned while participating in one atomic local transaction through one composed UoW and one physical connection. Multi-commit/external workflows remain Saga. This is the missing bridge between G41/G42/G44 and the concrete adapters, and it prevents false atomicity from a sequence of separately committed repositories.

**Release remains NO-GO.** No runtime or database evidence was produced in G91.
