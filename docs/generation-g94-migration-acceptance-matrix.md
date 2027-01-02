# G94 — migration acceptance matrix

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DRAFT / NOT APPROVED / NOT EXECUTED  
**Связанные артефакты:** G93 migration/readiness/recovery contract; G94 machine-readable registry draft.

## 1. Назначение

Матрица переводит контракты G93 в проверяемые acceptance gates по каждому schema context. Это перечень критериев для будущей реализации и доказательств, а не отчёт о прохождении проверок.

Все строки ниже имеют текущий статус NOT IMPLEMENTED / NOT VERIFIED. Ни одна миграция не разрешена к запуску.

## 2. Общие gates

| ID | Критерий | Требуемое доказательство | Текущий статус |
|---|---|---|---|
| A-01 | Target identity точна и подтверждена | backend/environment/database/branch fingerprint, без секретов | NOT VERIFIED |
| A-02 | Registry entry неизменяема | migration ID/version/source revision/artifact checksum | DRAFT |
| A-03 | Все dependencies завершены | exact dependency receipt IDs/checksums | NOT VERIFIED |
| A-04 | Preflight read-only | повторный запуск без DDL/DML и одинаковые агрегированные результаты | NOT VERIFIED |
| A-05 | Backup/restore пригодность подтверждена | restore rehearsal и integrity evidence | NOT VERIFIED |
| A-06 | Migration receipt durable | стабильный run ID, phases, checkpoint, counts, digests | NOT IMPLEMENTED |
| A-07 | Ambiguous commit безопасен | read-after-commit по stable IDs, без blind retry | NOT VERIFIED |
| A-08 | Postflight независим | schema manifest, constraints, row counts, disposition и invariants | NOT VERIFIED |
| A-09 | Runtime startup gate обязателен | token связан с target/schema/restore epoch; workers gated | NOT IMPLEMENTED |
| A-10 | Backend parity доказана | SQLite + PostgreSQL contract/concurrency/fault suite | NOT RUN |
| A-11 | Security/privacy review завершён | approved data minimization, access, retention, key policy | NOT APPROVED |
| A-12 | Owner release Go получен | явное решение владельца для точной версии и target | NOT APPROVED |

## 3. Контекстная acceptance matrix

### S0 — schema baseline and registry

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| S0-01 | Exact target and schema namespace verified | non-secret target fingerprint | NOT VERIFIED |
| S0-02 | All existing schema objects inventoried and classified | tables/columns/PK/indexes/constraints manifest | NOT VERIFIED |
| S0-03 | Manifest tied to immutable source revision/checksum | registry artifact | DRAFT |
| S0-04 | Readiness performs no writes | read-only contract tests and catalog comparison | NOT RUN |
| S0-05 | Unknown schema objects are surfaced, not silently repaired | incompatible/unknown readiness fixture | NOT RUN |

### C1 — consent evidence and projections

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| C1-01 | Primary, terms and AI purposes remain distinct | schema/API contract and tests | NOT IMPLEMENTED |
| C1-02 | No grant is inferred from missing/legacy projection | legacy disposition report | NOT VERIFIED |
| C1-03 | Evidence contains subject, purpose, policy version and source evidence | row-level contract tests using synthetic data | NOT RUN |
| C1-04 | Projection derives only from verified events | deterministic projection parity | NOT RUN |
| C1-05 | Ambiguous legacy users require re-consent or review | quarantine/re-consent counts | NOT VERIFIED |

### OPS1-F — lifecycle foundation

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| OF-01 | One shared per-user lifecycle mutex domain exists | adapter/schema inspection | NOT IMPLEMENTED |
| OF-02 | Product write and revoke/delete serialize on same lock | concurrency race tests | NOT RUN |
| OF-03 | UserDataContext is immutable and fenced | stale-context contract tests | NOT RUN |
| OF-04 | Operation journal uses stable IDs, CAS and fencing | schema + crash/lease tests | NOT IMPLEMENTED |
| OF-05 | Deletion ledger and restore replay block workers until complete | restore/tombstone replay evidence | NOT IMPLEMENTED |

### PAY1 — payment and subscription integrity

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| PAY-01 | Payment scope remains separate from generation by default | schema ownership review | NOT VERIFIED |
| PAY-02 | Entitlement maps to exact confirmed charge/chain evidence | synthetic and isolated DB reconciliation tests | NOT RUN |
| PAY-03 | Timestamp-only chain inference is rejected | ambiguous-chain fixtures | NOT RUN |
| PAY-04 | Refund/cancel/expiry and payment history reconcile | lifecycle contract and audit evidence | NOT VERIFIED |
| PAY-05 | Unknown Telegram outcome is not blindly retried | fault injection and reconciliation evidence | NOT RUN |

### P1 — core product data

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| P1-01 | Every active row has exact user + generation owner | profiler and postflight aggregate report | NOT VERIFIED |
| P1-02 | Ambiguous legacy rows are quarantined | disposition report with source counts | NOT VERIFIED |
| P1-03 | Composite constraints prevent cross-generation links | SQLite/PostgreSQL constraint tests | NOT RUN |
| P1-04 | Diagnostic finalization has stable idempotent receipt | retry/crash/commit-ambiguity tests | NOT RUN |
| P1-05 | All product callers use context-bound repositories | caller manifest closure evidence | NOT VERIFIED |

### P2 — reminders and delivery

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| P2-01 | Each occurrence has exact generation and stable ID | schema/ownership tests | NOT IMPLEMENTED |
| P2-02 | Lease owner, expiry and fencing are exact-CAS protected | competing-worker tests | NOT RUN |
| P2-03 | Revoke/close blocks new delivery authorization | race tests | NOT RUN |
| P2-04 | Unknown Telegram send is reconciled, not blindly resent | D-06 approval and fault-injection evidence | NOT APPROVED |
| P2-05 | Startup does not create/backfill reminder occurrences | import/startup side-effect tests | NOT RUN |

### AI1 — AI request and provider accounting

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| AI-01 | Per-generation quota is separate from global provider spend | schema/accounting contract | NOT IMPLEMENTED |
| AI-02 | Provider usage and unknown exposure reconcile by stable operation ID | accounting ledger tests | NOT RUN |
| AI-03 | Global spend survives product deletion | delete/reconcile integration test | NOT RUN |
| AI-04 | AI request requires primary consent, AI consent and entitlement | coordinator contract tests | NOT RUN |
| AI-05 | Final same-generation/consent fence precedes Telegram delivery | race/fault tests | NOT RUN |
| AI-06 | Provider call is outside DB transaction and correlated | adapter contract + provider stub tests | NOT RUN |

### OPS1-C — lifecycle close saga

| ID | Acceptance criterion | Evidence required | Current |
|---|---|---|---|
| OC-01 | Close procedure is immutable/versioned and allowlisted | approved G34 registry | NOT APPROVED |
| OC-02 | Saga resumes exact unfinished step | crash/restart tests | NOT RUN |
| OC-03 | Cleanup respects product/AI/payment ownership boundaries | per-context postcondition reports | NOT VERIFIED |
| OC-04 | External UNKNOWN blocks false completion | reconciliation/operator review evidence | NOT RUN |
| OC-05 | Completion requires all postconditions and deletion receipt | lifecycle close acceptance report | NOT IMPLEMENTED |
| OC-06 | Re-consent creates a new generation only after close policy permits | lifecycle transition tests | NOT RUN |

## 4. Required evidence package per migration run

A future run is reviewable only when it contains:

1. approved registry entry and owner authorization bound to exact target and migration IDs;
2. source revision, artifact checksum and manifest checksum;
3. preflight report, including source-data disposition and stop conditions;
4. durable migration receipt with stable run ID and checkpoints;
5. exact dependency receipt references;
6. postflight report with independent invariant checks;
7. SQLite/PostgreSQL parity evidence where applicable;
8. crash/commit ambiguity and restore/replay evidence;
9. safe diagnostics without secrets or financial payloads;
10. explicit owner decision to proceed to the next gate.

A green SQL command or successful process exit is not sufficient evidence.

## 5. Current blockers and authorization

- G34 remains OPEN.
- D-01–D-10 remain OPEN.
- Concrete SQLite/PostgreSQL adapters and migration runner are not confirmed.
- Read-only readiness implementation and runtime startup token are not confirmed.
- No migration target was authorized.
- No tests, compile checks, GitHub Actions, database connections or migration operations were run in this package.
- Existing restrictions on production, Neon, Infrlo, provider, Telegram, deployment and PR workflow remain unchanged.

**Release status: NO-GO.** This matrix is a draft acceptance specification, not proof of implementation or readiness.

## 6. Next safe package

G95 may statically reconcile the G94 registry dependency graph against G79/G93 and validate that the draft contains no cycles, missing prerequisites or implicit approvals. Any implementation, DB operation or restricted verification will be paused for explicit permission.
