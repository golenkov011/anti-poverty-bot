# G254 — Critical Path, Owner Decisions and Parallel Workstream Register

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only integrated planning register.

## 1. Purpose

G254 consolidates approved architecture, open owner decisions, implementation permissions and parallel workstreams into one critical-path register. It is intended to prevent repeated audits, hidden scope changes and premature implementation.

The project target launch date remains 2027-01-02. The target is not a reason to waive payment, legal, privacy, security, database or acceptance gates. G254 does not claim the date is currently achievable; the remaining work and external approvals must be measured honestly.

## 2. Approved architecture baseline

| Decision | Status | What is fixed |
|---|---|---|
| G148 Option A | APPROVED | One generic ExternalOperation mechanism; no separate provider-operation journal |
| O150-01..08 | APPROVED | Canonical identity/fingerprint/evidence/lease/UoW/audit principles |
| O203-01..06 | APPROVED at architecture level | Cross-context concurrency blueprint; exact quota semantics under O203-06 remain open |
| O246-01..05 | APPROVED | Separate per-user fence, generic ExternalOperation ownership, one lease, atomic authorization+RUNNING, close/revoke precedence |
| D-03 Model C | APPROVED | Consent evidence model direction only |
| A2 and B3 | APPROVED | Previously recorded directions only |

Approval does not grant source/test/schema/DB/provider/Actions/production/deployment/merge permission.

## 3. Owner decision register and criticality

### 3.1 G34 lifecycle decisions — critical path

| Decision | Recommended direction already documented | Why it blocks implementation |
|---|---|---|
| G34-O1 | Canonical lifecycle state vocabulary and explicit transition rules | Fence/close integration cannot rely on partial state model |
| G34-O2 | Step-level retry/recovery; UNKNOWN blocks dependent progress | External effects must not be blindly repeated |
| G34-O3 | Immutable, versioned procedure graph | Running close operation must remain interpretable across deploys |
| G34-O4 | Separate notification/outbox worker | Lifecycle transaction must not call network |
| G34-O5 | Quarantine ambiguous legacy APPLIED operations | Old state cannot be assumed completed without evidence |

Status: OPEN. The exact owner decision packet G173 remains the response authority. O246 does not settle these decisions.

### 3.2 Data/security/legal/operations decisions

| Decision | Status | Critical dependency |
|---|---|---|
| D-01 provider/storage region | OPEN | Data residency and processor selection |
| D-02 key custody/rotation | OPEN | HMAC identity aliases, integrity evidence and recovery |
| D-03 consent evidence Model C | APPROVED direction; legal details OPEN | Notice text, evidence retention and lawful processing |
| D-04 payment evidence | OPEN | Charge/entitlement/refund/recovery retention and deletion behavior |
| D-05 AI in-flight cost/evidence | OPEN | Preserve potentially billable calls through revoke/delete |
| D-06 reminder delivery/revoke/timeout | OPEN | UNKNOWN, retry and privacy/consent boundary |
| D-07 legacy migration | A2 direction APPROVED; remaining mapping OPEN | Legacy row classification and quarantine |
| D-08 test DB identity/permissions | OPEN | Safe PostgreSQL integration tests |
| D-09 backup/restore/deletion replay | OPEN | Recoverability of evidence and deletion workflow |
| D-10 legal/tax/consumer/operator model | OPEN | Real paid launch and customer-facing obligations |
| O-113-01..10 | OPEN | Qualified legal review of retention and evidence |

No retention duration or legal conclusion is invented here.

### 3.3 Reminder product decisions

R241-D01..D07 remain OPEN:
- DST fall-back fold choice;
- task due-date display timezone;
- behavior when overdue task reminders are re-enabled;
- distributed worker topology;
- exact task-repeat cadence behavior and DST edge acceptance;
- related reminder timing and retry semantics.

O246 fixes concurrency/authorization principles, not these user-visible product choices.

### 3.4 AI quota decision

O203-06 architecture topic was approved, but the exact quota counting policy remains OPEN. G208's recommended policy is not approved. Current code uses UTC calendar-month buckets and shares ai_usage period rows with project-wide budget sums. Do not silently switch to rolling 30-day quota or alter request_count semantics.

## 4. Workstream critical path

| Order | Workstream | Can proceed now? | Required gate |
|---|---|---|---|
| 0 | Source-free documentation, static inventory, decision crosswalk | YES | Existing permissions |
| 1 | G34 lifecycle owner decisions and D-06/D-10/O-113 review | Owner/legal input required | Explicit decisions |
| 2 | Complete current-source callsite and lock/resource proof | YES, static only | Fresh source fetch; no runtime claim |
| 3 | Pure fence/UoW/occurrence contract freeze | YES, documentation only | Owner decisions; exact source approval later |
| 4 | Source implementation of pure contracts | NO | Separate exact source-file/function approval |
| 5 | SQLite/PostgreSQL adapters and schema migration | NO | Separate schema/DB approval, D-08/D-09 |
| 6 | Test authoring | NO unless separately approved | Exact test file scope |
| 7 | Test execution / PostgreSQL concurrency | NO | Separate execution and isolated DB permission |
| 8 | Runtime migration of AI/payment/reminder/close flows | NO | Source approval + passing acceptance evidence |
| 9 | Provider API verification / real Telegram operations | NO | Exact provider-call approval |
| 10 | Production cutover, restart, deploy | NO | Separate production/deployment approval |
| 11 | Legal commercial launch and accepting payments | NO | D-10/O-113, payment/security/release gates |

## 5. Parallel work that does not block on the same owner decision

These documentation/static streams can proceed independently:
- refresh direct caller manifest/source fingerprint and exact AST validator execution runbook (execution itself awaits a local authorized checkout);
- complete payment workflow-to-ExternalOperation mapping;
- complete AI authorization/accounting/answer-delivery crosswalk;
- complete reminder occurrence/time semantics contract;
- complete task/plan writer and close-fence callsite inventory;
- build exact source fingerprint ledger for each candidate work package;
- prepare acceptance matrix and failure injection plan without editing tests.

Do not run the AST validator remotely through an unrelated environment, and do not regenerate G54/G132 without separate approval.

## 6. Critical-path blockers and exit criteria

### Gate A — Owner/legal decisions
Exit only when:
- G34-O1..O5 are explicitly resolved;
- D-06 reminder policy is explicit;
- D-10 operator/legal model is reviewed;
- O-113 retention/evidence policy has qualified legal input;
- D-01/D-02/D-04/D-05/D-08/D-09 are resolved to the level required by the implementation slice.

### Gate B — Technical design
Exit only when:
- current source caller inventory is validated;
- global lock/wait graph is complete;
- fence-first order has no unresolved inversion;
- one canonical ExternalOperation lease is demonstrated;
- no nested legacy transaction wrappers remain in the composed path;
- SQLite/PostgreSQL parity plan and rollback are approved.

### Gate C — Implementation and verification
Exit only when:
- exact source changes are approved and read back;
- concrete adapters/migrations are approved and verified;
- isolated unit/SQLite/PostgreSQL/two-session/failure-injection tests pass;
- no critical or high severity acceptance failures remain;
- readiness is read-only and migration does not run unexpectedly at startup.

### Gate D — Runtime and commercial readiness
Exit only when:
- legacy/new workers cannot overlap;
- provider unknown outcomes are recoverable without blind retries;
- privacy, deletion, payment, AI and reminder flows pass their acceptance matrices;
- legal, tax, consumer and privacy notices are reviewed;
- real payment flow has explicit operator approval and reconciliation path;
- production rollout and rollback are explicitly approved.

## 7. Schedule risk

As of 2026-12-24:
- eight calendar days remain to 2027-01-02;
- G34 owner decisions, legal retention review, exact database test approval and production approval remain open;
- concrete fence/operational UoW/ExternalOperation/reminder adapters are not implemented in the reviewed runtime;
- global lock order is not proven;
- payment changes are not fully verified by tests/runtime evidence.

Therefore 2027-01-02 remains a target, not a confirmed release date. A truthful go/no-go assessment must follow the gates above. Do not label the project production-ready based on documentation completion.

## 8. Next safe steps

1. G255: finish the cross-context lock-order proof obligations and identify exact remaining unproven edges.
2. G256: prepare the consolidated G34 owner decision response sheet, reusing G173 wording without silently changing it.
3. G257: refresh the payment/AI/reminder source fingerprints and function-level caller map.
4. After those, prepare bounded implementation approval packets only for the critical path. No code, tests, schema, DB or runtime operations without separate permission.

## 9. Non-actions

G254 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.
