# G33 — cross-contract consistency audit for the two journals

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source/document audit; no adapter, executable DDL, database, runtime test or deployment change.

## 1. Scope

Compared current branch versions of:
- generation_models.py / generation_repository.py (G0/G1);
- external_operation.py / external_operation_repository.py / external_operation_coordinator.py (G15-G17);
- G5 lifecycle journal and recovery design;
- G2 SQLite and G3 PostgreSQL adapter designs;
- G29/G30 two-journal boundary and adapter acceptance;
- G31 lifecycle contract;
- G32 physical schema contract;
- G25 table ownership manifest.

Purpose: detect name drift, ownership leaks, missing constraints and gaps between typed Python contracts, repository protocols and proposed physical schema. This audit is static; source code is not yet a production implementation.

## 2. Findings resolved in this pass

### G33-R1 — stale lifecycle table name in PostgreSQL design

Finding: G3 still used generation_operation_intents in its lock order and draft schema after G29/G30 had selected generation_operations.

Resolution:
- replaced both stale references in docs/generation-postgres-adapter-design.md;
- marked its early minimal operation schema as historical G1 sketch superseded by G31/G32;
- verified zero remaining generation_operation_intents references in G3.

### G33-R2 — generation_no was not physically bound to the exact parent

Finding: G31/G32 said generation_no must match the parent generation, but the proposed FK covered only (user_id,generation_id). That allowed a mismatched generation_no value unless checked elsewhere.

Resolution:
- parent user_data_generations now requires UNIQUE(user_id,generation_id,generation_no);
- generation_operations now references that exact three-column key;
- both G31 and G32 updated.

### G33-R3 — lifecycle audit could point to a step from another operation

Finding: an FK on step_id alone would prove that the step exists, not that it belongs to the audit event's operation_id.

Resolution:
- generation_operation_steps requires UNIQUE(operation_id,step_id);
- generation_operation_audit uses optional composite FK (operation_id,step_id);
- G31 and G32 updated.

### G33-R4 — lifecycle notification worker crash window was underspecified

Finding: lifecycle outbox had a sending state and fencing token, but no complete lease expiry/recovery contract. A process could crash after Telegram accepted the message but before delivered_at was committed.

Resolution:
- lifecycle outbox now specifies lease_owner, lease_token, lease_until, fencing_version, row_version, attempt_count and last_attempt_at;
- delivery result requires exact notification_id + lease_token + fencing_version + expected row_version CAS;
- expired SENDING becomes DELIVERY_UNKNOWN, not PENDING;
- reconciliation is separate from lifecycle cleanup and deletion-ledger operations.

### G33-R5 — external audit domain could drift from its parent operation

Finding: external_operation_audit stores domain as well as operation_id, but the draft schema linked only by operation_id.

Resolution:
- external_operations now requires UNIQUE(operation_id,domain);
- external_operation_audit uses composite FK (operation_id,domain).

### G33-R6 — external notification table could be mistaken for a full delivery outbox

Finding: ExternalOperationNotification contains created_at/delivered_at/delivery_unknown; ExternalOperationUnitOfWork exposes enqueue_notification only. There is no claim/send/ack contract or delivery worker.

Resolution:
- G32 explicitly classifies external_operation_notifications as a durable notification-intent ledger only, not a complete delivery outbox;
- no delivery worker may be implemented against it until DTO, UoW, coordinator, state machine and schema are extended together.

## 3. Remaining source-to-schema blockers

| ID | Gap | Current evidence | Required before adapter |
|---|---|---|---|
| B1 | Lifecycle operation DTO remains G1-minimal | GenerationOperationRecord lacks generation_no, procedure_version, row_version, current_step, retry metadata, reviewed metadata | Introduce typed lifecycle operation/step/audit/outbox models and validators; preserve compatibility or version migration |
| B2 | Lifecycle repository lacks durable step/audit/outbox methods | GenerationUnitOfWork has only generation + minimal operation methods | Add typed UoW methods for exact step claims, fencing/CAS, append-only audit, notification lease/ack and bounded recovery |
| B3 | Aggregate lifecycle operation state machine unresolved | GenerationOperationStatus has PREPARED/CLOSING/LEDGER_PENDING/APPLIED/COMPLETED/NEEDS_REVIEW; G5 does not normatively map every procedure action to these states | Approve explicit transition matrix and operation/step relationship before CHECK/adapter |
| B4 | Lifecycle procedure compatibility unresolved | G5 requires versioned procedure graph; no executable allowlist/compatibility registry exists | Define immutable versioned procedure definitions, dependencies, skip reasons and recovery compatibility |
| B5 | External lease owner persistence not explicit | claim_operation accepts owner_id and returns ExternalOperationLease(owner_id,...); ExternalOperationRecord previously stored token/expiry but not owner_id | Resolved in G35: persist lease_owner (opaque worker reference, max 128 chars) in the active lease record and physical schema; clear it atomically when leaving CLAIMED/RUNNING. It is diagnostic/recovery metadata, not an authorization credential. |
| B6 | External lease expiry API is weaker than full fencing contract | Earlier expiry API lacked expected lease token/fencing version | Resolved in G35: expiry now carries expected status, lease token and fencing_version through pure model, coordinator and UoW; stale lease is rejected. Physical mutation must lock exact row or atomic-CAS all predicates with rowcount=1; audit shares transaction. |
| B7 | External unknown reconciliation CAS needs exact lease generation | Earlier reconciliation API accepted expected_status but no expected_fencing_version | Resolved in G35: reconciliation now requires expected_status and expected_fencing_version through pure model, coordinator and UoW; stale concurrent reconciliation is rejected and audit is atomic. |
| B8 | External operation row lock is implicit | Coordinator performs an initial read; repository must defend against a concurrent writer | Resolved at contract level in G35: every mutating UoW method must lock the exact operation row or execute one atomic exact-predicate UPDATE CAS and require rowcount=1. Any mismatch aborts the UoW, rolling back the audit append. Adapter implementation still must prove this behavior. |
| B9 | SQLite/PostgreSQL adapters do not exist | G2/G3 are designs only; no generation SQLite/Postgres adapter module | Implement only after lifecycle blockers B1-B4 and owner/legal decisions; adapters must implement exact status/token/fencing CAS for claims, transitions, expiry and reconciliation, with rowcount=1 and audit rollback; no implicit DDL |
| B10 | Audit and outbox retention/access are unresolved | G31/G32 specify append-only intent; G36 decomposes access, retention, key and backup questions into R-01..R-06/R-10 but deliberately does not choose TTLs or legal exceptions | Remains OPEN pending owner/legal approval of G36 matrix, D-02/D-03/D-09/D-10 and role/retention evidence before DDL |
| B11 | G25 remains provisional | G36 exact-branch readback confirms 37 rows: 20 confirmed proposal labels, 3 review, 3 blocked, 11 new; G36 assigns evidence/disposition requirements but is not approval | Remains OPEN pending owner-approved versioned manifest, dispositions for all review/blocked rows, D-01..D-10 as applicable and physical schema/callsite proof; no DDL/backfill from provisional classifications |
| B12 | AI accounting and deletion share user-owned aggregates | G37 static audit: global monthly spend ceiling sums `ai_usage.cost_kopecks`, while privacy revoke/account deletion delete the same user rows; per-request `ai_requests` and admin reconciliation identity are also deleted. Paid `/ask` reserves before provider call, leaves uncertain outcome pending, does not carry immutable generation context, and has no post-provider consent/generation delivery fence. | Remains OPEN: split global provider budget accounting from generation quota and per-request reconciliation; propagate immutable context through reservation/provider/settlement/delivery; fence/reconcile in-flight provider calls before deleting linkage; preserve minimal global accounting without indefinite user-level retention. D-02/D-03/D-05/D-09/D-10 and complete caller inventory required. No source fix until approved transaction/deletion design. |
| B13 | Two incompatible AI reservation API generations coexist | G38: live `commercial.py` imports request-ledger APIs (`begin_ai_request`, `settle_ai_request_by_id`, exact reconciliation); `commercial_storage.py` also retains aggregate-only `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota`, `record_ai_cost` and non-atomic `can_spend_ai_budget`. Legacy APIs have no request identity/terminal CAS and are still used by tests. | Remains OPEN pending full repository caller inventory, compatibility decision, migration of required tests and one canonical API contract. Do not mix APIs or remove legacy functions before proving all callers and compatibility. |
| B14 | AI consent revoke and in-flight request lifecycle are not serialized | G38: `/ai_revoke` deletes the AI-consent projection only; it does not fence an already-reserved/provider-in-flight request. `/ask` has no final same-generation/consent check before Telegram answer delivery; consent storage is a mutable user row, not append-only grant/revoke evidence. | Remains OPEN pending D-02/D-03/D-05/D-10 decisions, G34 lifecycle approval and tests for revoke/delete races, provider return, suppressed delivery, and evidence retention. Do not add a partial handler-only lock that is not shared with deletion, workers and storage writers. |
| B15 | AI reconciliation SQLite/PostgreSQL parity is not demonstrated | G38 source/test inventory: SQLite tests cover admin prepare/claim/reconcile; PostgreSQL integration tests cover ledger settle/fail but do not import/call the three reconciliation functions. PostgreSQL deletion tests currently assert reserved request/review rows are erased. | Remains OPEN until isolated PostgreSQL tests cover exact admin identity, expiry, claim/reconcile CAS, failed/success settlement, reserve mismatch rollback and revoke/delete race; revise deletion expectations only under approved policy. Do not claim parity from common SQL source alone. |
| B16 | AI schema drift and migration coverage are incomplete | G39: only `ai_usage.input_tokens/output_tokens/cost_kopecks` receive additive migrations. No repair/versioned migration for malformed `ai_requests`, reconciliation or consent tables; no comprehensive DB PK/FK/CHECK/status/amount constraints or physical parity assertions. | Remains OPEN pending versioned expand-only schema contract, supported legacy schema inventory, schema fingerprints, migration/recovery strategy and isolated SQLite/PostgreSQL constraint + repeated-init + interrupted-migration tests. No DDL or backfill while AI ownership remains MIXED_QUARANTINE. |
| B17 | PostgreSQL AI reservation is not serialized with consent revoke/account deletion | G40: `begin_ai_request` uses period advisory lock; revoke/delete use neither that lock nor a shared per-user AI lifecycle mutex. Consent check is outside reservation transaction. SQLite BEGIN IMMEDIATE serializes writers, but PostgreSQL can interleave these independent transactions. | Remains OPEN pending approved shared per-user lifecycle fence used by reservation, AI revoke, privacy revoke, deletion and generation close; bounded in-flight provider reconciliation; deterministic independent-connection PostgreSQL race tests and SQLite parity. No handler-only lock or isolated SQL patch. |

## 4. G41 AI request lifecycle protocol

G41 `docs/generation-g41-ai-request-lifecycle-protocol.md` consolidates the AI generation fence, consent scope, external provider operation, separate AI request/accounting ledger, global spend ledger, UNKNOWN/reconciliation handling and Telegram final delivery fence. It proposes one lock order and explicitly keeps provider/Telegram network calls outside DB transactions. G41 is a design contract only; G34 and D-01…D-10 owner/legal decisions remain prerequisites. No new blocker was added because G41 refines B12–B17 rather than claiming a separate source defect.

## 5. G40 AI transaction ordering and revoke/delete race refinement

G40 `docs/generation-g40-ai-transaction-and-revoke-race-audit.md` identifies that SQLite writer serialization masks a PostgreSQL lock-domain gap: AI reservation uses a period advisory lock while consent revoke/privacy revoke/account deletion use no shared per-user AI lifecycle fence. Consent is checked before, not atomically with, reservation. B17 remains open; no source changes or concurrency tests were made.

## 6. G39 AI schema/migration/parity refinement

G39 `docs/generation-g39-ai-schema-migration-parity-audit.md` records the four current AI tables, shared DDL, the limited additive `ai_usage` migration, missing repair/versioning/constraint coverage and PostgreSQL reconciliation-test gap. Existing tables with incompatible shapes are not repaired by `CREATE TABLE IF NOT EXISTS`. B16 remains open; no DDL or migration was run.

## 7. G38 AI call graph and legacy API refinement

G38 `docs/generation-g38-ai-callgraph-and-legacy-api-audit.md` records the current `/ask` and operator reconciliation call paths, provider adapter boundary, two incompatible storage API generations, consent commands, existing tests and untested lifecycle races. It confirms the current live handler imports the request-ledger API, while aggregate-only APIs remain in storage/tests. PostgreSQL tests still exercise both API generations, explicitly expect deletion of reserved request/review rows, and do not demonstrate manual reconciliation parity. B13-B15 remain open; no source behavior changed.

## 8. G36 retention/access and ownership refinement

G36 `docs/generation-g36-retention-access-and-ownership-decision-register.md` was added and read back. It records least-privilege role proposals, per-class retention decisions without invented TTLs, deletion/backup boundaries, and exact dispositions/evidence for G25 review/blocked/new rows. G25 counts were parsed from the branch: 37 total (20 confirmed labels, 3 review, 3 blocked, 11 new). B10 and B11 remain open because G36 is a proposal and G28 still marks D-01..D-10 open. No DDL or owner approval is inferred.

## 9. G35 source-contract resolution

The following source contracts were updated and read back on the integration branch:
- ExternalOperationRecord persists lease_owner while CLAIMED/RUNNING and clears it with token/expiry on terminal or uncertain transition.
- Pure lease expiry requires exact expected lease token and fencing_version.
- UNKNOWN/NEEDS_REVIEW reconciliation requires exact expected fencing_version.
- Coordinator passes expected status/token/fencing values to repository UoW methods.
- Repository contract requires exact row lock or atomic CAS with rowcount=1 for claims, transitions, expiry and reconciliation; audit append and operation mutation are one transaction.
- Synthetic regression cases were added for stale expiry, stale reconciliation, persisted lease-owner lifecycle and stale-CAS audit rollback; tests have not been executed.

These are source/protocol contracts only. SQLite/PostgreSQL adapters must implement and later prove the locking/CAS and rollback guarantees.

## 10. Important boundary confirmations

- generation_operations is the lifecycle operation journal. It always belongs to a generation and is not the payment source of truth.
- external_operations supports PRODUCT, PAYMENT and OPERATIONAL domains. PAYMENT has user_id but no generation_id and uses the independent payment mutex.
- payment tables, AI usage reservations, consent evidence and deletion ledger remain separate bounded contexts.
- generation_user_locks is a persistent PostgreSQL mutex. SQLite write UoW serializes through BEGIN IMMEDIATE; no separate SQLite mutex table is required.
- The generic external notification-intent table is not interchangeable with generation_notification_outbox.
- No journal may store raw prompts, financial answers, Telegram charge IDs, invoice payloads, access tokens, DSNs or connection strings.
- UNKNOWN/DELIVERY_UNKNOWN is never automatically treated as a confirmed failure.

## 7. Corrected document state

The following current branch files were updated and read back:
- docs/generation-postgres-adapter-design.md — stale table name removed; early schema marked historical.
- docs/generation-g31-lifecycle-journal-contract-alignment.md — composite parent/step ownership and lifecycle notification recovery constraints.
- docs/generation-g32-two-journal-physical-schema-contract.md — matching physical constraints and explicit external notification-intent boundary.

G25 was inspected as JSON: 37 logical table entries. Its table names already cover the lifecycle and external journal tables. G25 remains provisional; this audit does not approve it.

## 9. G35 implementation order

Do not start database adapters yet. External-operation source contracts B5-B8 have been strengthened, with synthetic coverage authored but not executed. Remaining lifecycle work is dependency-ordered:

1. Obtain owner review of G34 aggregate lifecycle states, transition rules, procedure graphs, skip rules and legacy APPLIED handling (B3/B4).
2. Add immutable typed lifecycle operation, step, audit and notification records, including validation and pure transition functions (B1).
3. Extend GenerationUnitOfWork with exact CAS, step claims/lease expiry, append-only audit, lifecycle outbox claim/ack and bounded scans (B2).
4. Add synthetic unit/contract tests for lifecycle contracts and adapter fakes. Do not execute tests until the existing permission/date gate is met.
5. Only after B1-B4 and owner/legal decisions, derive executable SQLite/PostgreSQL DDL and adapter parity suites.

## 10. Verification and safety

- Static GitHub read/write/readback only.
- No Python runtime tests or pytest executed.
- No GitHub Actions executed.
- No database connections, SQL DDL, migrations or live data reads.
- No Neon, Infrlo, production environment, secrets, bot polling or deployment touched.
- No PR merge, retarget, close or draft-status change.
- PR #8 workflow remains unchanged.

## 5. G42 global AI provider accounting ledger design

G42 `docs/generation-g42-ai-accounting-ledger-design.md` уточняет независимый global provider accounting ledger, предусмотренный G37/G41. Он разделяет generation-scoped user quota, global provider accounting, external side-effect journal и generation lifecycle journal; задаёт immutable accounting events, отдельную mutable bucket projection, provider usage idempotency, reservation/settlement/release/unknown equations, FX/pricing evidence, lock order, deletion minimization, reconciliation и SQLite/PostgreSQL acceptance criteria. Глобальные записи не содержат user_id/generation_id или prompt/answer; retention, opaque correlation, currency и legal basis оставлены owner/legal decisions. G42 — design-only; код/DDL/тесты/БД не менялись. Нового самостоятельного blocker не добавлено: G42 конкретизирует B12 и решения D-02/D-05/D-08/D-09/D-10, не создавая неподтверждённый новый дефект.

## 6. G43 AI storage API caller inventory

G43 `docs/generation-g43-ai-storage-caller-inventory.md` статически проверил полный Python tree ветки на commit `9812568976b42ffa5d7a44e809e5e6d48033cc30` (54 Python-файла). Production handlers в `commercial.py` используют modern request-ledger API: `begin_ai_request`, `settle_ai_request_by_id`, pending/admin reconciliation functions, а также mutable consent functions. Прямых production callsites legacy aggregate API (`can_spend_ai_budget`, `record_ai_cost`, `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota`) в проверенном Python tree не найдено; однако legacy API остаётся импортированным/используемым в SQLite tests и PostgreSQL concurrency test. Удалять его до миграции тестовых контрактов и решения по внешним consumers нельзя. PostgreSQL admin AI reconciliation parity в текущем test source не доказана. G43 уточняет B13/B14/B15; новый самостоятельный blocker не добавлен. Design/static only: code, tests, DB, Actions and production не менялись.

## 7. G44 AI request DTO and repository/UoW contract

G44 `docs/generation-g44-ai-request-dto-and-repository-contract.md` переводит G41/G42/G43 в проект интерфейсов: immutable authorization snapshot and consent evidence, stable operation/request/quota/accounting/delivery identities, AI request v2 states including UNKNOWN, repository ports for consent/request/quota/global accounting/delivery, UoW boundary, coordinator sequence, lock order, fail-closed errors and legacy migration acceptance. G44 remains design-only. It does not resolve or waive G34 owner review and D-02/D-03/D-05/D-08/D-09/D-10. No source/DDL/tests/adapters changed; no new blocker asserted beyond existing B12–B17 and owner decisions.
