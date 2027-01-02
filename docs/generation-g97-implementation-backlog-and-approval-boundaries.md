# G97 — implementation backlog and approval boundaries

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC BACKLOG / NO IMPLEMENTATION AUTHORITY  
**Основа:** G79 critical path; G89 contract gaps; G92 UoW ownership; G93 migration contracts; G94 acceptance matrix; G95 dependency validation; G96 140-row caller traceability.

## 1. Назначение

G97 переводит доказанные архитектурные пробелы в последовательный backlog. Он разделяет:

- работу, которую можно подготовить как чистые интерфейсы/DTO/документацию без выбора бизнес-политики;
- работу, которая зависит от G34 и D-01–D-10;
- работу, которая требует DB/schema/runtime/test/production разрешения.

G97 не означает, что владелец одобрил ни одну из политик или разрешил выполнение ограниченных действий.

## 2. Состояние исходной базы

- G54 caller manifest: 140 rows / 156 direct calls.
- G96 traceability: 140 unique rows mapped to G94 acceptance gates.
- Proven CLOSED caller rows in G96: 0.
- G94 registry: 8 migration drafts, all execution_authorized=false.
- G95 graph: no missing dependencies and no cycles.
- Concrete SQLite/PostgreSQL adapters: not confirmed.
- Read-only readiness implementation/runtime token: not confirmed.
- G34 and D-01–D-10: OPEN.
- Release: NO-GO.

## 3. Workstream A — source inventory and contract-only preparation

| ID | Task | Output | Gate | Permission boundary |
|---|---|---|---|---|
| A-01 | Freeze source revision and all G54 input hashes | immutable inventory snapshot | G96 freshness | read-only; safe |
| A-02 | Define ConsentEvidenceRepository Protocol without assuming D-03 generation binding | pure interface draft | C1-01…C1-05 | policy-neutral draft only; no migration |
| A-03 | Define PaymentRepository/PaymentUnitOfWork capability contract | pure interface draft | PAY-01…PAY-05 | no generation FK default; exact policy details remain open |
| A-04 | Define AIAccountingRepository ports aligned with G42/G44 | pure interface draft | AI-01…AI-06 | no provider/DB integration; owner policy still required |
| A-05 | Define Clock and OperationalReadModel ports | pure interface draft | operational caller closure | no runtime behavior change |
| A-06 | Reconcile every API method with caller rows and exact row IDs | API-to-caller crosswalk | all 140 rows | read-only; safe |

**Exit criteria:** pure contract signatures and DTO semantics are internally consistent; no owner decision is silently encoded; no runtime adapter or source caller is changed.

## 4. Workstream B — owner decisions (hard gate)

| ID | Decision | Blocks | Required owner action |
|---|---|---|---|
| B-01 | G34 lifecycle states, transitions and versioned procedure registry | OPS1-F, OPS1-C, P1/P2/AI1 cutover | explicit approval of exact G34 version |
| B-02 | D-01 payment lifecycle/retention boundary | PAY1, OPS1-C | choose and approve payment disposition policy |
| B-03 | D-02 key custody and fingerprint key version | C1, P1 receipts, OPS1 | approve key generation/storage/rotation/recovery |
| B-04 | D-03 consent evidence, generation binding and re-consent | C1, OPS1-F, P2, AI1 | approve primary/terms/AI consent semantics |
| B-05 | D-04 payment entitlement and cancellation semantics | PAY1 | approve exact evidence and entitlement policy |
| B-06 | D-05 AI provider, data handling, budget and correlation | AI1 | approve provider/data/budget policy |
| B-07 | D-06 reminder unknown-send and retry semantics | P2 | approve timeout/duplicate-delivery policy |
| B-08 | D-07/D-08 product ownership and key constraints | P1 | approve legacy mapping/quarantine and composite key rules |
| B-09 | D-09 payment reconciliation/refund evidence | PAY1, OPS1-C | approve reconciliation and refund policy |
| B-10 | D-10 retention/access/audit | PAY1, AI1, OPS1-C | approve retention and access matrix |

No task in Workstream B is considered complete based on a general request to continue documentation.

## 5. Workstream C — schema and infrastructure implementation

| ID | Task | Prerequisites | Required evidence | Permission |
|---|---|---|---|---|
| C-01 | S0 migration registry and read-only readiness checker | A-01, approved S0 policy | no-write readiness tests, exact target identity | explicit implementation/test permission |
| C-02 | Split init_db/init_commercial_db into migration artifacts | S0 + approved ownership manifest | no DDL at startup, receipt and rollback proof | explicit code/schema permission |
| C-03 | Shared transaction manager and composed UoW | G92 + approved G34/lock order | one connection/UoW, CAS, rollback, lock tests | explicit implementation/test permission |
| C-04 | SQLite adapter foundation | C-01…C-03 and context approvals | isolated SQLite contract suite | explicit test permission |
| C-05 | PostgreSQL adapter foundation | C-01…C-03 and target approval | isolated Neon test-branch evidence | explicit DB/test permission |
| C-06 | Migration receipt and recovery runner | G93 registry and owner policy | crash/commit ambiguity tests | explicit implementation/DB permission |
| C-07 | Runtime startup token and worker gate | S0 readiness + restore replay | import/startup side-effect tests | explicit runtime/test permission |

## 6. Workstream D — domain repositories and caller migration

### D1 — C1 + OPS1-F

- Implement immutable consent evidence adapter and projection rules.
- Implement shared lifecycle mutex, generation state and operation journal.
- Implement immutable UserDataContext capture and exact context fence.
- Do not enable P1/P2/AI1 callers before common lock and consent semantics are proven.

### D2 — PAY1

- Implement PaymentRepository and PaymentOperationCoordinator on a separate payment lock.
- Preserve exact charge/payload/currency/amount/chain validation and durable inbox.
- Keep Telegram API outside DB transactions.
- Close payment caller rows only with payment-specific evidence; do not attach product generation_id by default.

### D3 — P1

- Implement ProductRepository, plan and expense adapters.
- Migrate diagnostic/profile/snapshot/plan/task/history callers to immutable UserDataContext.
- Add composite owner constraints and exact diagnostic receipts.
- Quarantine ambiguous legacy rows; never infer from timestamps alone.

### D4 — P2

- Implement durable reminder occurrence queue, lease/fencing, delivery authorization and receipt.
- Migrate reminder settings and worker callers.
- Require D-06 before any resend policy is encoded.

### D5 — AI1

- Implement global provider accounting separate from per-generation quota.
- Integrate AIRequestCoordinator with consent/generation/entitlement fences.
- Add provider correlation and final Telegram delivery fence.
- Retain legacy APIs until zero direct callers and owner-approved retirement.

### D6 — OPS1-C

- Implement versioned revoke/delete close saga after C1/P1/P2/PAY1/AI1 adapters.
- Enforce deletion ledger/tombstone replay before workers after restore.
- Keep unresolved external outcomes in NEEDS_REVIEW.
- Do not report completion based solely on SQL delete success.

All D workstreams require the applicable B owner decisions, implementation authorization, isolated DB authorization and tests. No caller row closes merely because a repository class exists.

## 7. Critical path and parallelization

**Sequential hard dependencies**

1. Source inventory freeze and S0 baseline.
2. Owner policy decisions that affect data ownership, consent, keys and lifecycle.
3. Shared OPS1-F lifecycle fence + C1 consent evidence.
4. PAY1 can progress independently after S0, with its own owner decisions.
5. P1 after S0/C1/OPS1-F.
6. P2 and AI1 after their respective prerequisites and decisions.
7. OPS1-C after all required domain adapters.
8. SQLite/PostgreSQL parity, concurrency, crash/restore and regression evidence.
9. Security/privacy/payment/legal review and explicit owner release Go.

**Parallelizable without changing these dependencies**

- source inventory refresh;
- pure interface/DTO drafts;
- synthetic test design and acceptance-case catalogues;
- API-to-caller mapping;
- independent PAY1 policy/evidence review;
- migration manifest and documentation review.

Parallel work does not permit skipping a prerequisite or running migrations early.

## 8. Exact permission requests that will be raised later

The assistant will stop and ask before any of the following:

1. changing G34 or D-01–D-10 policy state;
2. modifying application runtime code beyond an approved additive contract-only slice;
3. creating/changing schema or migration artifacts that can alter runtime data;
4. connecting to SQLite/Neon/PostgreSQL, including isolated test branch;
5. running tests, compile checks or GitHub Actions under current restrictions;
6. changing production storage/backend/environment or migrating old Infrlo SQLite data;
7. starting/stopping/redeploying workers, contacting Telegram/provider APIs or deploying;
8. merging/retargeting/closing PRs or changing PR workflow;
9. purchasing services, changing billing or incurring paid usage.

A permission request must state exact repository/branch, files/resources, operation, expected impact, risk, rollback/recovery and what remains untouched.

## 9. Recommended next safe work

G98 can complete Workstream A-01/A-05/A-06 as static artifacts: source-hash freeze, operational/clock caller classification, and a complete API-to-caller closure worksheet. Workstream A-02/A-03/A-04 can be specified as pure interface drafts, but no runtime integration or owner policy will be assumed.

## 10. Result

G97 establishes a dependency-ordered backlog and makes permission boundaries explicit. It does not change application code or runtime behavior.

**Implementation status: NOT STARTED BY G97.**  
**Owner decisions: OPEN.**  
**Database/test execution authorization: NONE.**  
**Release: NO-GO.**
