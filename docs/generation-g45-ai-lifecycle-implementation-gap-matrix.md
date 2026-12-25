# G45 — implementation gap matrix for canonical AI lifecycle

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический source-to-contract mapping. Не разрешает runtime изменения, DDL, миграцию, тестовый запуск или production deployment.

## 1. Цель и evidence boundary

G45 переводит G44 в предметную карту текущей реализации: что уже существует, чего нет, какие транзакции и вызовы затрагиваются, и в какой последовательности безопасно внедрять недостающие элементы.

Проверенные файлы текущей ветки:
- `commercial_storage.py` — blob `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- `commercial.py` — blob `09f496b1bf98b6ab05451ef1773a2513f8d98253`;
- `bot.py` — blob `e1e035661546697cdfb589c70104fbf21d64ebe9`;
- `generation_models.py` — blob `d81ae490e2e7f8b9386bd45042cf7b33520f96e4`;
- `generation_repository.py` — blob `65d1228e717fc8f022f6c6a636aa6e601a45f9fc`;
- `external_operation.py` — blob `18ab2b92b7b81efc3832c8810d95fb812cead97a`;
- `external_operation_repository.py` — blob `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0`;
- `external_operation_coordinator.py` — blob `6cfc0eb0027c28ee43996a2698cce61a9c0679f0`;
- G41, G42, G43 and G44 design documents.

Это static code/document review. Runtime behavior, lock interleavings, actual DB schema parity and provider behavior are not established by this pass. Не утверждается, что просмотр доказывает отсутствие всех динамических путей.

## 2. Executive conclusion

Ветка содержит значимую часть доменной основы:
- pure generation domain models и backend-neutral repository Protocol;
- pure external-operation state machine, repository Protocol и coordinator;
- текущий AI request ledger в `commercial_storage.py`;
- handler flow `/ask` и admin reconciliation.

Но критическая интеграционная граница ещё отсутствует:
- нет concrete SQLite/PostgreSQL adapters для generation и external-operation repositories;
- нет concrete lifecycle coordinator и durable shared per-user generation mutex, используемого AI reservation и revoke/delete;
- текущий `begin_ai_request` не получает immutable generation context и не проверяет privacy/AI consent атомарно;
- provider adapter не получает operation/request correlation ID;
- после provider result нет final same-generation + consent fence перед Telegram delivery;
- global provider accounting ledger G42 пока только design;
- AI consent остаётся mutable projection `ai_consents(user_id, consented_at)`;
- privacy revoke/delete удаляют AI usage/request/reconciliation rows, не согласуя их с возможным внешним provider operation;
- comprehensive AI schema repair/versioning and SQLite/PostgreSQL parity are not demonstrated.

Поэтому текущий код не соответствует G44 end-to-end. Нельзя считать AI lifecycle или generation deletion безопасно завершёнными только на основании существующих pure models/protocols.

## 3. Mapping: AI request lifecycle

| Contract capability | Current implementation | Gap | Risk / required evidence |
|---|---|---|---|
| Request identity | `begin_ai_request` генерирует request_id | Нет единого operation_id, связывающего AI request, external operation и global accounting | Повтор/сверка не имеют общего стабильного ключа |
| User quota reservation | `ai_usage` + `ai_requests`, транзакция в storage | Квота user_id/period, не generation-scoped | Нужен generation_id и immutable context |
| Global ceiling | В `begin_ai_request` суммируются user usage rows; env limits | Глобальный расход производен от удаляемых user rows; нет независимого append-only ledger | G42 accounting events + rebuildable bucket |
| Consent at prepare | Handler отдельно проверяет privacy/AI consent | Check вне reservation transaction; begin не принимает consent evidence | PostgreSQL reserve/revoke race |
| Generation fence | Pure models/protocol exist | Нет adapter/coordinator; AI path не передаёт UserDataContext | Старый/закрытый профиль может пройти в запрос |
| Provider lease | External operation pure state/coordinator | Не интегрирован с AI request handler/storage | Нет durable claim/start evidence в AI path |
| Provider correlation | `answer_financial_question(question, summary)` | Provider adapter не принимает request/operation ID | Нельзя надёжно сопоставить внешний usage с внутренней попыткой |
| Provider UNKNOWN | Handler оставляет reservation при exception | Неизвестный исход не связан с durable external operation; нет полноценного global unknown exposure ledger | Нужны UNKNOWN + lease + evidence/reconciliation |
| Settlement | `settle_ai_request_by_id` exact request ID | Не объединён с global accounting event/operation; no demonstrated cross-context recovery | Нужны exact CAS and recovery tests |
| AI-only revoke | `revoke_ai_consent(user_id)` удаляет mutable row | Не использует общий lifecycle mutex; нет consent event/evidence version | Гонка с reserve/provider/delivery |
| Privacy revoke/delete | Удаляют ai_consents, ai_usage, ai_requests и reconciliation confirmations в транзакции | Не сериализованы с AI request/provider operation; удаляется локальный reconciliation identity | Нужны deletion ledger + external reconciliation retention policy |
| Final delivery fence | После settlement выполняется `message.answer(answer)` | Нет повторной проверки consent/generation/entitlement прямо перед send | Ответ может уйти после revoke/delete |
| Delivery UNKNOWN | Прямой Telegram send | Нет отдельного durable delivery operation/reconciliation | Timeout/retry может создать неопределённую доставку |

## 4. Physical data model mapping

### Existing AI tables (as currently declared in `init_commercial_db`)

| Table | Current role | G44 target treatment |
|---|---|---|
| `ai_usage` | user_id + period aggregate, count/tokens/cost | Split user quota projection from global accounting; current table is MIXED_QUARANTINE pending approved migration |
| `ai_requests` | request_id, user_id, period, reserve, status, usage and cost | Expand/replace through versioned request ledger with operation_id, generation/policy refs, exact state and recovery metadata |
| `ai_request_reconciliation_confirmations` | admin confirmation keyed by request_id | Preserve verified review trail under retention policy; do not erase unresolved provider identity on product deletion |
| `ai_consents` | one mutable row per user_id | Replace projection source with append-only consent evidence plus current projection, scope/version/generation |

### Missing physical structures (design only)

- `user_data_generations` and durable per-user lifecycle mutex.
- lifecycle journal: `generation_operations`, steps, audit and lifecycle notification outbox.
- external side-effect journal: `external_operations`, audit and notification intent.
- global provider accounting events and budget bucket projection.
- generation-scoped AI quota/reservation linkage.
- consent evidence and deletion/tombstone ledger.
- durable AI delivery intent/reconciliation evidence.

Ни одна из этих структур не должна добавляться автоматически в рамках G45. DDL, table ownership, retention and backfill require owner/legal approval and a versioned migration plan.

## 5. Existing pure foundation vs concrete integration

| Module | What exists | What is missing |
|---|---|---|
| `generation_models.py` | Typed generation states, immutable context, errors/fingerprints | No persistence or orchestration |
| `generation_repository.py` | GenerationRecord, OperationRecord, UoW/repository Protocol | No SQLite/PostgreSQL implementation |
| `external_operation.py` | Domain states, transition rules, leases/fencing and UNKNOWN | No durable persistence |
| `external_operation_repository.py` | UoW/repository Protocol, lease/audit/outbox DTOs | No DB adapter/schema |
| `external_operation_coordinator.py` | Coordinator over injected repository | No production wiring and no AI handler integration |
| `commercial_storage.py` | Existing request ledger, consent CRUD, manual reconciliation | No generation-aware coordinator, independent accounting ledger or shared revoke lock |
| `commercial.py` | /ask, AI consent/revoke and admin reconciliation handlers | Handler currently orchestrates direct storage/provider calls |

Pure domain and Protocol files are useful foundations, not proof of working database lifecycle.

## 6. Required migration sequence (dependency ordered)

### Track A — decisions and immutable semantics
1. Owner approves G34 lifecycle state machine/procedure registry.
2. Owner resolves D-02, D-03, D-05, D-08, D-09, D-10; legal review covers retention, evidence and deletion.
3. Confirm canonical operation identity, in-flight revoke behavior, provider UNKNOWN policy, Telegram delivery retry semantics and global budget limits.
4. Freeze a versioned interface contract and schema manifest.

Gate: no concrete lifecycle adapter/DDL until this is satisfied.

### Track B — schema and adapters
1. Implement versioned additive schema migrations with explicit version table and read-only schema readiness.
2. Implement SQLite generation adapter and contract tests.
3. Implement PostgreSQL generation adapter and identical contract tests.
4. Implement SQLite external-operation adapter.
5. Implement PostgreSQL external-operation adapter.
6. Demonstrate row locks, exact CAS/rowcounts, uniqueness/FKs, rollback and crash recovery.
7. Implement consent evidence and deletion ledger with restore replay before workers.

Gate: adapters pass isolated DB contract/fault tests before application wiring.

### Track C — AI bounded contexts
1. Implement AI request repository with stable operation_id and generation-scoped quota.
2. Implement global provider accounting event ledger and rebuildable budget projection.
3. Implement provider correlation/evidence contract without storing prompts/answers in journals.
4. Implement request/external-operation/accounting recovery coordinator.
5. Keep unresolved/UNKNOWN reservations until verified evidence; no blind retries.
6. Add migration/read compatibility for current `ai_usage`, `ai_requests`, confirmations and consent data only after explicit mapping/quarantine decisions.

Gate: no old API removal until caller and external consumer review plus parity tests.

### Track D — application integration
1. Replace direct `begin_ai_request` in `commercial.py` with coordinator call.
2. Pass immutable context and consent evidence from start through provider completion.
3. Pass stable operation ID to provider adapter where supported; otherwise document provider-side limits.
4. Add AI-only revoke and privacy revoke/delete to shared lifecycle mutex.
5. Add final delivery fence before Telegram send.
6. Add durable delivery intent/UNKNOWN reconciliation.
7. Preserve current UX/tariff limits unless separately approved.

Gate: end-to-end contract tests across both backends and fault-injection scenarios.

### Track E — migration, operations and release
1. Read-only data profile; no destructive migration.
2. Expand-only schema and deterministic backfill/quarantine.
3. Shadow validation and parity reports.
4. Deletion tombstone replay and backup/restore rehearsal.
5. Operator runbook, safe metrics, alerting and recovery queue.
6. Full pytest, backend integration, Telegram test flow and regression after explicit test permission.
7. Release candidate, legal/payment gate and Go/No-Go.

## 7. Parallelizable work without breaking dependencies

Can be prepared in parallel after owner decisions:
- schema migration specification and validators;
- SQLite adapter contract harness;
- PostgreSQL adapter contract harness;
- global accounting pure models and accounting event invariants;
- provider correlation adapter interface;
- delivery state machine and Telegram failure semantics;
- consent/deletion retention and operator access matrix.

Must remain sequential:
- schema ownership/DDL before owner decisions;
- DB adapters before DB integration tests;
- immutable context and repositories before handler integration;
- provider external operation before UNKNOWN recovery;
- final delivery fence before declaring AI flow safe;
- migration before production activation.

Parallelism must not mean implementing competing schema variants or changing the same storage module concurrently.

## 8. Release critical path and time estimate

As of 23 Dec 2026, 10 calendar days remain until 2 Jan 2027. The following is an accelerated engineering estimate, not a promise:
- Owner decisions + contract/schema freeze: 0.5–1.5 days (depends on owner/legal response).
- Core adapters + migration/readiness: 2–4 days.
- AI accounting/coordinator/provider/delivery integration: 2–3 days.
- Isolated DB contract + concurrency/fault tests: 1–2 days.
- Full regression, payment and release hardening: 1–2 days.

Some tracks can overlap, but total critical path is still tight. The 2 Jan target remains the goal; no agreed functionality is removed or deferred. If owner/legal decisions or mandatory test evidence cannot be completed, real payments/commercial launch must be NO-GO rather than claiming readiness.

## 9. Current release blockers and evidence status

| Gate | Current evidence | Status |
|---|---|---|
| G34 owner approval | Proposal exists; approval not recorded in reviewed project context | BLOCKED |
| D-02/D-03/D-05/D-08/D-09/D-10 | Decisions remain open | BLOCKED |
| Generation SQLite/PG adapters | Protocol/design only | NOT IMPLEMENTED |
| External operation SQLite/PG adapters | Protocol/design only | NOT IMPLEMENTED |
| Global AI accounting ledger | G42 design only | NOT IMPLEMENTED |
| AI generation/consent fence | G41/G44 design only; current handler not integrated | NOT IMPLEMENTED |
| Provider correlation | No request ID passed to provider adapter | NOT IMPLEMENTED |
| Final delivery fence | Current direct Telegram send after settlement | NOT IMPLEMENTED |
| Full runtime tests | Not run under current permission gate | NOT RUN |
| Production activation | Prohibited absent separate approval | NOT AUTHORIZED |

## 10. Constraints retained

- No changes to production, main branch, Infrlo production, Neon production branch, services or deployments.
- No GitHub Actions/runtime tests before 1 Jan without separate explicit approval.
- No merge, PR retargeting/closing or Draft status changes.
- No paid services, billing changes or secrets access.
- No migration of old Infrlo SQLite data.
- No deletion/removal/freeze/deferral of agreed product functionality.
- No real payments or commercial readiness claim before all mandatory gates pass.

## 11. Next implementation preparation — G46

G46 should prepare a migration-safe schema versioning and readiness contract, including:
- explicit schema version registry;
- per-backend expected table/column/index/constraint manifests;
- read-only readiness checker (no CREATE/ALTER);
- additive migration ordering and rollback/forward-recovery rules;
- exact handling of malformed/partial legacy AI tables;
- quarantine policy for mixed ownership data;
- tests that can run in isolated DBs after the authorized window.

G46 remains design/static tooling only until G34 and owner decisions are approved. Do not execute migration or tests as part of this step.
