# G106 — Composed UoW API и спецификация владения capabilities

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC ARCHITECTURE SPECIFICATION / NOT IMPLEMENTED  
**Основа:** G91, G92, G102, G104, G105 и текущие Protocols на указанной ветке.

## 1. Назначение и ограничения

G105 подтвердил контрактный разрыв: Generation, Product и ExternalOperation объявляют отдельные UoW factories; coordinator открывает UoW собственного repository; публичного способа передать один transaction scope нескольким доменным ports в проверенных интерфейсах нет.

G106 выбирает рекомендуемую целевую форму API и определяет ownership, purpose/capability boundaries, dependency direction и адаптацию существующих Protocols.

Это проектный документ. Никакие Python-файлы, схемы, миграции, adapters, callers, tests или workflow не меняются. Тесты, compile, Actions, БД, Neon, Infrlo, Telegram, AI provider и production не запускаются.

## 2. Решение

**Рекомендуемый вариант: composition-level TransactionManager с purpose-bound ComposedUnitOfWork.**

Не рекомендуется:
- заставлять каждый domain repository принимать/создавать собственную connection для cross-domain use case;
- вкладывать один repository UoW в другой;
- передавать raw connection в handlers/coordinators;
- делать единый универсальный repository, который поглощает все доменные API;
- открывать все capabilities для каждого use case;
- внедрять скрытый ambient/global transaction context.

Причина выбора: connection/transaction ownership остаётся в infrastructure transaction manager; coordinator управляет use case; доменные repositories сохраняют свои узкие Protocols; purpose ограничивает доступные порты; один физический transaction scope гарантирует локальную атомарность.

## 3. Слои и dependency direction

Целевая зависимость:

1. **Domain contracts**: DTO, domain repository UoW Protocols, enum/identity contracts. Не знают о драйверах, connection factory, SQL или composition root.
2. **Application contracts**: TransactionPurpose, TransactionManager Protocol, purpose-specific Composed UoW Protocols и coordinators. Знают только о domain/application Protocols.
3. **Infrastructure**: SQLite/PostgreSQL transaction manager, connection factory, transaction-bound repository adapters. Реализует application/domain Protocols.
4. **Composition root**: выбирает backend и строит manager/adapters/coordinators с явной конфигурацией target. Не содержит бизнес-решений.
5. **Handlers/workers**: вызывают application coordinator и gateway; не открывают repositories напрямую для multi-table use cases.

Запрещённые зависимости:
- domain → application/infrastructure;
- domain repository adapter → handler/bot;
- coordinator → sqlite3/psycopg/raw SQL;
- handler → raw connection/transaction manager internals;
- repository adapter → Telegram/AI network client;
- migration runner → implicit startup DDL.

Для избежания циклических импортов общие DTO/identity остаются в нижнем слое; application contracts импортируют доменные Protocols; infrastructure импортирует application contracts для реализации. Domain modules не импортируют composed-UoW.

## 4. Логическая форма API

Ниже — псевдоконтракт для последующей реализации, не готовый исходный код и не разрешение на его создание.

    class TransactionPurpose(str, Enum):
        GENERATION_OPEN = "generation_open"
        PRODUCT_WRITE = "product_write"
        PRODUCT_FINALIZE_DIAGNOSTIC = "product_finalize_diagnostic"
        REMINDER_AUTHORIZE = "reminder_authorize"
        REMINDER_FINISH = "reminder_finish"
        PAYMENT_ACTIVATE = "payment_activate"
        PAYMENT_REFUND_FINALIZE = "payment_refund_finalize"
        AI_RESERVE = "ai_reserve"
        AI_SETTLE = "ai_settle"
        AI_DELIVERY_AUTHORIZE = "ai_delivery_authorize"
        LIFECYCLE_CLOSE_STEP = "lifecycle_close_step"
        OPERATION_RECOVERY_ITEM = "operation_recovery_item"

    class TransactionManager(Protocol):
        def unit_of_work(
            self,
            *,
            purpose: TransactionPurpose,
            write: bool,
            context: TransactionContext | None = None,
        ) -> AbstractContextManager[ComposedUnitOfWork]:
            ...

    class ComposedUnitOfWork(Protocol):
        @property
        def purpose(self) -> TransactionPurpose: ...

        def require_generation(self) -> GenerationUnitOfWork: ...
        def require_consent(self) -> ConsentEvidenceUnitOfWork: ...
        def require_product(self) -> ProductUnitOfWork: ...
        def require_reminders(self) -> ReminderQueueUnitOfWork: ...
        def require_payment(self) -> PaymentUnitOfWork: ...
        def require_ai_accounting(self) -> AIAccountingUnitOfWork: ...
        def require_external_operations(self) -> ExternalOperationUnitOfWork: ...

### 4.1 API constraints

- Реальный scope создаёт только TransactionManager.
- Один scope = одна физическая connection + одна DB transaction + один commit или rollback.
- require_*() возвращает transaction-bound view; не открывает соединение, не создаёт nested UoW и не выполняет commit.
- Неиспользуемые capabilities не создаются и не берут locks.
- Вызов capability, не разрешённой для purpose, завершается typed configuration/capability error до SQL.
- write=False запрещает любые mutating methods на всех предоставленных views.
- write=True не означает автоматическое предоставление write capability: список всё равно ограничен purpose.
- TransactionContext передаёт immutable identity/fingerprint и безопасный scope metadata, но не DSN, пароль или секрет.
- Владелец scope выполняет ровно один commit при нормальном выходе; exception/commit failure ведёт к rollback/typed unknown outcome согласно backend semantics.
- Nested scope в том же execution context запрещён; неявное joining запрещено. Если use case требует ещё одну transaction, это отдельный Saga step после выхода из текущей.
- Нельзя удерживать transaction scope во время network I/O, ожидания пользователя, длительной генерации AI или scheduler sleep.

## 5. Purpose-to-capability matrix

| Purpose | Разрешённые ports | Канонический lock order | Внешние действия |
|---|---|---|---|
| GENERATION_OPEN | Generation, Consent evidence | lifecycle → generation → consent | none |
| PRODUCT_WRITE | Generation, Consent, Product | lifecycle → generation → consent → product | none |
| PRODUCT_FINALIZE_DIAGNOSTIC | Generation, Consent, Product, diagnostic receipt/operation evidence | lifecycle → generation → consent → product → receipt | Telegram response only after commit/fence |
| REMINDER_AUTHORIZE | Generation, Consent, entitlement read, ReminderQueue | lifecycle → generation → consent/entitlement → occurrence/lease | send after commit |
| REMINDER_FINISH | ReminderQueue exact occurrence/lease | exact occurrence/lease fence only | none inside transaction |
| PAYMENT_ACTIVATE | Payment, payment operation journal | payment mutex → exact intent/event/payment/chain/subscription | provider evidence already obtained |
| PAYMENT_REFUND_FINALIZE | Payment, payment journal/review/inbox | payment mutex → exact refund/payment/chain rows | refund request/history outside scope |
| AI_RESERVE | Global AI accounting, Generation, Consent, entitlement, user quota/request, ExternalOperation | G41/G42 global budget → lifecycle → generation → consent → entitlement/quota → request → external operation → accounting evidence | provider call after commit |
| AI_SETTLE | Global AI accounting, AI request, ExternalOperation | G41/G42 canonical global budget → request/operation/accounting | no provider retry in transaction |
| AI_DELIVERY_AUTHORIZE | Generation, Consent, entitlement, AI request/operation read/update | lifecycle → generation → consent → entitlement → request/operation | Telegram send after commit |
| LIFECYCLE_CLOSE_STEP | Generation, Consent, lifecycle journal, deletion ledger checkpoint | lifecycle → generation → exact close operation/step | external deletion gateway outside transaction |
| OPERATION_RECOVERY_ITEM | only the narrow repository for selected operation domain | bounded exact item lock | gateway calls outside transaction |

Capability matrix is a technical candidate consistent with G91/G92/G102. It does not settle unresolved policy decisions or authorize implementation.

## 6. Lock ordering and cross-domain rules

### 6.1 Product and lifecycle

Product write, diagnostic finalization and close/revoke must use the same lifecycle mutex implementation. A product transaction must verify exact immutable UserDataContext and reject stale/closing/closed generation states. Consent evidence and product writes participate in the same local transaction where atomicity is required.

### 6.2 Payment isolation

Payment operations use PaymentOwnerKey/exact payment identities and a separate payment mutex. Payment does not receive generation/product capabilities by default. Account deletion that needs Telegram cancellation and local payment synchronization remains a Saga of separate bounded transactions. Never hold payment and lifecycle locks across network calls.

### 6.3 AI reservation

The G41/G42 lock order is preserved. No parallel alternate order is permitted. If a later use case requires a different order, it needs a separate deadlock proof and owner review before implementation.

Global provider spend is not part of deletable per-generation user quota. The UoW exposes separate capabilities/ledgers; it must not collapse them into one user-owned table.

### 6.4 Reminders

Authorization is short-lived and committed before Telegram send. The send gateway is not exposed by ComposedUnitOfWork. The close procedure must serialize against authorization and explicitly define in-flight delivery behavior. Finishing a delivery updates only exact occurrence/lease/fence; ambiguous send outcome remains UNKNOWN, never ordinary automatic resend.

## 7. Adapting current repositories without duplicate ownership

### 7.1 Existing Protocols retained as domain ports

Keep domain-level interfaces where possible:
- GenerationUnitOfWork / GenerationRepository;
- ProductUnitOfWork / ProductRepository;
- ProductPlanUnitOfWork / ProductPlanRepository;
- ExpenseBreakdownUnitOfWork / ExpenseBreakdownRepository;
- ReminderSettingsUnitOfWork / ReminderSettingsRepository;
- ExternalOperationUnitOfWork / ExternalOperationRepository;
- ReminderQueueRepository and its gateway.

Do not create a second set of semantically identical DTOs. Reuse UserDataContext, ProductOwnerKey, reminder DTOs, external-operation DTOs and established identity types.

### 7.2 Factory ownership changes

For a composed use case, transaction-bound adapters must be constructed from the already-open transaction scope. They must not call their existing public repository.unit_of_work() factory. That factory can remain temporarily for single-domain compatibility only if the implementation delegates to the same manager and cannot create an independent transaction while a composed scope is active.

The exact migration approach is:
1. Introduce transaction-bound adapter constructors internal to infrastructure.
2. Make TransactionManager construct the purpose-specific capability views.
3. Migrate one application use case to manager-owned scope.
4. Remove or deprecate the old standalone factory for that use case only after all callers have migrated and contract evidence passes.
5. Keep standalone single-domain read APIs only where no shared atomicity is required and their transaction ownership is explicit.

No adapter constructor signature is approved by this document.

### 7.3 Coordinator adaptation

Coordinators should depend on purpose-specific transaction manager/application UoW, not a domain repository factory that they open independently. A coordinator receives the transaction scope, obtains only needed ports, and owns use-case ordering. It must not pass raw connection downstream.

ExternalOperationCoordinator is a key migration candidate: it currently opens ExternalOperationRepository.unit_of_work() in its own methods. Future composition should allow a parent coordinator to supply the ExternalOperationUnitOfWork view from an already-open scope. The standalone external-operation use cases can continue using a dedicated manager purpose. Never nest its current factory under a composed transaction.

## 8. Readiness and migration separation

TransactionManager exposes read-only structured readiness through a separate readiness interface or composition-root health service. Readiness:
- identifies backend/environment with non-secret labels;
- checks schema versions, migration receipts, required objects and adapter capability versions;
- returns structured status and safe diagnostic codes;
- performs no DDL/DML/backfill and creates no database;
- does not open a write UoW.

Migration runner remains separate, requires explicit target fingerprint verification, migration plan and approval. Startup must fail closed if required schema is incompatible or migration/restore replay is pending.

Legacy schema_ready() -> bool methods remain compatibility shims until all callers are mapped; they must not be treated as equivalent to the aggregate G102 readiness report.

## 9. Error and recovery contract

| Condition | Required behavior |
|---|---|
| Unsupported purpose/capability | typed error before SQL |
| Stale UserDataContext or consent mismatch | rollback/fail closed |
| CAS/rowcount mismatch | rollback or exact conflict result; never overwrite blindly |
| SQLite busy / PostgreSQL deadlock or serialization | typed retryable local transaction error; retry only with stable operation ID and no external side effect |
| Connection failure before transaction | fail closed |
| Commit acknowledgement lost | reopen and reconcile stable operation/event/receipt IDs; do not generate new IDs blindly |
| External Telegram/provider timeout | durable UNKNOWN/reconciliation; not DB transaction retry |
| Schema not ready | stop affected operation/startup; no implicit migration |
| Unexpected nested UoW | reject, do not silently join or create second connection |

Transaction manager owns infrastructure error mapping, not domain policy. No raw DSN, connection string, credentials, token, prompt or financial payload may enter exception text/logs.

## 10. Required contract evidence before runtime adoption

For each backend (SQLite and PostgreSQL), future tests must prove:
1. exactly one physical connection per composed UoW;
2. all exposed repository views share identical connection/transaction identity;
3. one commit on clean exit, one rollback on exception;
4. commit/rollback failure closes connection and maps to safe typed error;
5. nested UoW is rejected;
6. unsupported capability and write-on-read-only are rejected before SQL;
7. lock calls occur in exact purpose order;
8. no repository method opens another connection or reads implicit production path/env;
9. no gateway/network call occurs while UoW is active;
10. exact CAS, rowcount, idempotency receipts and ambiguous-commit reconciliation behave consistently;
11. SQLite and PostgreSQL observable states match for the same contract scenarios;
12. schema readiness is read-only and migration execution is separate.

These tests are requirements only; none are run in G106.

## 11. Unresolved owner decisions and gates

G106 does not approve:
- G34 lifecycle state machine/procedure registry;
- D-01–D-10 policy/owner decision register;
- D-02 key custody/HMAC and accounting evidence identity;
- D-03 consent-generation binding and consent semantics;
- D-05 AI provider, pricing, unknown exposure and budget ceiling;
- D-06 reminder duplicate/in-flight delivery policy;
- D-08 AI consent/accounting lifecycle details;
- D-09 provider retention/data handling;
- D-10 shared lock/lifecycle fencing acceptance;
- payment pricing, refund, cancellation, renewal and entitlement policy;
- deletion ledger service/retention/restore semantics.

Technical interface composition cannot silently resolve these policy questions. Source implementation, database/schema changes, tests/compile/Actions, DB connection, production configuration, deployment and PR workflow remain behind existing permission gates.

## 12. Next stage

**G107 — Use-case migration order and adapter constructor delta (static):**
- select a first vertical slice with the smallest safe transaction participant set;
- enumerate every current caller and current repository factory use;
- specify exact constructor/factory transition without duplicate ownership;
- produce SQLite/PostgreSQL contract parity matrix and rollback sequence;
- preserve payment/lifecycle lock separation and all owner decision gates.

Only after G107 should a narrowly scoped source implementation proposal be presented for explicit approval.

## 13. Итог

G106 recommends one composition-level TransactionManager with purpose-bound ComposedUnitOfWork. Domain Protocols remain narrow; infrastructure owns one connection and one transaction; coordinators own use-case order; Saga steps remain separate; external gateways stay outside transactions. This closes the architectural API design gap, but does not implement or prove runtime composition.

**Static specification: COMPLETE.**  
**Source changes: NONE.**  
**Tests/compile/Actions: NOT RUN.**  
**Database/production: UNTOUCHED.**  
**Composed UoW implementation: NOT PROVEN.**  
**Release: NO-GO.**
