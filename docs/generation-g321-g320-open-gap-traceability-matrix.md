# G321 — G320 open-gap traceability matrix

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only traceability review; no database access, file handling, SQL, code, tests or runtime operations.

## 1. Purpose

G321 maps every G320 register item to its governing source documents and sections, classifies the closure mechanism, and identifies dependencies. The objective is to make it possible to advance a gate without reopening approved decisions or confusing a written decision with operational evidence or implementation permission.

G321 is a traceability index, not a new architecture decision and not an execution authorization. Where a section number is not explicitly established by the source document, G321 identifies the governing document and topic rather than inventing a section reference.

## 2. Reviewed baseline

| Artifact | Governing subject | Reviewed branch artifact |
|---|---|---|
| G306 | AuthorizationFence bootstrap source matrix, candidate ownership and aggregate-only inspection | docs/generation-g306-authorization-fence-bootstrap-source-matrix.md |
| G309 | Migration runner, immutable ledger, preflight/apply/postconditions, readiness and recovery | docs/generation-g309-migration-runner-and-readiness-design.md |
| G317 | Bounded DDL authoring record and exact SQLite migration artifact/checksum | docs/generation-g317-approved-g316-sqlite-ddl-authoring-and-artifact-record.md; migrations/sqlite_external_operation_schema_v1.sql; migrations/sqlite_external_operation_schema_v1.sha256.md |
| G318 | Offline-copy provenance, safe capture, isolation, read-only inspection and stop conditions | docs/generation-g318-safe-offline-sqlite-copy-and-read-only-inspection-protocol.md |
| G319 | Inspection acceptance gates, aggregate-only report and disclosure threshold | docs/generation-g319-g318-inspection-acceptance-checklist-and-report-contract.md |
| G320 | Consolidated owner decisions, missing evidence and separate approvals | docs/generation-g320-consolidated-open-gaps-decisions-evidence-and-approval-register.md |

G321 does not change the meaning or approval status of O300, O308, O310 or O314.

## 3. Owner-decision traceability (OD-01…OD-04)

| G320 ID | Exact governing source | Relevant section/topic | Closure type | Dependency and closure evidence |
|---|---|---|---|---|
| OD-01 — aggregate disclosure threshold | G319 | §9.4 Open reporting decision; §7.4 Aggregate reconciliation; §10 Stop and escalation rules | Owner decision | Owner approves numeric small-cell threshold and suppression rule. Record exact value, scope, audience and treatment of complementary cells in a separate decision record. Until then, no externalized aggregate report. |
| OD-02 — migration_key grammar | G309 | §4.1 Approved logical shape; §4.2 Migration identity and checksum proposal; §5 Migration artifact lifecycle; §12 Open decisions | Owner decision | Approve exact grammar, uniqueness scope and never-reuse policy. Record the approved grammar verbatim. This is required before runner/receipt implementation and final migration package approval. |
| OD-03 — G317 exact DDL disposition | G317 | Authoring scope, artifact inventory, unresolved items and permission boundary; SQL artifact plus checksum manifest | Owner review/decision, followed by separate approval for next activity | Review exact SQL bytes and SHA-256 manifest against approved O300/O308/O310/O314 contracts and actual schema evidence when available. Record accept/reject and exact next scope. Approval to author is not approval to execute, validate against a database or implement a runner. |
| OD-04 — RPO/RTO, backup region and retention | G309 | §6.3 Backup and recovery; §12 Open decisions and evidence still required | Owner/operations decision | Approve target-class-specific RPO, RTO, backup region, retention and accountable operator. Record the operational policy and target scope before migration execution planning. |

### 3.1 Decision closure rules

- A decision is closed only by an explicit owner response recorded with exact wording and scope.
- A recommendation in G309 is not an approved value.
- A decision may be DEFERRED; its dependent gates remain blocked.
- A decision record does not grant implementation or execution permission unless it explicitly names that activity and scope.
- OD-03 is not closable from the authoring approval alone; it requires review of the exact artifact and a distinct decision about the next stage.

## 4. Operational-evidence traceability (EV-01…EV-10)

| G320 ID | Exact governing source | Relevant section/topic | Closure evidence | Gate effect |
|---|---|---|---|---|
| EV-01 — identified offline target and provenance | G318 | §§1–4, current status, scope and permitted target class, acquisition prerequisites | Approved target identity, source provenance, operator, capture method and explicit acquisition/inspection scope | Blocks G304 and G318 gate A |
| EV-02 — consistent capture and journal/sidecar evidence | G318 | Acquisition prerequisites; SQLite journal mode and WAL/SHM/rollback-journal treatment; capture procedure | Evidence writer exclusion and SQLite-consistent capture including required sidecars | Blocks G318 gate A |
| EV-03 — immutable original, working copy and manifest | G318; G319 | G318 chain-of-custody/integrity requirements; G319 §3 gates A6–A7 and §7.2 | Separate immutable original and isolated working copy, byte sizes and matching SHA-256 manifest | Blocks G318 gate A/B |
| EV-04 — read-only tool safety | G318; G319 | G318 read-only inspection and stop conditions; G319 §4 gates B4–B8 | Exact tool/version/configuration, read-only behavior, no-create/no-recovery safeguards, isolation and approved query allowlist | Blocks G318 gate B |
| EV-05 — actual schema fingerprint | G306; G319 | G306 §4 Aggregate-only inspection plan; G319 §5.1 Structural checks and §7.3 Schema summary | Actual observed schema fingerprint, table/column inventory and classified differences from source declarations | Blocks G304 and G319 gate C |
| EV-06 — actual candidate and invalid-owner counts | G306; G319 | G306 §§3–4 Candidate union and Aggregate-only inspection plan; G319 §§5.2–5.3 | Approved aggregate metrics for all 24 direct-user tables and related AI reconciliation owner join; no row-level output | Blocks bootstrap acceptance |
| EV-07 — existing fences and conflicts | G306; G309; G319 | G306 §5 Fence bootstrap acceptance criteria; G309 §§7.2, 8 and 10; G319 §5.3 | Actual target fence-state aggregates and reconciliation against the fail-closed bootstrap rules | Blocks bootstrap acceptance |
| EV-08 — target SQLite version/feature compatibility | G317; G318; G319 | G317 artifact header and feature floor; G318 target/tool identification; G319 §5.1 | Target SQLite library/runtime version plus explicit compatibility review against exact artifact features | Blocks DDL compatibility acceptance |
| EV-09 — G317 parser/engine acceptance | G317; G309 | G317 exact artifact/checksum; G309 §§5–7 artifact lifecycle, preflight and apply contract | Separately approved isolated validation report for exact artifact bytes and named SQLite version; never production | Blocks final DDL validation |
| EV-10 — backup/restore proof | G309; G318 | G309 §§6.3 and 9; G318 acquisition, integrity and recovery/stop protocol | Separately approved isolated restore rehearsal with verified backup identity, outcome and recovery evidence | Blocks target-specific execution |

### 4.1 Evidence closure rules

- Evidence must come from the specifically authorized target and operation; source code or a schema design is not target evidence.
- EV-01 through EV-04 are prerequisites to opening a working copy.
- EV-05 through EV-08 must be obtained only under a separately approved read-only inspection scope.
- EV-09 requires a distinct isolated validation scope; read-only inspection approval does not cover SQL parser/engine execution.
- EV-10 is a separate recovery rehearsal; it is not implied by producing a backup or checksum.
- If any required evidence is absent, contradictory or outside the approved scope, retain the corresponding BLOCKED status.

## 5. Implementation and execution approval traceability (AP-01…AP-10)

| G320 ID | Governing design | Required separate approval boundary | Closure evidence |
|---|---|---|---|
| AP-01 — DDL correction/replacement | G317; G309 §§4–5 | Exact file, exact byte-level change, rationale, resulting checksum and review scope | Owner approval for the revised immutable artifact; prior artifact remains preserved |
| AP-02 — migration runner | G309 §§3–9 | Exact modules/files, target selection, preflight, cross-process lock, transaction, immutable receipt, recovery and postconditions | Approved implementation diff and separately authorized validation evidence |
| AP-03 — test authoring | G309 §§7–11; G320 §5 | Exact test files, scenarios, fixtures and isolation boundaries | Explicit approval of test scope and reviewable test changes |
| AP-04 — test execution | G309 §§7–11 | Exact command, isolated target, expected side effects, resource/cost boundaries | Explicit execution approval and captured result; never infer from authoring approval |
| AP-05 — SQLite adapter/repository | G301/G307/G309; G320 §5 | Exact interfaces/files, transaction/session ownership, error semantics and compatibility | Separate implementation approval and reviewed code |
| AP-06 — AuthorizationFence bootstrap | G306 §§3–5; G309 §10 | Exact source tables, candidate reconciliation, quarantine behavior, blocked version-0 creation and no-unblock invariant | Separate implementation approval plus aggregate reconciliation validation |
| AP-07 — runtime readiness wiring | G309 §§3, 8 and 10 | Exact startup/readiness modules; strictly read-only readiness; no implicit DDL or bootstrap | Separate implementation approval and evidence readiness cannot mutate |
| AP-08 — PostgreSQL/Neon schema and adapter | G309 §11 | Exact branch/database, DDL, type parity, transaction/lock/rollback semantics and isolated target | Separate backend-specific design and implementation approval; no production changes implied |
| AP-09 — target migration execution | G309 §§6–10 | Exact target, backup, maintenance window, operator, artifact checksum, command, recovery plan and execution window | Explicit target-specific execution approval and immutable operational receipt |
| AP-10 — production/Infrlo/Neon configuration/deploy/restart | G309 §§8, 11 and 14; G320 §8 | Exact service/environment and exact configuration or deployment action | Separate production/environment approval and verified change record |

### 5.1 Approval closure rules

- AP-01 through AP-10 are permissions, not missing design paragraphs. More documentation cannot close them.
- An approval to author tests does not approve running them.
- An approval to implement a runner does not approve using it against a target.
- An approval to inspect a database does not approve DDL or migration.
- A successful isolated test does not approve production execution.
- A broad “continue” instruction does not override the explicit boundaries recorded in G317–G320.

## 6. Cross-register dependencies

The dependency chain below is normative for sequencing; it is not a grant of permission.

1. OD-01 must be closed before aggregate inspection results are shared outside the restricted environment.
2. EV-01, EV-02 and EV-03 must pass before a working copy is opened.
3. EV-04 must pass before read-only inspection begins.
4. EV-05 through EV-08 require a valid inspection scope and successful G318 gates A/B.
5. OD-02 and OD-03 must be resolved before final migration package/runner approval.
6. EV-09 requires a separately approved isolated SQL validation scope.
7. OD-04 and EV-10 are required inputs to target-specific migration execution planning.
8. AP-02, AP-05, AP-06 and AP-07 are independent implementation gates; one does not authorize another.
9. AP-09 follows reviewed artifact, implementation, isolated validation and recovery evidence.
10. AP-10 remains a separate production/environment authorization even after AP-09.

No dependency is satisfied merely because its document exists.

## 7. Items that can be closed without operational database evidence

The following can be resolved through explicit owner decisions or documentary review, without opening a database:

- OD-01: approve the aggregate disclosure threshold and suppression policy.
- OD-02: approve exact migration_key grammar and non-reuse policy.
- OD-04: approve RPO/RTO, backup region, retention and accountable operator for a named target class.
- OD-03: owner can review the authored artifact and checksum as a documentary review, but cannot establish target compatibility or runtime acceptance without later evidence.
- AP-01: a narrowly scoped approval can authorize a proposed artifact correction; the correction still requires exact review/checksum.
- AP-02 through AP-10: the owner can grant or defer exact permissions, but granting permission does not prove implementation correctness or operational success.

These items may be decided now if the owner chooses. G321 does not request or presume those decisions.

## 8. Items that cannot be closed by documentation alone

The following require real, separately authorized operational evidence:

- EV-01–EV-04: target acquisition, provenance, consistent capture, isolation, integrity and tool safety.
- EV-05–EV-08: actual target schema, data aggregates, existing fence state and runtime SQLite compatibility.
- EV-09: actual isolated SQLite parser/engine acceptance of the exact artifact.
- EV-10: actual isolated backup restore rehearsal.
- Implementation acceptance under AP-02–AP-08 requires actual approved implementation and appropriate validation; writing a design document is insufficient.
- Target execution under AP-09 and production/environment changes under AP-10 require their own authorized operations and verifiable results.

## 9. Consistency findings and corrections to avoid

The traceability review found no reason to reopen O300/O308/O310/O314. It identified the following interpretation controls:

1. **OD-03 has two distinct milestones:** documentary owner review of exact DDL bytes, then a separate decision authorizing a named next activity. Neither milestone implies SQL execution.
2. **EV-09 is not part of read-only inspection:** SQL parser/engine validation is an execution activity and requires its own isolated approval.
3. **EV-10 is not ordinary backup evidence:** it requires an actual restore rehearsal in an isolated target.
4. **OD-01 governs disclosure, not collection:** aggregate inspection can remain inside a restricted environment only under an approved query scope; external reporting still requires the threshold.
5. **Inspection COMPLETE is not migration-ready:** G319 §6 explicitly limits COMPLETE to completion of bounded read-only inspection.
6. **Migration identity recommendation is not approval:** G309 §4.2 is a proposal; exact grammar remains OD-02.
7. **Approved architecture does not authorize implementation:** O300/O308/O310/O314 remain design constraints, not implementation or execution grants.

No contradictions requiring a change to G317 SQL bytes were established by this documentation-only traceability review. This is not a semantic or SQLite-engine validation of the SQL artifact.

## 10. Current status after G321

| Area | Status |
|---|---|
| Documentation traceability | COMPLETE for G320 register items |
| Owner decisions OD-01…OD-04 | OPEN; no new owner decisions made |
| Operational evidence EV-01…EV-10 | OPEN / NOT EVIDENCED as recorded in G320 |
| Implementation/execution approvals AP-01…AP-10 | NOT AUTHORIZED unless separately approved |
| G304 database inspection | BLOCKED |
| G317 SQL engine validation/application | BLOCKED |
| Production, Infrlo, Neon and live bot changes | OUT OF SCOPE |

G321 closes the documentation traceability task only. It does not close any owner decision, operational evidence item, implementation approval or execution gate.

## 11. Next safe step

The next useful step is not another broad inventory. The owner may choose to resolve one or more of OD-01, OD-02 or OD-04 through explicit, narrowly scoped decisions. OD-03 can be reviewed as a documentary artifact decision, with its limitations stated.

If the owner does not wish to make those decisions yet, pause at this gate. Continue only if new source evidence or a concrete contradiction appears; do not generate documentation without new information.

## 12. Non-actions

For G321:
- no database file was located, copied, opened, mounted, attached or inspected;
- no SQLite/PostgreSQL command, SQL, PRAGMA, integrity check or data query was run;
- no user or payment data was accessed;
- no source code, tests, SQL, schema or runtime files were changed;
- no tests, compilation or GitHub Actions were run;
- no Telegram/provider call, billing operation, deployment, merge or PR workflow change was performed.
