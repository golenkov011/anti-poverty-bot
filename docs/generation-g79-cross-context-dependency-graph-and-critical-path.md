# G79 — cross-context dependency graph и critical path

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический анализ зависимостей и уточнение очередности. Не разрешает реализацию, DDL/DML, миграцию или runtime-проверки.

## 1. Источники

- main.py — 64856fc238d3542f00304d78e63886ea6d90741c
- storage.py — c09a051b452123071991cea517d53b124185d91b
- commercial_storage.py — b0a823cebfc5ed294a3828258175a1f857768c2e
- generation_repository.py — 65d1228e717fc8f022f6c6a636aa6e601a45f9fc
- external_operation_repository.py — 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0
- product_repository.py — e920f15e05565db017fa421f4a31a6594662b4b2
- reminder_repository.py — f32e4bdf562262ff705390bd94c5e53ce21717ab
- G77 — blob 09bc434e86125d1e0772964176bce1fc664d5573
- G78 — blob 1862568cfe47ecc20fb6e4be99d3a8b57a6a6052
- G34 — docs/generation-g34-lifecycle-state-machine-and-procedure-registry.md, blob d8af1b83410b33d29e2229764b0b7201c9604cd6
- G44 — docs/generation-g44-ai-request-canonical-contract.md, blob ca1651c9375d9ab119e8383760933fb3b043abc2

## 2. Главный вывод: OPS1 нельзя оставлять последним

G77 показывал OPS1 последним этапом в упрощённой очередности, но статическая проверка протоколов выявляет архитектурную зависимость, требующую уточнения:

- ProductOwnerKey создаётся из UserDataContext; продуктовые записи не могут быть generation-scoped до появления действующего generation lifecycle и immutable context.
- GenerationRepository предоставляет lifecycle state/operation UoW и read-only schema_ready; ExternalOperationRepository отдельно требует product-context lock и payment-scope lock.
- AI request flow требует общий lifecycle fence до резерва квоты/расхода и повторную проверку до доставки.
- Reminder delivery требует immutable context, lease/fencing и финальную authorization.

Следовательно, OPS1 необходимо разделить на два пакета:

1. **OPS1-F (foundation):** минимальная generation/lifecycle инфраструктура, mutex/fence, operation journal, immutable context capture, consent-aware open/close state, deletion ledger/tombstone contract. Это prerequisite для cutover C1/P1/P2/AI1.
2. **OPS1-C (coordinator and close workflows):** полная saga orchestration, bounded cleanup, recovery/replay, operator review and final postconditions. Это собирает уже реализованные domain adapters и завершает revoke/delete lifecycle.

Без OPS1-F переход P1 к реальным generation-scoped записям создаёт риск записи в поколение, жизненный цикл которого не сериализован. OPS1-C, наоборот, нельзя завершить до появления конкретных C1/P1/P2/AI1/PAY1 adapters.

## 3. Исправленный dependency DAG

| Unit | Hard prerequisites | Can be developed in parallel with | Must not proceed to data cutover before |
|---|---|---|---|
| S0 | approved schema baseline and exact target identity | pure DTO/protocol review | readiness checker and registry acceptance |
| C1 | S0; D-02/D-03; G34 semantics | PAY1 evidence inventory; OPS1-F design | consent evidence/key policy approval and immutable evidence adapter |
| OPS1-F | S0; G34 approved; D-02; consent lifecycle contract | C1 adapter design; PAY1 design | durable mutex/journal/context capture and deletion ledger receipt proof |
| P1 | S0 + C1 + OPS1-F; D-07/D-08 | PAY1 isolated schema work | composite ownership constraints, generation-bound UoW and source disposition |
| PAY1 | S0; D-01/D-04/D-09/D-10 | C1/P1/OPS1-F implementation | exact charge/chain evidence and independent payment reconciliation |
| P2 | S0 + C1 + OPS1-F + P1; D-03/D-06/D-10 | PAY1 | generation-bound occurrence queue, lease/fence and no-blind-resend acceptance |
| AI1 | S0 + C1 + OPS1-F; G42/G44; D-02/D-05/D-08/D-09/D-10 | P1/PAY1 schema work | global accounting ledger, external operation adapter, provider correlation and final delivery fence |
| OPS1-C | OPS1-F + C1 + P1 + P2 + AI1 + PAY1 boundaries | independent cleanup procedure review | full recovery/replay and cross-context postconditions |

Logical dependencies are not an instruction to apply every DDL unit in this exact order. Physical migration order is finalized only after approved manifests and source data profile.

## 4. Data-flow dependency and fence matrix

| User journey / side effect | Required context | Required durable fence | External boundary | Final proof before success |
|---|---|---|---|---|
| diagnostic save/finalize | UserDataContext + generation | OPS1-F mutex + P1 UoW + operation receipt | none | exact receipt and snapshot/task consistency |
| plan/task read/write | UserDataContext | OPS1-F + P1 composite owner predicates | none | same user and generation on every row |
| expense breakdown | UserDataContext | OPS1-F + dedicated expense UoW | none | TTL/ownership and consent checks |
| reminder send | UserDataContext + occurrence | OPS1-F + P2 lease/fencing + delivery authorization | Telegram | confirmed receipt or DELIVERY_UNKNOWN; never blind retry |
| AI request | UserDataContext + privacy/AI consent + entitlement | OPS1-F + C1 + AI request ledger + global spend reservation | AI provider then Telegram | provider accounting settled/unknown and final context/consent fence before delivery |
| subscription purchase/refund/cancel | user_id + payment scope, no generation FK by default | PAY1 atomic payment/chain lock and operation journal | Telegram Stars API | exact charge/payload/chain evidence and entitlement projection reconciliation |
| privacy revoke | exact active generation + consent evidence | OPS1-F shared mutex + C1 revoke event + OPS1-C saga | possible pending AI/reminder side effects | no new product/AI/reminder work; unresolved external outcomes reviewed |
| account deletion | exact active generation + deletion request | OPS1-F mutex + durable deletion ledger/tombstone + OPS1-C saga | pending external operations | deletion postconditions, restore replay receipt, payment retention policy |

## 5. Existing protocol gaps that block adapters

### 5.1 GenerationRepository
- Current Protocol has generation UoW, lifecycle records, CAS and unresolved-operation scan.
- It does not itself provide the complete cross-domain coordinator contract for consent evidence, deletion ledger, product UoW and external side effects.
- schema_ready() is a protocol promise only; no concrete SQLite/PostgreSQL adapters are confirmed.

### 5.2 ExternalOperationRepository
- Protocol includes product-context locking and separate payment-scope locking, claim/lease/transition/UNKNOWN/reconcile/audit/notification operations.
- No concrete durable adapter is confirmed.
- Product context lock must use the same per-user lifecycle mutex domain as revoke/delete; two independent mutex tables would leave race windows.

### 5.3 ProductRepository
- Pure DTO/Protocol layer carries ProductOwnerKey derived from immutable UserDataContext.
- Core ProductUnitOfWork includes diagnostic finalization receipt behavior, tasks and schedule events.
- Separate plan, expense and reminder-settings repositories exist at protocol level; no concrete database adapter is confirmed.
- Existing production storage functions remain user_id-only; protocol creation does not prove caller migration.

### 5.4 ReminderRepository
- Immutable occurrence, lease, receipt and delivery authorization types exist.
- Queue/delivery Protocols are not implementations; no persistent queue/worker adapter is confirmed.
- Current reminder worker cannot be treated as generation-safe merely because the protocol exists.

### 5.5 AI request flow
- G44 contract defines coordinator ports and four transaction phases.
- Current commercial_storage.py still contains user_id-scoped AI consent/quota/request accounting APIs; provider correlation and final delivery fence remain unresolved in G45/G44 evidence.
- Global provider accounting must not be conflated with deletable per-generation quota.

## 6. Critical path to a verifiable release

1. Owner decisions: approve G34 and applicable D-01…D-10; freeze semantics, keys, retention, payment and AI provider boundaries.
2. S0: implement registry and read-only readiness; prove no side effects on import/startup.
3. C1 + OPS1-F: build immutable consent evidence and shared generation lifecycle fence/operation journal/deletion ledger foundation.
4. P1 + PAY1: build independent storage adapters; add schema parity and deterministic mapping/quarantine. Do not mix payment ownership into product generations.
5. P2 + AI1: implement external delivery and provider accounting flows on top of shared fence.
6. OPS1-C: connect revoke/delete/recovery sagas across all contexts, including restore tombstone replay.
7. Authorized isolated database contract tests: SQLite and PostgreSQL parity, concurrency, crash/restore, idempotency, exact row ownership and failure injection.
8. Full regression and acceptance evidence; payment/legal/security review; owner Go; only then separately authorized production release.

Parallel work is useful for source mapping, DTO review, isolated schema design and test catalogues. It does not remove semantic dependencies or authorize database changes.

## 7. Priority blockers and owner decision impact

| Blocker | Affected work | Why it blocks |
|---|---|---|
| G34 lifecycle/procedure registry not approved | OPS1-F, OPS1-C, P1, P2, AI1 | no agreed state transitions, operation semantics or deletion procedure |
| D-02 key custody | C1, P1 diagnostic receipts, OPS1 | no approved fingerprint/evidence key lifecycle |
| D-03 consent semantics | C1, P2, AI1, OPS1 | no immutable grant/revoke and current-consent rules |
| D-05 AI policy/provider | AI1 | provider route, correlation, budgets and disclosure unresolved |
| D-06 reminder unknown-send | P2 | no safe timeout/duplicate delivery semantics |
| D-07/D-08 ownership and key constraints | P1 | legacy row mapping and composite ownership constraints not approved |
| D-01/D-04/D-09/D-10 payment/legal/retention | PAY1 and OPS1-C | entitlement, refund, chain, access and retention rules unresolved |

No approval is inferred from continued work requests.

## 8. Updated status and safety boundary

- G77 and G78 documents remain valid; G79 refines OPS1 into OPS1-F and OPS1-C to remove an ordering ambiguity.
- G79 is a static architecture artifact only.
- No application code was changed.
- No DB connections, catalog/data reads, DDL/DML, migrations or source data profiling occurred.
- No tests, compile checks or GitHub Actions were run.
- No production, Neon, Infrlo, Telegram, payment provider, AI provider, deployment, secret or PR workflow was touched.
- Old Infrlo SQLite data remains out of migration scope.
- G34 and D-01–D-10 remain OPEN.
- Release remains NO-GO until approvals, concrete adapters, authorized isolated evidence, integration/regression tests, legal/payment/security gates and explicit owner Go are complete.

## 9. Next safe package

G80: produce a function-level caller migration matrix for the remaining high-risk user journeys (diagnostic finalization, privacy revoke/account deletion, reminders, AI request, subscription/payment events), explicitly assigning each existing function to its target repository/coordinator and identifying the exact point where context capture and final delivery fence must be inserted. Static review only until approvals and test permissions are granted.
