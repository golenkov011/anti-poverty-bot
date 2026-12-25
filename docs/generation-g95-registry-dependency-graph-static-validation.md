# G95 — registry dependency graph static validation

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC VALIDATION / NO EXECUTION AUTHORITY  
**Источники:** G79 cross-context dependency graph; G93 per-context migration/readiness/recovery contract; G94 machine-readable registry draft and acceptance matrix.

## 1. Цель и границы

G95 проверяет внутреннюю согласованность G94: существование всех migration IDs, полноту ссылок dependencies, отсутствие циклов, соответствие critical path G79 и сохранение owner approval gates.

Проверка ограничена чтением GitHub-файлов и локальной логической проверкой содержимого. Не выполнялись DB connections, DDL/DML, migration, tests, compile, GitHub Actions, runtime, production, Neon, Infrlo, Telegram/provider или PR workflow operations.

## 2. Проверенный registry snapshot

- Registry: docs/generation-g94-migration-registry-draft.json
- Registry blob SHA: 83162e52310baee4906dec56bef0e76900d119c3
- Acceptance matrix: docs/generation-g94-migration-acceptance-matrix.md
- Acceptance matrix blob SHA: a00fe0e2897ee659db62dcd8fb79456f3935f742
- Registry schema version: 1.0-draft
- Migration entries: 8
- Execution authorization: false for all entries
- Owner decision register: all OPEN
- Release status: NO_GO

## 3. Dependency graph

| Migration ID | Context | Dependencies | Owner gates |
|---|---|---|---|
| S0-BASELINE-001 | S0 | — | schema baseline policy |
| C1-CONSENT-EVIDENCE-001 | C1 | S0 | G34, D-02, D-03 |
| OPS1-F-LIFECYCLE-001 | OPS1-F | S0 | G34, D-02, D-03 |
| PAY1-PAYMENT-INTEGRITY-001 | PAY1 | S0 | D-01, D-04, D-09, D-10 |
| P1-PRODUCT-GENERATION-001 | P1 | S0, C1, OPS1-F | D-02, D-07, D-08 |
| P2-REMINDER-DELIVERY-001 | P2 | S0, C1, OPS1-F, P1 | D-03, D-06, D-10 |
| AI1-PROVIDER-ACCOUNTING-001 | AI1 | S0, C1, OPS1-F | D-02, D-05, D-08, D-09, D-10 |
| OPS1-C-LIFECYCLE-CLOSE-001 | OPS1-C | OPS1-F, C1, P1, P2, PAY1, AI1 | G34, D-01…D-10 |

C1 and OPS1-F intentionally share S0 as their only migration dependency in this draft. Their semantic contracts and implementation must coordinate on the same lifecycle/consent boundary, but neither migration is declared a prerequisite of the other. This avoids an artificial dependency cycle while preserving the G79 requirement that both foundations precede P1/P2/AI1 cutover.

PAY1 remains independently migratable after S0, subject to its own owner decisions and exact payment evidence. Product generation ownership is not imposed on payment records by default.

## 4. Static validation results

| Check | Result | Meaning |
|---|---|---|
| JSON parse | PASS | registry is syntactically valid JSON |
| Unique migration IDs | PASS | all 8 IDs are distinct |
| Dependency references | PASS | no missing dependency IDs |
| Directed cycle detection | PASS | no cycles found |
| All entries execution_authorized=false | PASS | registry does not authorize execution |
| Owner decisions all OPEN | PASS | no approval inferred |
| Release status NO_GO | PASS | registry cannot be treated as release evidence |
| Context acceptance sections | PASS | S0/C1/OPS1-F/PAY1/P1/P2/AI1/OPS1-C all represented |
| Acceptance statuses | PASS | matrix consistently marks evidence unimplemented/unverified/not run/not approved |

These are static document/graph checks only. They do not prove schema correctness, migration safety, adapter implementation, runtime behavior or database readiness.

## 5. Consistency with G79 critical path

The graph preserves the key dependency rules:

1. S0 is the root baseline.
2. C1 and OPS1-F are foundational prerequisites for generation-scoped product and AI/reminder cutover.
3. PAY1 is separate from product generation and can proceed independently after S0 once its own decisions/evidence are ready.
4. P1 requires S0 + C1 + OPS1-F.
5. P2 requires P1 + OPS1-F + consent boundary.
6. AI1 requires C1 + OPS1-F and the G42/G44 accounting/request contracts.
7. OPS1-C is last because it composes close/recovery across the domain adapters.

The graph describes logical prerequisites, not a physical DDL execution order. Exact physical ordering still depends on approved source profiling, migration manifest, compatibility window and recovery rehearsal.

## 6. Findings and remaining risks

- No structural dependency defect was found in the current G94 registry draft.
- Registry and acceptance matrix are drafts; migration SQL/artifacts and concrete adapters are not present.
- G94's machine-readable registry does not yet include approved exact target fingerprints, source revision pins for each future migration artifact, or production authorization; these must be supplied at the time of a separately approved implementation package.
- G34 and D-01–D-10 remain OPEN.
- No migration, DB operation, tests, compile, Actions or runtime evidence was produced.
- The previous permission restrictions remain unchanged.

## 7. Required owner decisions

Before implementation or execution, owner approval is required for G34 and applicable D-01–D-10. Each approval must be recorded explicitly against the exact policy version. A generic «Продолжай» is not interpreted as approval of those policy decisions or permission for database/production actions.

## 8. Result

**G95 static graph validation: PASS.**  
**Implementation readiness: NOT ESTABLISHED.**  
**Migration execution authorization: NONE.**  
**Release: NO-GO.**

## 9. Next safe package

G96 may reconcile the acceptance criteria with the existing caller inventories (G54/G81/G90) and identify which acceptance gates require evidence for each of the 140 caller rows and 156 direct calls. This can remain static and will not close any caller without implementation/runtime proof.
