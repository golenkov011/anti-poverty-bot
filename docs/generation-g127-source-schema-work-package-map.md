# G127 — source/schema work-package map and critical implementation sequence

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC SOURCE-BASED PLAN / OWNER AND EXECUTION GATES OPEN / NO SOURCE CHANGES  
**Целевой срок:** 2027-01-02  
**Основание:** G119/G121/G122, G105–G107, G123/G124, G125/G126.

## 1. Purpose

G127 converts the architecture plan into an actionable source/schema work-package map: exact existing modules, candidate source changes, contracts to reuse, schema groups, migration order, vertical slices and acceptance evidence.

This document is based on the exact branch source snapshot fetched immediately before authoring. It is not a source patch, runtime verification, live schema inspection or implementation approval.

## 2. Source snapshot and evidence

| Existing file | Blob SHA | Observed responsibility |
|---|---|---|
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 | immutable UserDataContext, generation states, operation fingerprints |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc | GenerationRepository and GenerationUnitOfWork Protocols |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 | product DTOs, owner key, product UoW/repository Protocols |
| external_operation.py | 18ab2b92b7b81efc3832c8810d95fb812cead97a | external operation domain/status/envelope/state transitions |
| external_operation_repository.py | 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0 | external-operation UoW/repository Protocols |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 | coordinator orchestration over repository Protocol |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | reminder occurrence/lease/authorization/receipt Protocols |
| readiness_contracts.py | bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d | schema readiness DTOs and repository Protocol |
| application_ports.py | 71f7b9778026059951da403cd41958d29ade0150 | Clock and operational read-model Protocol |
| storage.py | c09a051b452123071991cea517d53b124185d91b | core SQLite/PostgreSQL connection, user profile and diagnostic progress SQL |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | commercial DDL and all current commercial SQL CRUD |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | dispatcher, MemoryStorage, worker startup |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | Telegram diagnosis, consent, revoke/delete and profile callers |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | payment, AI, paid wizards, reminders and product callers |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | AI provider configuration, request and answer call |

G119's static scan found direct SQL concentrated in storage.py and commercial_storage.py. The reviewed caller modules were not found to execute SQL directly. Re-fetch exact content and SHA before any future patch.

## 3. Existing contracts: reuse, do not fork

Existing target contracts:
- generation_models.py: immutable UserDataContext and generation operation identity.
- generation_repository.py: generation lifecycle persistence Protocol.
- product_repository.py: generation-owned ProductOwnerKey and ProductUnitOfWork/ProductRepository Protocols.
- external_operation.py: generic side-effect state machine and operation envelope.
- external_operation_repository.py: lease, audit, outbox and operation UoW Protocols.
- external_operation_coordinator.py: orchestration contract.
- reminder_repository.py: reminder occurrence, lease, delivery authorization and receipt Protocols.
- readiness_contracts.py: schema readiness contract.
- application_ports.py: clock and operational read-model ports.

Do not create a second UserDataContext, operation status enum, reminder lease model or competing lock-order implementation. If a Protocol is insufficient, document the minimal additive delta and obtain source approval before editing it.

**Critical limitation:** these are pure contracts/Protocols. The source inventory does not establish concrete SQLite/PostgreSQL adapters or runtime wiring.

## 4. Source work-package map

This is a proposed ownership map, not authorization to modify these files.

| WP | Existing source files to change after approval | Required behavior | Main acceptance evidence |
|---|---|---|---|
| WP-PAY — payment integrity/isolation | commercial_storage.py, commercial.py; new payment adapter only after approval | preserve exact charge/payload/chain matching; PaymentContext; payment mutex; external operation and UNKNOWN/reconciliation; no generation_id in payment domain | duplicate event, orphan invoice, chain isolation, delayed event, cancellation/refund UNKNOWN and exact reconciliation tests |
| WP-GEN — generation lifecycle | new generation adapter; storage.py only where core profile/progress must be bridged; bot.py | create/lock/close exact generation; immutable context; no user_id-only fallback | concurrent open/close, stale context, operation idempotency, exact owner mismatch |
| WP-PROD — product repository | new product adapter; commercial_storage.py; bot.py; commercial.py | generation-scoped snapshots, plans, tasks, schedules, reminders and expense reports; composed finalization | user+generation isolation, atomic finalization, history isolation, plan/task ownership |
| WP-CONSENT — consent evidence | new consent adapter; commercial_storage.py; bot.py; commercial.py | B3 append-only events, current projection, exact policy version, D-03 lifecycle authorization fence | accept/revoke order, stale policy, revoke-vs-read race, no authorization after revoke commit |
| WP-LIFE — close/delete saga | new lifecycle repository/coordinator; bot.py; commercial_storage.py; approved ledger gateway if needed | versioned close procedure, resumable checkpoints, A2 exclusion, separate deletion receipt, legal retention | crash/restart at each step, duplicate close, UNKNOWN reconciliation, A2 protected from generic delete |
| WP-AI — AI spend/request/delivery | commercial_storage.py; commercial.py; ai_assistant.py; new split accounting/request adapters | D-05 split, global spend vs user quota, exact AI consent, generation authorization, provider and answer delivery as separate operations | budget/quota races, provider timeout, settlement recovery, revoke before answer send |
| WP-REM — reminders | commercial_storage.py; commercial.py; main.py; new reminder queue adapter | durable occurrence/lease/fence, generation-bound payload, fresh authorization before send, exact delivery receipt | competing workers, expiry/revoke race, crash before/after send, UNKNOWN without duplicate |
| WP-FSM — Telegram state carriers | main.py; bot.py; commercial.py | stable operation ID and captured context across wizard steps; explicit draft restart policy; stale callback rejection | restart semantics, stale callback, generation switch mid-wizard, duplicate update |
| WP-READY — readiness/release | new readiness adapter; main.py only if startup gate wiring is approved | fail-closed startup/readiness against schema version and migration receipt | missing schema, partial migration, stale receipt, bounded read-only diagnostics |

### 4.1 Proposed new modules — not approved

Potential module names, subject to owner/source approval:
- generation_sqlite_repository.py / generation_postgres_repository.py
- product_sqlite_repository.py / product_postgres_repository.py
- consent_repository.py
- payment_repository.py
- ai_accounting_repository.py / ai_request_repository.py
- reminder_queue_repository.py
- lifecycle_repository.py / lifecycle_coordinator.py
- transaction_uow.py or an equivalent composed transaction factory.

No module above, other than the two previously approved pure files, is authorized for creation by this document.

## 5. Schema work-package map

Physical schema must be specified and approved before adapters are implemented.

| Package | Existing tables / logical scope | Required change | Blocking decision |
|---|---|---|---|
| S-PAY | 9 PAYMENT tables from G119 | keep payment-owned keys, exact charge/chain uniqueness, payment mutex and evidence relationships; no generation ownership | D-02 retention/reconciliation scope; tariff/legal payment decisions |
| S-GEN | generation and generation-operation journals | exact user/generation identity, state/version, operation fingerprint/idempotency | G34, D-01 |
| S-PROD | 8 PRODUCT tables from G119 plus core profile/progress | generation_id NOT NULL for new generation-owned rows; composite owner/FK keys; bounded indexes; transactional product writes | D-07/D-08 |
| S-A2 | legacy financial_snapshots rows lacking generation_id | isolate/archive; exclude from normal ProductRepository and generic revoke/delete loops; no heuristic reassignment | O-113 legal retention decisions |
| S-B3 | privacy_acceptances, ai_consents, terms_acceptances legacy projections | append-only minimal events; exact policy version; current projection; separate minimal deletion receipt | B3 approved in principle; O-113 retention/legal review |
| S-AI | ai_usage, ai_requests, ai_request_reconciliation_confirmations | split global provider spend, user quota, request lifecycle and operator evidence | D-05/D-02 |
| S-OPS | external operation journal, audit events, notification outbox | operation domain, stable ID, lease/fencing, status, evidence references, bounded payload | G34, D-02 |
| S-REM | reminder occurrence and delivery receipt | occurrence ID, user+generation owner, due time, lease/fence, authorization and delivery outcome | G34, D-07/D-08 |
| S-READY | schema version/migration receipt/readiness metadata | migration version, checksum, state and timestamp with read-only readiness | lifecycle/readiness decision |

G119 found no FK/REFERENCES declarations in the reviewed source DDL. This must be confirmed against approved target DDL; it is not evidence about the live database.

## 6. Required migration ordering

Each phase needs its own migration ID, preconditions, checksum, rollback/forward-recovery policy and evidence.

1. **M0 — decision freeze:** close G34 and required D decisions; complete legal retention decisions; approve provider/tariff choices where relevant.
2. **M1 — schema inventory freeze:** reconcile all 26 existing tables, dynamic deletion-loop table sets and all 140 G54 caller rows; freeze table ownership and FK/index design.
3. **M2 — additive foundation:** add generation/lifecycle/operation/consent/receipt structures and schema readiness metadata without switching existing production callers.
4. **M3 — safe data classification:** quarantine A2 legacy snapshots; classify legacy progress/profile and mixed AI rows only under approved D-08/D-05 mapping; never infer generation ownership from user_id/time.
5. **M4 — adapter parity:** implement SQLite/PostgreSQL adapters and composed UoW; contract tests against isolated test databases only after explicit test permission.
6. **M5 — payment vertical slice:** preserve existing payment integrity while moving payment operations behind PaymentContext and exact external-operation/reconciliation boundaries. No product generation key in payment tables.
7. **M6 — consent/lifecycle vertical slice:** B3 events/projection, D-03 fence, close/revoke saga and A2 deletion exclusions.
8. **M7 — product vertical slice:** diagnostic start/progress/finalize/history, then plans/tasks, paid reports and reminders; close each G54 PRODUCT caller row only with evidence.
9. **M8 — AI and reminder side effects:** global spend/request split, provider operation and separate answer delivery; durable reminder occurrence/lease/authorization/receipt.
10. **M9 — Telegram FSM/callback recovery:** carry context and operation identity through state; enforce approved draft restart policy; reject stale callbacks.
11. **M10 — full verification:** migration replay/rollback or forward recovery, concurrency, duplicate, privacy, payment, AI, reminder, security and SQLite/PostgreSQL parity acceptance.
12. **M11 — controlled release:** readiness proof, legal/payment/security sign-off, explicit deployment approval and post-deploy smoke evidence.

A migration is not complete merely because DDL ran. Record row counts, invariants, checksum and rollback/recovery evidence.

## 7. Recommended first product vertical slice

After owner and source/DDL approval, use a small vertical slice proving the core transaction model end to end:

**V1 — generation-bound diagnostic finalization and history**
1. resolve exact active generation at diagnostic start;
2. capture immutable UserDataContext once;
3. persist progress with exact generation and operation identity;
4. validate the same context at every answer and finalization;
5. in one composed UoW, save profile, close progress, insert generation-owned snapshot and replace plan/tasks;
6. authorize /last_result and /financial_history under the same lifecycle/consent fence;
7. isolate A2 legacy snapshots from new history;
8. prove SQLite/PostgreSQL parity and stale-generation/revoke race behavior.

Why first: this validates generation ownership, composed transactions, consent fencing and A2 history isolation in one user-visible flow. The payment integrity stream must proceed independently and must not wait for V1 once its own D-02/legal/source scope is approved.

This recommendation does not remove any agreed feature or imply payment work is complete.

## 8. Payment-first priority and parallel execution

The project’s stated near-term priority includes completing payment functionality before moving through the remaining product plan. Accordingly:
- payment integrity/isolation is the first independent execution stream once its approval gates are met;
- product generation V1 can be prepared in parallel, but must not be merged into PAYMENT context;
- payment success may trigger a separate, idempotent PRODUCT operation only after payment commit and fresh generation authorization;
- refund, cancellation, reconciliation and customer notification remain separate operation identities;
- no real Telegram cancellation/refund API call is part of this plan.

## 9. G54 caller closure criteria

The 140 rows / 156 direct calls in G54 remain NOT_CLOSED until each row records:
- exact source path and current blob SHA;
- caller and callee/API;
- exact repository/adapter method;
- context captured at scenario entry and proof it is propagated unchanged;
- transaction/UoW boundary;
- consent/entitlement authorization point;
- external side-effect boundary if applicable;
- test IDs and passing evidence;
- migration version and post-migration verification where applicable.

A caller cannot be marked closed because a Protocol exists or a similarly named adapter was created. Mixed rows remain quarantined until D-05/D-02 decisions close.

## 10. Critical acceptance gates

| Gate | Required proof |
|---|---|
| G127-01 | every proposed source module maps to one work package and one owner |
| G127-02 | no competing UserDataContext, PaymentContext, operation envelope or lock-order contract |
| G127-03 | all existing 26 tables and dynamic deletion loops have explicit ownership/disposition |
| G127-04 | A2 archive excluded from ordinary reads and generic revoke/delete |
| G127-05 | B3 event ordering and current projection are transactionally consistent |
| G127-06 | PRODUCT rows keyed by exact user+generation and fenced by D-03 |
| G127-07 | PAYMENT paths have exact charge/chain identity and no generation key |
| G127-08 | AI global spend, user quota, request lifecycle and operator evidence are separate |
| G127-09 | reminders and AI answer delivery require fresh authorization |
| G127-10 | UNKNOWN outcomes are not blindly retried and require exact reconciliation |
| G127-11 | every G54 caller row is closed only with implementation and passing evidence |
| G127-12 | SQLite/PostgreSQL parity, concurrency and migration recovery tests pass |
| G127-13 | legal/payment/security go/no-go and explicit production approval exist |

These are proposed gates. No tests were added or run.

## 11. Approval and execution boundaries

G127 does not authorize:
- creation or modification of any source module;
- DDL, schema, database inspection, migration or backfill;
- runtime tests/compile/Actions outside the existing explicit timing/permission gate;
- production/test DB writes or service configuration changes;
- Neon/Infrlo changes, restart or deployment;
- PR merge/retarget/close/draft-state changes;
- paid provider/billing/plan changes;
- real Telegram payment cancellation/refund calls.

The previous approval to create readiness_contracts.py and application_ports.py remains limited to those exact files. D-03, A2 and B3 remain approved only within their recorded architecture scope.

## 12. Schedule and risk

The target remains 2027-01-02. Open owner/legal decisions, no approved target schema, no concrete adapter implementation evidence, no runtime wiring proof and no full test evidence remain.

**Schedule risk: HIGH.** Payment and product workstreams can be parallelized only after their separate gates close. Do not reduce scope, mislabel static documentation as implementation, or accept real payments before legal/payment/runtime gates pass.

## 13. Next documentation-only step

Prepare G128: a data-migration safety and rollback/forward-recovery dossier for M2–M5, with exact preconditions, data classification rules, row-count/checksum evidence, failure points, backup assumptions, and proof that A2/B3 and payment records cannot be accidentally erased or assigned to the wrong generation. No live database inspection or migration is permitted.

## 14. Execution record

- Source files and symbols in §2 were fetched from the exact branch before authoring.
- Existing Protocols are mapped separately from missing concrete adapters/runtime wiring.
- Payment-first priority is preserved as an independent workstream; no payment operation was executed.
- No source code, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
