# G312 — WP-A2 cross-document consistency and gap audit

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only cross-document consistency audit
Status: design consistency reviewed; DDL and implementation remain blocked/unapproved

## 1. Purpose and review boundary

G312 checks the currently available WP-A2 design and decision records for internal consistency after approval of O300-01..08, O308-01..02 and O310-01..05.

Reviewed artifacts:
- G301 — SQLite-first logical schema specification;
- G302 — migration boundary and AuthorizationFence bootstrap inventory;
- G305 — whole-repository persistence census;
- G306 — AuthorizationFence bootstrap source matrix;
- G307 — model/schema round-trip audit;
- G308 — approved timestamp and migration-metadata decisions;
- G309 — migration runner, ledger and read-only readiness design;
- G310 — migration identity/checksum/versioning owner decision packet;
- G311 — approval record for O310-01..05.

G304 remains a blocked offline-database inspection gate, not a completed source artifact or a substitute for static design review. No live database or production source was used. This audit does not claim to establish actual database contents, target schema, row counts, WAL state, backup integrity or runtime behavior.

This document is not SQL, DDL, a migration artifact, a runner specification ready for execution, or implementation authorization.

## 2. Executive result

The reviewed documents are mutually consistent on the principal architecture:

1. The O300 domain model consists of exactly five domain tables.
2. schema_migrations is separate platform migration bookkeeping, not a sixth O300 domain table.
3. The current Python timestamp acceptance contract is preserved; chronological timestamp CHECK constraints remain deferred.
4. Migration identity, exact-byte checksum, monotonic schema versioning and fail-closed history handling are now owner-approved through O310-01..05.
5. The migration runner is separate from application startup; application readiness is read-only.
6. AuthorizationFence bootstrap creates only blocked version-zero fences and never restores dispatch permission.
7. The 24-table population is a source-derived candidate set, not proof of actual target completeness.
8. G304 remains BLOCKED until a safe offline SQLite copy and separate read-only inspection authorization exist.

No direct contradiction was found between the approved O308 and O310 decisions and the G301/G302/G306/G309 design direction. Several details remain intentionally unresolved and must be closed before an exact migration artifact or DDL can be approved.

## 3. Cross-document consistency findings

### C-01 — five domain tables versus platform migration ledger: CONSISTENT

G301 defines exactly five O300 domain tables:
- external_operations;
- external_operation_identity_aliases;
- external_operation_audit_events;
- external_operation_notifications;
- user_authorization_fences.

G308 O308-02 selects a separate schema_migrations metadata table. G309 preserves that separation. G311 explicitly records that schema_migrations is not a sixth O300 domain table.

Disposition: no change required. Any future DDL packet must keep platform migration metadata visibly separate from the five domain tables.

### C-02 — timestamp representation and chronology: CONSISTENT

G301 requires canonical UTC timestamp representation and records the two distinct ExternalOperation creation timestamps independently: record.created_at and envelope.created_at.

G307 identified that chronological checks for updated_at, completed_at and delivered_at would reject values accepted by current Python models. G308 O308-01 approved preserving the current model contract and deferring those chronology constraints. G309 and G311 carry that decision forward.

Disposition:
- preserve canonical UTC format/type validation;
- do not add updated_at >= created_at, completed_at >= created_at or delivered_at >= created_at constraints under the current approval;
- do not collapse record.created_at and envelope.created_at;
- any stricter chronology rule requires a separate model/adapter contract decision before DDL changes.

### C-03 — schema_migrations logical shape and O310 refinements: CONSISTENT

G308 O308-02 approves a dedicated schema_migrations table with migration_key, checksum, applied_at and schema_version, unique migration_key and immutable successful receipts.

G309 defines the runner/readiness lifecycle around that logical shape while leaving exact DDL open.

G310 and G311 refine the previously open normative details:
- migration_key uses YYYYMMDD_NNN_short_slug, never reused;
- checksum is SHA-256 over exact immutable artifact bytes, UTF-8 without BOM and LF line endings, with no runtime normalization;
- initial packaging is one immutable migration payload file per migration; multi-file packages are deferred;
- schema_version is a continuous monotonic resulting-version chain from 0, each migration advancing exactly one version;
- history conflicts fail closed and successful receipts are not rewritten or deleted.

Disposition: G310/G311 supersede the corresponding proposals in G309 where they are more specific. G309's general stable-key and exact-artifact-checksum direction remains compatible. Future DDL and runner design must use the exact O310 rules, not reintroduce alternative checksum normalization or version semantics.

### C-04 — first migration atomicity: CONSISTENT, BACKEND EVIDENCE REQUIRED

G310/G311 O310-04 selects a first migration that creates schema_migrations, the five O300 domain tables, required indexes/constraints, separately approved bootstrap steps and the immutable 0→1 receipt in one transaction, but only where the complete DDL/DML set is proven transactionally atomic.

G309 already requires backend-specific atomicity evidence and a separately reviewed recovery protocol if atomicity cannot be guaranteed.

Disposition:
- the 0→1 transition is the first resulting schema version;
- no partial success receipt is allowed;
- do not infer SQLite and PostgreSQL DDL atomicity equivalence;
- if the exact backend operation set is not atomic, stop and prepare a separate recovery design and owner approval before execution.

The approval is conditional design direction, not evidence that either backend currently satisfies the condition.

### C-05 — migration artifact bytes and bootstrap contents: COMPATIBLE, PACKAGING MUST BE EXPLICIT

O310-02 limits the initial migration to one immutable payload file and hashes its exact bytes. O310-04 allows the first migration to include separately approved bootstrap steps in the same transaction. G302/G306/G309 require bootstrap behavior and its preconditions to be explicitly reviewed.

These requirements can coexist if every executable schema/bootstrap instruction that affects the migration is contained in the one approved, hashed payload. External scripts, generated SQL, hidden startup hooks or mutable sidecar files must not influence the migration result.

Disposition: the future artifact specification must state exactly what constitutes the single payload file and ensure that the checksum covers all executable migration behavior. A multi-file implementation requires a separately approved manifest/packaging contract; it is not covered by O310 approval.

### C-06 — bootstrap population and fail-closed fence state: CONSISTENT, TARGET FACTS UNKNOWN

G302/G305/G306 define the candidate population as distinct positive user_id values across 24 source-declared tables. They preserve historical/closed users represented only by retained payment and commercial records.

The approved bootstrap state is:
- authorization_version = 0;
- dispatch_blocked = 1;
- reason = NULL.

Existing fences are not overwritten or unblocked. Old consent/acceptance records do not authorize restoration. Invalid IDs and unresolved recovery-owner mappings are quarantined/reported, not guessed. A legacy NULL payment_recovery_confirmations.user_id may be resolved only through an exact unique charge_id match to payments.charge_id; otherwise it remains unresolved.

G306/G309 also require aggregate-only reconciliation and no raw user IDs in logs or reports.

Disposition: consistent. The 24-table union remains a source-derived candidate, not an actual target population proof. Actual target table presence, schema variants, full scans, row counts, NULL/invalid IDs, existing fences and backup/WAL facts remain UNKNOWN until G304 can be performed against an approved offline copy.

### C-07 — migration runner versus startup/readiness: CONSISTENT

G302/G305 identify legacy startup initializers that create/alter legacy tables. G301 prohibits adding the five O300 tables and their bootstrap to routine startup. G309 separates:
- manually invoked migration runner for approved writes;
- read-only readiness check for application startup.

Readiness must not create/alter tables, backfill fences, repair rows, mutate migration history or choose/fallback to another database target. Missing or unsupported schema means not-ready and protected operations fail closed.

Disposition: consistent. No migration runner or readiness runtime implementation is authorized by these documents.

### C-08 — fail-closed migration history: CONSISTENT

O310-05 requires hard conflict on changed checksum for an existing key, unknown key/checksum, duplicate/skipped/regressing version transitions or missing receipt. Automatic history repair, rewrite or deletion is prohibited. G309's immutable receipt and recovery rules align with this.

Disposition: consistent. Any future operator repair mechanism requires a separate design and approval; it must not be silently added to the initial runner.

## 4. Remaining design gaps before exact DDL review

The following are not contradictions. They are details not yet specified sufficiently for an exact migration artifact:

1. **schema_migrations physical definition:** exact SQL types, nullability, primary key, checksum encoding/length, timestamp constraints and any indexes.
2. **Artifact payload contract:** exact file format and rule for embedding all executable DDL/bootstrap behavior in one immutable payload; the file format itself is not selected by O310.
3. **Migration-key validation:** exact slug length/character limits and validation rules beyond the approved logical YYYYMMDD_NNN_short_slug form.
4. **Ledger integrity checks:** exact validation of contiguous from/to transitions, uniqueness of a transition, receipt-to-artifact matching and supported current version.
5. **Migration lock:** exact cross-process lock mechanism, lock ownership/loss behavior and proof against concurrent runners.
6. **SQLite target/backup facts:** exact offline file identity, schema, WAL state, safe backup procedure and restore verification.
7. **Bootstrap target reconciliation:** actual 24-table presence/variants, exhaustive scans, aggregate counts and legacy owner anomalies.
8. **Backend atomicity:** exact SQLite DDL/DML atomicity evidence for the full first migration; PostgreSQL requires independent evidence and design.
9. **Readiness fingerprint:** exact canonical schema fingerprint method and supported-version allowlist.
10. **Operational recovery:** uncertain commit inspection procedure and backend-specific recovery protocol if transaction atomicity is not proven.
11. **Separate unresolved operational/legal gates:** retention/hold/deletion, HMAC key ownership/rotation, RPO/RTO, backup region and isolated PostgreSQL concurrency evidence.

These items must be specified and reviewed before the exact artifact is submitted for owner approval. Their absence does not authorize an implementation guess.

## 5. G304 and evidence status

G304 remains BLOCKED because no safe offline SQLite copy is available. The following must not be inferred:
- actual database path or file identity;
- actual schema version or column variants;
- presence/absence of any of the 24 source tables;
- candidate user count or invalid-ID count;
- NULL/orphan/ambiguous recovery-owner count;
- existing fence rows or their validity;
- WAL state, backup integrity or restore capability.

The live production database, Infrlo production environment and Neon production branch are not substitutes. No database access is performed by G312.

## 6. Owner decisions

No new owner decision is required to resolve the consistency findings in this audit. O308-01/02 and O310-01..05 are carried forward as approved.

The unresolved physical DDL and operational details should be presented in a separate bounded design/decision packet. Approval of this audit does not authorize those details to be implemented.

## 7. Recommended next documentation-only sequence

1. Prepare G313: an exact logical-to-physical DDL decision matrix for schema_migrations and the five O300 tables, without writing executable SQL.
2. Mark each field/constraint as directly fixed by approved O300/O308/O310 decisions, inherited from current model contracts, or still requiring an owner choice.
3. Prepare a separate migration-payload and atomicity evidence checklist, including the one-file checksum boundary and backend-specific transaction proof.
4. Keep G304 blocked until an offline SQLite copy and separate read-only inspection approval are available.
5. Only after these design documents are reviewed, request separate approval for exact DDL/migration artifact authoring. Execution, tests, compilation, adapters, runtime wiring, environment access and production remain separate approvals.

## 8. Permissions and non-actions

G312 is documentation-only. It does not authorize:
- SQL/DDL or migration payload authoring/execution;
- tests or test edits, compilation or GitHub Actions;
- SQLite/PostgreSQL/Neon/Infrlo/production access;
- adapter, repository, capability or runner implementation;
- runtime wiring or startup changes;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

No database was opened, no SQL was executed, no source or test files were changed, and no tests, compilation, Actions, runtime or production operation was performed.
