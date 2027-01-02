# G319 — G318 inspection acceptance checklist and report contract

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only consistency review; no database access, file handling, SQL or runtime operations.

## 1. Purpose

G319 turns the G318 offline-copy/read-only-inspection protocol into two reviewable documentation contracts:

1. a gate-by-gate acceptance checklist for a future, separately authorized inspection;
2. a minimal aggregate-only report structure for recording its results.

G319 cross-checks the scope and evidence requirements against G306 (AuthorizationFence bootstrap source matrix) and G309 (migration runner and readiness design). It does not replace those documents, create executable queries, or authorize an inspection.

## 2. Current state and authority

- G318 is the governing procedure for safe offline-copy provenance, isolation, read-only opening, bounded inspection and stop conditions.
- G306 defines the source-declared candidate population: 24 direct-user tables, plus the related AI reconciliation table whose owner is resolved through ai_requests.request_id.
- G309 keeps acquisition/inspection, migration authoring, runner implementation, isolated tests, runtime integration and target-specific execution as independent approval gates.
- No safe offline SQLite copy is evidenced as available.
- G304 remains BLOCKED.
- The G317 SQL artifact remains unexecuted and unvalidated by SQLite.

G319 authorizes documentation only. It does not authorize locating, acquiring, copying, opening or inspecting a database; running SQL/SQLite/PRAGMA; implementing queries or migration code; authoring or running tests; compiling; accessing Infrlo, Neon, PostgreSQL, production or Telegram/provider APIs; changing configuration; using GitHub Actions; deploying, merging or changing PR workflow.

## 3. Acceptance checklist — gate A: authorization and target identity

A future inspection may not begin unless every item is evidenced and the owner has separately approved the exact inspection scope.

| ID | Required evidence | Pass condition | Failure disposition |
|---|---|---|---|
| A1 | Owner approval | Names exact offline target, source/provenance, operator, output location, read-only tool and allowed checks | BLOCK; do not acquire/open |
| A2 | Target classification | Offline, isolated, non-production; not used by an application or worker | BLOCK |
| A3 | Provenance | Source environment class, owner, capture method, operator and timestamp/timezone recorded | BLOCK |
| A4 | Writer exclusion | Evidence all possible writers were stopped or excluded for capture | BLOCK |
| A5 | Backup consistency | SQLite-aware capture method and journal/sidecar treatment documented | BLOCK |
| A6 | Chain of custody | Immutable original and separate working copy identified; transfers recorded | BLOCK |
| A7 | Integrity manifest | File sizes and SHA-256 digests recorded; working copy matches approved manifest | BLOCK |
| A8 | Data handling | Restricted location, access, retention and deletion owner defined | BLOCK |
| A9 | Disclosure policy | Aggregate disclosure threshold approved; no small-cell or reconstructive output | BLOCK |
| A10 | Query allowlist | Exact read-only checks and aggregate outputs enumerated and approved | BLOCK |

A path name such as users_data.db, a repository default, environment variable or an available service connection is not target authorization.

## 4. Acceptance checklist — gate B: read-only opening and inspection safety

| ID | Required evidence | Pass condition | Failure disposition |
|---|---|---|---|
| B1 | Target preflight | Opaque target identifier and manifest match the approved scope | STOP |
| B2 | Working-copy integrity | Recomputed digest matches the manifest | STOP |
| B3 | Isolation | No application process, worker or writer can access the working copy | STOP |
| B4 | Read-only mode | Tool uses an explicitly read-only open mode and, where practical, OS-level read-only permissions | STOP if not guaranteed |
| B5 | No implicit creation | Missing target cannot be created or redirected to a fallback database | STOP |
| B6 | No mutation behavior | Initialization, migration, repair, recovery, checkpoint, extension loading and write-capable actions are disabled/not invoked | STOP |
| B7 | Tool identity | Exact SQLite tool/library version and invocation configuration recorded | STOP if unknown |
| B8 | Bounded checks | Only the owner-approved query/check allowlist is used | STOP on scope expansion |
| B9 | No data export | Row-level identifiers, payloads and financial/payment data remain inside the restricted inspection environment | STOP |
| B10 | No mutation evidence | Before/after file identity and approved integrity evidence show no unexpected mutation | STOP on discrepancy |

Read-only mode is a required safeguard, not a substitute for tool-behavior review or process isolation. If the selected tool cannot provide the required guarantees, the file must not be opened with it.

## 5. Acceptance checklist — gate C: schema and bootstrap reconciliation

This gate must be evaluated against the actual schema observed in the approved offline copy, not inferred from repository declarations or the G317 artifact.

### 5.1 Structural checks

- Record presence/absence and schema fingerprints for the 24 G306 direct-user source tables.
- Record the presence and relevant structure of ai_request_reconciliation_confirmations and ai_requests.
- Confirm required owner columns and join keys before computing aggregates.
- Inventory relevant indexes, triggers, foreign keys and constraints.
- Record unexpected tables/columns that could change ownership interpretation.
- Compare observed schema with the reviewed source declarations; classify differences explicitly.
- Treat missing, ambiguous or materially divergent structures as blockers, not as permission to skip a source.

### 5.2 Aggregate-only source metrics

The approved G306 aggregate plan may be represented in the report using these metrics, provided each query is separately included in the future allowlist:

- table present/absent and required-column status;
- total rows per source table;
- NULL owner count;
- non-positive owner count;
- out-of-supported-range owner count;
- distinct positive owner count;
- union distinct positive candidate count;
- per-table candidate contribution;
- candidates present only in retained commercial tables;
- candidates absent from diagnostic/profile tables;
- NULL/invalid payment recovery confirmation count;
- exact unique recovery-owner match count;
- unmatched and ambiguous recovery-owner counts;
- AI reconciliation row count and request-owner join coverage.

No identifier, charge key, raw value, payload, answer, message or row sample may appear in the report.

### 5.3 Ownership and fence semantics

The report must preserve these G306/O300 semantics:

- Only distinct positive integer user_id values from the 24 direct-user tables enter the candidate set.
- ai_request_reconciliation_confirmations contributes no independent candidate; its owner relation is resolved only through request_id to ai_requests.request_id.
- admin_id is an operator identity and must never be treated as the account owner.
- A NULL legacy payment recovery owner may be resolved only by the already specified exact unique provider-charge-to-payment-ledger match. Zero or multiple matches remain quarantined and counted; no owner is guessed.
- Invalid, missing, malformed or out-of-range owner values are not coerced or silently omitted.
- New AuthorizationFence rows, if a later separately approved migration ever creates them, begin at version 0, blocked, reason NULL.
- Existing fence rows are not overwritten or unblocked.
- Missing fence is not authorization; consent history is not permission to auto-unblock.

G319 does not authorize fence creation, data repair, normalization, bootstrap DML or any other write.

## 6. Gate D: inspection completion criteria

A future inspection may be marked COMPLETE only when all of the following are true:

1. Gates A, B and C passed within the exact approved scope.
2. All approved structural and aggregate checks completed, or every omitted check is explicitly identified as not run and causes the affected gate to remain BLOCKED.
3. No unexplained schema, integrity, ownership, journal, file-identity or tool-behavior discrepancy remains.
4. Every invalid or unresolved owner category is counted and classified without exposing row-level values.
5. The report contains only approved aggregate disclosures.
6. Read-only behavior and absence of unexpected file mutation are supported by recorded evidence.
7. The report states that no migration was applied and no database rows or schema objects were changed.

COMPLETE means only that the bounded read-only inspection was completed. It does not mean the database is migration-ready, that the G317 SQL is valid, or that migration execution is approved.

## 7. Required report contract

The future inspection report must contain the following sections and no raw data appendix.

### 7.1 Header

- report identifier;
- opaque target identifier;
- approval reference and exact scope;
- provenance-manifest reference;
- inspection operator;
- inspection timestamp/timezone;
- tool/library name and version.

### 7.2 Evidence summary

- source and working-copy byte sizes;
- source/copy SHA-256 verification status;
- backup method and journal/sidecar capture summary;
- isolation and writer-exclusion evidence references;
- read-only invocation configuration;
- before/after mutation-evidence status.

### 7.3 Schema summary

- observed schema fingerprint;
- comparison baseline and result;
- expected source tables present/absent;
- required-column status;
- unexpected structural objects or differences;
- integrity and foreign-key check status, only for checks explicitly approved and run.

### 7.4 Aggregate reconciliation

- the approved G306 aggregate metrics;
- per-metric status: PASS, FAIL, BLOCKED, NOT RUN or NOT APPLICABLE;
- disclosure-safe counts only;
- explicit suppression of small cells according to the owner-approved threshold;
- no IDs, raw keys, financial answers, payment payloads, charge references or chat contents.

### 7.5 Exceptions and conclusion

- each exception category and aggregate count;
- stop conditions encountered;
- unknowns and limitations;
- gate A/B/C/D status;
- overall result: BLOCKED, STOPPED, COMPLETE or COMPLETE WITH BLOCKERS;
- explicit statement that no migration or data mutation was performed;
- next approval required, if any.

## 8. Report status vocabulary

| Status | Meaning |
|---|---|
| BLOCKED | A required prerequisite or approval is absent; the relevant activity has not begun |
| STOPPED | Inspection began within scope but a stop condition was encountered; no further checks proceed |
| NOT RUN | A check was not performed; it must not be represented as passing |
| FAIL | An executed, approved check produced a negative result |
| PASS | An executed, approved check met its stated acceptance condition |
| COMPLETE | All approved gates passed and the bounded report is complete |
| COMPLETE WITH BLOCKERS | Inspection was completed, but findings prevent migration-readiness acceptance |

Do not use READY, MIGRATION-READY or APPROVED-TO-APPLY as an inspection status. Those are separate decisions.

## 9. Cross-document consistency findings

### 9.1 G318 alignment

G319 operationalizes G318's provenance, sidecar, immutable-original/working-copy, read-only opening, bounded checks, aggregate-only output and stop-condition requirements. It does not relax any G318 restriction.

### 9.2 G306 alignment

G319 preserves the 24 direct-user-table candidate union, the separate AI reconciliation owner join, invalid-owner blockers, exact unique recovery-owner matching and fail-closed fence semantics. It adds a report presentation contract only; it does not change candidate rules.

### 9.3 G309 alignment

G319 preserves G309's separation between inspection, migration authoring, runner implementation, testing, runtime integration and target execution. Inspection completion is evidence for a later review, not permission to apply the migration. G309's migration preflight, apply, postcondition and readiness contracts remain independent.

### 9.4 Open reporting decision

The aggregate disclosure threshold for suppressing small cells is not specified in G306, G318 or G309. G319 deliberately does not invent a numeric threshold. The owner must approve a threshold before any report containing aggregate user/payment-derived metrics is produced outside the restricted inspection environment.

## 10. Stop and escalation rules

Stop and retain only restricted evidence if:
- any required approval, provenance or target identity is missing;
- writer exclusion or SQLite-consistent capture cannot be demonstrated;
- hash, file identity or journal/sidecar evidence conflicts;
- read-only behavior cannot be guaranteed;
- any unexpected write, file mutation, recovery or lock contention occurs;
- schema or owner relationships differ materially from reviewed declarations;
- invalid or ambiguous owners cannot be classified under G306;
- output could expose or reconstruct an individual account or payment record;
- a requested action exceeds the approved query allowlist.

Do not repair, normalize, guess, coerce, omit silently, unblock, retry with broader permissions or switch to a live database. Obtain a new, explicit owner approval before changing the scope.

## 11. Current disposition and next safe step

- G304 remains BLOCKED: no safe offline SQLite copy is evidenced as available.
- No acquisition, copying, opening or inspection is authorized by G319.
- G317 remains an authored but unexecuted SQL artifact; its checksum establishes byte identity only.
- Production, Infrlo, Neon and the live bot remain outside scope.
- Continue documentation/static review only.

Next safe step: G320, a documentation-only gap register that consolidates unresolved prerequisites and distinguishes owner decisions from operational evidence and implementation approvals. Do not prepare executable SQL or begin database acquisition as part of that step.

## 12. Non-actions

For G319:
- no database file was located, copied, opened, mounted, attached or inspected;
- no SQLite command, SQL, PRAGMA, integrity check or data query was run;
- no user or payment data was accessed;
- no source code, tests, SQL, schema or runtime files were changed;
- no tests, compilation or GitHub Actions were run;
- no Telegram/provider call, billing operation, deployment, merge or PR workflow change was performed.
