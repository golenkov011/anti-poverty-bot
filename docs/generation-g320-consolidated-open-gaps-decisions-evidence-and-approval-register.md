# G320 — consolidated open-gap, owner-decision, evidence and approval register

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only consolidation; no database access, file handling, SQL, code, tests or runtime operations.

## 1. Purpose

G320 consolidates the unresolved work surrounding the SQLite migration and AuthorizationFence bootstrap into one register. Its purpose is to prevent three different kinds of work from being confused:

1. **Owner decisions** — normative choices that require an explicit decision by the project owner.
2. **Operational evidence** — facts that must be obtained from a specifically authorized target or operational process.
3. **Implementation/execution approvals** — permissions to change code, tests, schema, databases, services or production.

A gap being documented, a prior architecture decision, or a successful read-only inspection does not grant permission to perform another category of work.

G320 is a tracking document only. It does not resolve open decisions, acquire evidence, authorize implementation, or authorize execution.

## 2. Baseline and current disposition

The register is based on the following reviewed artifacts on this branch:

- G306 — AuthorizationFence bootstrap source matrix and aggregate-only query plan.
- G309 — migration runner, immutable migration ledger and read-only readiness design.
- G317 — approved bounded SQLite DDL authoring record and authored migration artifact/checksum manifest.
- G318 — safe offline SQLite copy and read-only inspection protocol.
- G319 — G318 inspection acceptance checklist and report contract.
- Approved owner decisions O300, O308, O310 and O314 as recorded in their respective generation documents.

Current facts and limitations:

- No safe offline SQLite copy is evidenced as available.
- G304 remains BLOCKED.
- No live or offline database was opened or inspected for this generation.
- The G317 migration artifact and SHA-256 manifest exist, but the SQL has not been executed, parsed by SQLite, or tested against a target database.
- Actual target schema, schema version, journal state, row population, invalid-owner counts, existing AuthorizationFence state and target compatibility remain unknown.
- The exact migration identity/key grammar was deliberately not guessed in the authored artifact.
- The aggregate disclosure threshold for small cells remains an owner decision.
- No migration runner, adapter/repository implementation, runtime wiring or target-specific migration execution is authorized by G320.

The approved architecture decisions are treated as fixed inputs unless a genuine contradiction or new owner decision is identified. G320 does not reopen O300/O308/O310/O314.

## 3. Register A — owner decisions still required

The entries below are open decisions only where the referenced documents explicitly leave a normative choice unresolved. No value is invented here.

| ID | Decision | Why it matters | Required owner action | Blocking scope |
|---|---|---|---|---|
| OD-01 | Aggregate disclosure threshold for small cells | Prevents aggregate counts from exposing or enabling reconstruction of individual accounts/payment records | Approve a numeric threshold and suppression rule before any report leaves the restricted inspection environment | Externalized inspection report |
| OD-02 | Stable migration_key grammar and naming policy | G309 requires stable migration identity; G317 intentionally leaves the key unassigned | Approve an exact grammar, uniqueness scope and non-reuse rule before runner/receipt implementation and final migration package approval | Migration package and runner |
| OD-03 | Final review disposition for G317 exact DDL bytes | Authorship approval in G316/G317 permitted bounded artifact authoring; it is not approval to execute the artifact | Review the exact artifact and checksum, resolve any remaining semantic/physical-schema questions, then separately approve or reject it for a named next stage | Migration artifact approval |
| OD-04 | Target-specific recovery objectives and retention | G309 leaves RPO/RTO, backup region and retention as operations decisions | Approve values and accountable operator for the intended target class before migration execution planning | Target-specific migration execution |

Decision handling rules:

- Do not infer an answer from silence, a previous approval for another scope, or a recommendation in a design document.
- Record each answer in a separate owner-decision record with exact option/text and scope.
- A decision does not itself authorize implementation or execution.
- If the owner elects to defer an item, record it as DEFERRED and keep every dependent gate blocked.

## 4. Register B — operational evidence still missing

These items are facts, not choices that can be resolved by drafting more documentation.

| ID | Evidence required | Current state | Safe way to satisfy later | Dependent gate |
|---|---|---|---|---|
| EV-01 | Identified offline SQLite target and provenance | Not evidenced | Owner supplies a purpose-prepared offline copy or separately approves an exact acquisition operation | G304 / G318 gate A |
| EV-02 | Consistent capture and journal/sidecar evidence | Unknown | Record SQLite-aware backup method, writer exclusion, WAL/SHM/rollback-journal treatment and capture provenance | G318 gate A |
| EV-03 | Immutable original, isolated working copy and integrity manifest | Not evidenced | Create under a separately approved acquisition scope; record sizes and SHA-256 digests | G318 gates A/B |
| EV-04 | Read-only tool and invocation safety | Not evaluated against a target | Approve exact tool/version, read-only mode, no-create/no-recovery behavior and query allowlist before opening | G318 gate B |
| EV-05 | Actual schema fingerprint and structural inventory | Unknown | Run only the separately approved bounded read-only checks against the working copy | G304 / G319 gate C |
| EV-06 | Actual aggregate candidate and invalid-owner counts | Unknown | Execute only approved aggregate-only G306 checks; retain row-level data inside restricted environment | G306 / G319 gate C |
| EV-07 | Existing AuthorizationFence rows and conflicts | Unknown | Inspect only after actual target schema and exact approved query list are established | Bootstrap acceptance |
| EV-08 | Target SQLite version/feature compatibility | Unknown | Record target library/runtime version through approved read-only evidence | DDL compatibility review |
| EV-09 | G317 SQL parser/engine acceptance | Not performed | Separate isolated validation approval and controlled test target required; never use production | DDL validation |
| EV-10 | Actual target backup/restore proof | Not evidenced | Separately approved restore rehearsal in an isolated environment, with evidence and no production substitution | Migration execution gate |

A GitHub source declaration, repository default path, environment variable, source-code census, SQL artifact, checksum or design document is not a substitute for target evidence.

## 5. Register C — implementation approvals still separate

The following activities require explicit owner approval for their exact scope, even after the related design and evidence are complete.

| ID | Activity requiring approval | Minimum bounded scope to specify | Must not be inferred from |
|---|---|---|---|
| AP-01 | Final DDL artifact correction or replacement | Exact file, exact proposed changes, rationale and new checksum | G316 bounded authoring approval |
| AP-02 | Migration runner implementation | Files/modules, target selection contract, lock, transaction and receipt behavior | G309 design |
| AP-03 | Isolated test authoring | Exact test files and scenarios; no production credentials/data | Architecture approvals |
| AP-04 | Test execution | Exact isolated target, command, expected side effects and cost | Permission to author tests |
| AP-05 | SQLite adapter/repository implementation | Exact interfaces, files, transaction/session ownership and error behavior | Logical schema approval |
| AP-06 | AuthorizationFence bootstrap implementation | Exact source set, reconciliation logic, fail-closed behavior and no-unblock invariant | G306 query plan |
| AP-07 | Runtime integration/readiness wiring | Exact modules and startup/readiness behavior; no implicit migration | G309 readiness design |
| AP-08 | PostgreSQL/Neon schema and adapter work | Exact branch/database, DDL, compatibility and isolation plan | SQLite artifact or cross-backend design |
| AP-09 | Any target-specific migration execution | Exact target identity, backup, maintenance window, operator, rollback/forward-fix and command | Test success or inspection completion |
| AP-10 | Production/Infrlo/Neon configuration, deployment or restart | Exact service/environment and action | Any design or implementation approval |

A single approval may cover more than one row only if it explicitly names each activity and its boundaries. No implicit bundling is permitted.

## 6. Register D — already approved decisions and boundaries not to reopen

The following decisions are recorded as approved and should be treated as constraints for subsequent work, not as open questions:

- O300-01..08: approved logical contract for ExternalOperation and UserAuthorizationFence, including fail-closed missing-fence semantics and blocked version-0 bootstrap semantics.
- O308-01 Option A: preserve the current Python timestamp acceptance contract; do not introduce stricter chronological checks without a separate contract change.
- O308-02 Option A: separate schema_migrations metadata table with migration_key, checksum, applied_at and schema_version; unique migration key and immutable successful receipt.
- O310-01..05: approved migration identity/checksum/versioning decisions as recorded in G311.
- O314-01..07: approved physical SQLite enforcement decisions as recorded in G315.

These approvals do not supersede the separate scope boundaries in G317–G319. In particular, they do not authorize database access, migration execution, runner implementation, tests, compilation, Actions, runtime changes or deployment.

If a future review discovers a concrete contradiction with an approved decision, document the evidence and request a narrowly scoped owner decision; do not silently rewrite the approved contract.

## 7. Dependency map and gate ordering

The safe dependency order is:

1. **Documentation baseline:** G306/G309/G317/G318/G319/G320 are available for review.
2. **Target authorization and acquisition:** owner identifies and separately authorizes an exact offline target and acquisition procedure.
3. **Offline-copy evidence:** provenance, writer exclusion, consistent backup, sidecar handling, isolation and integrity manifest pass G318 gate A.
4. **Read-only inspection authorization:** owner separately approves exact working copy, tool/version, query allowlist and aggregate disclosure policy.
5. **Read-only inspection:** G318/G319 gates B and C run within scope; G304 can be updated only from actual evidence.
6. **Findings acceptance:** owner reviews the aggregate-only report and unresolved exceptions; inspection completion is not migration approval.
7. **Migration artifact approval:** exact G317 bytes/checksum, migration identity and compatibility are reviewed and separately approved.
8. **Implementation approvals:** runner, adapter, bootstrap, tests and runtime integration are separately authorized and implemented.
9. **Isolated validation:** tests and migration/restore rehearsal run only on a separately approved isolated target.
10. **Target-specific execution:** a separate approval names exact target, backup, operator, timing, recovery procedure and execution action.
11. **Production readiness/deployment:** separate explicit authorization after all prior evidence and gates pass.

No later step may be treated as automatically approved because an earlier step passed.

## 8. Current blocker classification

| Work item | Status | Reason |
|---|---|---|
| Documentation/static review | ALLOWED within existing scope | Does not access databases or change runtime |
| G304 actual database validation | BLOCKED | No safe offline copy and no inspection authorization |
| G317 SQL execution/SQLite validation | BLOCKED | No isolated validation approval or target |
| Migration runner implementation | NOT AUTHORIZED | Requires exact implementation approval |
| Adapter/repository/bootstrap implementation | NOT AUTHORIZED | Requires separate bounded approvals |
| Test authoring/execution and compilation | NOT AUTHORIZED | Separate approvals required |
| GitHub Actions | BLOCKED | Repository Actions quota restriction remains in force until reset; no Actions use in this generation |
| Infrlo/Neon/production access or changes | OUT OF SCOPE | No explicit target-specific authorization |
| Deployment, merge or PR workflow changes | OUT OF SCOPE | No explicit authorization |

Status terms are intentionally distinct:
- BLOCKED: a prerequisite/evidence/approval is missing.
- NOT AUTHORIZED: the action has not been granted permission.
- OUT OF SCOPE: the action is expressly excluded from this generation.
- ALLOWED: the action is within the existing documentation-only permission.

## 9. Risk controls

- Never use the live bot database, Infrlo or Neon as a substitute for an offline copy.
- Never infer target identity from users_data.db, a relative path, environment variable or fallback.
- Never copy only a SQLite main file when WAL/rollback journal state may matter.
- Never open the immutable original for exploratory work; use an isolated working copy.
- Never treat read-only mode alone as proof that a tool cannot mutate or recover a database.
- Never emit user IDs, Telegram IDs, charge references, financial answers, payloads or chat contents.
- Never infer owners from admin_id, free text, payloads or ambiguous references.
- Never silently omit invalid owners or automatically unblock a fence.
- Never treat a successful read-only inspection as permission to migrate.
- Never edit an approved/applied migration in place or rewrite immutable migration receipts.
- Never use GitHub Actions before the known quota restriction is cleared and the owner separately authorizes their use.
- Never change production, Infrlo, Neon configuration, deploy, restart, merge or change PR workflow without separate explicit approval.

## 10. Next safe step

The next safe step is G321, a documentation-only traceability review that maps each unresolved G320 register item to the exact governing document/section and identifies which items can be closed by an owner decision versus which require external operational evidence.

G321 must not execute queries, acquire files, alter G317, create executable SQL, author tests or implement runtime components. If no additional traceability value is found, record that conclusion and stop rather than creating documentation without a concrete purpose.

## 11. Non-actions

For G320:
- no database file was located, copied, opened, mounted, attached or inspected;
- no SQLite/PostgreSQL command, SQL, PRAGMA, integrity check or data query was run;
- no user or payment data was accessed;
- no source code, tests, SQL, schema or runtime files were changed;
- no tests, compilation or GitHub Actions were run;
- no Telegram/provider call, billing operation, deployment, merge or PR workflow change was performed.
