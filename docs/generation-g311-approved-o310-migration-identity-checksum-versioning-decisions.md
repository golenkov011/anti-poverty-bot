# G311 — approved O310 owner decisions: migration identity, checksum and schema versioning

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline: G310 blob 6cd6c7932a8acc4f78cecd9c087f3154c683a3f2
Owner response: “Утверждаю.”
Interpretation: approval of all five recommended Option A choices in G310 O310-01..O310-05.
Review type: decision record; documentation only.

## 1. Approval scope

The owner approved all recommended Option A choices in G310:

- O310-01 — stable readable migration_key.
- O310-02 — SHA-256 over exact immutable artifact bytes.
- O310-03 — monotonic resulting schema_version.
- O310-04 — first migration creates ledger, five O300 domain tables, separately approved bootstrap and receipt in one transaction where backend atomicity is established.
- O310-05 — fail closed on migration history conflicts; no automatic repair.

This approval closes the five design questions in G310 only. It does not authorize implementation, DDL, database access or execution.

## 2. Normative decisions

### O310-01 — migration_key: Option A approved

Use a stable, never-reused identifier in logical format:

    YYYYMMDD_NNN_short_slug

The date is first approval/publication date, not execution date. NNN is unique within the date. The slug is lowercase ASCII with underscores. A published key never changes. A corrected artifact receives a new key; keys are never recycled.

### O310-02 — checksum: Option A approved

Use SHA-256 over the exact immutable approved artifact bytes:
- UTF-8 without BOM;
- LF line endings;
- no runtime trimming, reformatting, whitespace normalization or line-ending conversion;
- migration_key and checksum receipt metadata are outside the hashed payload;
- any byte-level edit invalidates the prior approval.

Initial implementation is constrained to one immutable migration payload file per migration. Multi-file packages are deferred until a separate deterministic manifest/packaging contract is reviewed and approved.

### O310-03 — schema_version: Option A approved

Use a strict monotonic resulting-version chain:
- unmigrated target is logical version 0;
- each migration declares from_schema_version and to_schema_version;
- to_schema_version = from_schema_version + 1;
- the receipt stores the resulting to_schema_version;
- applied migrations form a continuous chain from 0;
- no two migration keys claim the same transition;
- corrections/hotfixes are new forward migrations;
- readiness accepts only an explicitly supported current version.

### O310-04 — first migration atomicity: Option A approved

The first migration is designed to create schema_migrations, the five O300 domain tables, required indexes/constraints, separately approved bootstrap steps and the immutable 0→1 receipt in one transaction, but only on a backend for which the exact DDL/DML set is proven transactionally atomic.

Backend-specific atomicity evidence is a prerequisite. If full atomicity cannot be guaranteed, a separate recovery protocol and owner approval are required before execution. No partial success receipt is permitted.

### O310-05 — history conflicts: Option A approved

Fail closed:
- same key, same checksum, exact valid receipt and matching schema state may be recognized as already applied;
- same key with a different checksum is a hard conflict;
- unknown key or unsupported checksum is a hard conflict;
- duplicate, skipped or regressing version transitions are hard conflicts;
- missing receipt for a schema transition means not ready;
- no automatic receipt rewrite, deletion, checksum replacement or history repair.

Any repair utility requires a separate future owner decision and approval.

## 3. Combined migration ledger contract

Together with approved O308-02, the selected logical ledger is a separate platform metadata table named schema_migrations with:
- migration_key;
- checksum;
- applied_at;
- schema_version;
- unique migration_key;
- immutable successful receipts.

The exact DDL, SQL types, constraints, checksum column encoding, indexes, SQLite/PostgreSQL mapping and runner code remain unapproved. This ledger is not a sixth O300 domain table.

Together with approved O308-01, no new chronological timestamp CHECK constraints are added to the O300 logical schema unless a separate Python model/adapter contract change is reviewed and approved.

## 4. Dependencies and blockers

- G304 remains BLOCKED: no offline SQLite copy is available.
- Actual target database schema, rows, user counts, legacy NULL recovery owners, WAL state, backup integrity and existing fence state remain UNKNOWN.
- G302/G306 source-derived 24-table bootstrap plan is not evidence of actual target data completeness.
- SQLite and PostgreSQL DDL/transaction atomicity are not assumed equivalent.
- Exact migration artifact, runner lock, backup/restore, RPO/RTO, legal retention, HMAC key lifecycle, PostgreSQL concurrency and runtime composition remain open.
- No production database or Neon branch may be used as a substitute for the unavailable offline copy.

## 5. Permission boundary

G311 is a documentation-only owner decision record. Approval of O310-01..05 does NOT authorize:
- SQL/DDL or migration artifact authoring/execution;
- migration runner implementation;
- test authoring/execution, compilation or GitHub Actions;
- SQLite/PostgreSQL/Neon/Infrlo/production access;
- adapter, repository or capability implementation;
- runtime wiring or startup changes;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

No database was accessed, no SQL was executed, no source code or tests were changed, and no compilation, Actions, runtime or production operation was performed.

## 6. Next safe step

Continue documentation/static analysis only. The next useful review is a cross-document consistency and gap audit of G301/G302/G306/G308/G309/G310/G311, then prepare a bounded exact-DDL design packet without writing SQL or migration code. G304 remains blocked until a safe offline SQLite copy exists and a separate read-only inspection is approved.
