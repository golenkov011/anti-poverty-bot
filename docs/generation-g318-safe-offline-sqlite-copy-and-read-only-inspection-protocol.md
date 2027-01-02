# G318 — safe offline SQLite copy and read-only inspection protocol

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only protocol; no database access or file handling.

## 1. Purpose and current status

G318 defines the evidence and safety gates required before a future read-only inspection of an offline SQLite target can begin. It follows the source-only persistence census (G305), AuthorizationFence bootstrap matrix (G306), migration/readiness design (G309), and the bounded DDL authoring record (G317).

Current status:
- No safe offline SQLite copy is available in the evidence reviewed for this generation.
- G304 remains BLOCKED.
- The authored migration artifact and checksum manifest have not been executed or validated by SQLite.
- No target database path, schema version, journal mode, WAL state, row population, or existing fence state is known.
- The live Infrlo/production database, Neon, and any shared/live service are not substitutes for the missing offline copy.

This document is a protocol, not an instruction to perform acquisition or inspection now.

## 2. Scope and permission boundary

G318 authorizes documentation only. It does not authorize:
- locating, downloading, exporting, copying, opening, attaching, mounting or inspecting any database file;
- accessing Infrlo, Neon, PostgreSQL, a production service, the live Telegram bot or any connected runtime;
- stopping/restarting workers, disabling writers, changing environment variables or changing service configuration;
- running SQLite, SQL, PRAGMA, integrity checks, schema queries, counts, scripts or migration tools;
- applying the G317 migration, creating a migration runner, changing source/tests/schema, compiling or running tests;
- GitHub Actions, deployment, merge or PR workflow changes.

Any future acquisition, read-only inspection, SQL execution, migration implementation, isolated testing and environment-specific execution requires its own explicit owner approval with a named target and bounded action scope. Approval to inspect does not imply approval to write.

## 3. Permitted target class for a future inspection

A future target must be an offline, isolated SQLite file supplied or prepared specifically for this review. It must not be:
- a live production database;
- a file opened by a running bot or worker;
- a shared development database with active writers;
- a Neon/PostgreSQL database;
- an arbitrary backup with unknown origin or incomplete journal files.

Preferred source order:
1. An owner-provided offline SQLite backup whose origin and capture method are documented.
2. A newly produced offline backup, but only after separate approval of the exact source, capture operation, and responsible operator.
3. If neither exists, stop. Do not substitute a live service or infer the target from repository defaults.

A path such as `users_data.db` is not proof of target identity. Relative paths, environment defaults and similarly named files must never be treated as authorization to open a target.

## 4. Acquisition prerequisites (future gate; not performed)

Before any acquisition is approved, record the following without exposing credentials or user data:

| Required evidence | Acceptance requirement |
|---|---|
| Owner authorization | Explicit approval names the source system, exact database/file, acquisition operator, output location, and permitted operation |
| Target classification | Confirmed offline/non-production copy; no shared runtime use |
| Source provenance | Origin, environment class, owner, capture date/time with timezone, and responsible operator recorded |
| Writer quiescence | All processes capable of writing to the source are stopped or independently excluded for the capture interval |
| SQLite journal mode | Known from a trusted capture record or determined only under a separately approved inspection scope |
| WAL/sidecar handling | Capture method is SQLite-consistent; no assumption that copying only the main .db file is sufficient |
| Backup method | SQLite-aware backup mechanism documented; raw file copy during active WAL writes is not accepted as a consistent backup |
| Output isolation | Copy stored in a restricted, non-synchronizing location, not a public repository or shared folder |
| Integrity evidence | Source/copy byte size and cryptographic hashes recorded; no raw database content included in the report |
| Retention | Copy access, retention period, deletion owner and handling of sensitive financial/payment data defined before acquisition |

If any required item is unknown, inconsistent or cannot be evidenced, acquisition must stop.

## 5. SQLite consistency and sidecar rules

SQLite may use a rollback journal or a write-ahead log (WAL). A database file may therefore have associated journal/sidecar state at capture time.

The future acquisition operator must:
- establish that all writers are quiescent before taking the backup;
- use a SQLite-aware, documented consistent-backup procedure;
- record whether the source was in WAL or rollback-journal mode, if known;
- account for any `-wal`, `-shm` or rollback-journal files according to the selected SQLite backup procedure;
- avoid treating an ordinary filesystem copy of only the main database file as a valid backup when WAL/journal state may be relevant;
- preserve an immutable original capture and conduct inspection only on a separate working copy;
- record exact SQLite tool/library version and backup procedure used, if those are part of the approved acquisition.

Do not manually delete, rename, checkpoint, recover, or merge journal/sidecar files as an improvised cleanup step. Any such action changes evidence and requires a separately reviewed procedure.

A cleanly closed, quiescent database may permit a simpler capture, but that conclusion must be supported by evidence; it must not be assumed.

## 6. Chain of custody and integrity manifest

For each approved offline copy, create a restricted manifest containing only operational metadata:

- opaque target identifier (not a user identifier);
- source environment class and provenance reference;
- capture method and operator;
- capture timestamp and timezone;
- source and copy file names, byte sizes and SHA-256 digests;
- list of sidecar files captured or confirmation that the selected SQLite-aware backup procedure produced a self-contained database;
- SQLite version/tool used for backup, if applicable;
- immutable-original location and working-copy location, both access-controlled;
- every transfer or transformation between source and working copy;
- approval reference and approved scope.

Do not place database bytes, user IDs, Telegram IDs, financial answers, payment references, credentials, connection strings or row samples in GitHub, generation documents, logs or chat.

A hash establishes byte identity, not database consistency, authenticity, completeness or safety. Those require separate provenance and backup-method evidence.

## 7. Working-copy isolation and read-only opening

Inspection, if later authorized, must use a separate working copy. The immutable original capture is not opened for exploratory work.

Before opening the working copy:
1. Verify the approved target identifier and manifest.
2. Recompute the working-copy hash and compare it with the manifest.
3. Confirm the working copy is isolated from all application processes and background workers.
4. Ensure no configured application path, environment variable or fallback can redirect the inspection to another database.
5. Use SQLite read-only URI/open mode (for example, a URI with `mode=ro`) and an OS-level read-only file permission where practical.
6. Disable any tooling behavior that may create a missing database, initialize schema, run migrations, recover/repair, checkpoint WAL or write metadata.
7. Do not attach the file to the running bot or use application startup initialization as an inspection mechanism.
8. Record the exact tool/library version and read-only invocation configuration.

Read-only connection mode is a necessary guard, not by itself proof of zero writes. The inspection must also avoid write-capable pragmas, recovery actions, temporary schema changes, extension loading and application initialization.

If the selected inspection tool cannot guarantee the intended read-only behavior, do not open the file with that tool.

## 8. Bounded inspection sequence (future, separately approved)

The inspection approval must enumerate the exact allowed read-only checks. The recommended sequence is:

### 8.1 Identity and file-level preflight
- Verify the working-copy hash against the approved manifest.
- Verify that the file is a readable SQLite database without attempting repair.
- Record the SQLite library version and the database header/user-version metadata only if explicitly included in the approved query list.
- Stop on malformed, encrypted, truncated, changing or otherwise unexpected file state.

### 8.2 Structural inventory
- Enumerate schema object names and object types only.
- Read table and column definitions needed to compare against the repository's source-declared schema.
- Inventory indexes, triggers, foreign keys and relevant table constraints.
- Record the actual schema fingerprint using a separately reviewed, deterministic method.
- Do not infer the schema from the G317 artifact or repository source alone.

### 8.3 Integrity and relationship checks
- Run only the explicitly approved read-only integrity and foreign-key checks.
- Do not invoke repair, recovery, vacuum, checkpoint, migration or schema mutation commands.
- Any integrity error, unexpected constraint state or ambiguous result is a hard stop.

### 8.4 Aggregate-only data reconciliation
- Use only the approved G306 source-to-bootstrap candidate rules and the exact target schema actually observed.
- Compute aggregate counts needed to assess distinct positive user_id candidates, invalid/missing owners, nullable legacy recovery owners, duplicate/conflicting fence rows and coverage.
- Keep all row-level identifiers and values inside the restricted inspection environment; do not print, export or attach them to reports.
- Emit only approved aggregate counts and pass/fail statuses.
- Do not insert, update, delete, normalize, backfill, unblock or otherwise change any row.

The precise query list and aggregate output schema must be reviewed and approved before any inspection begins. G318 does not supply executable SQL.

## 9. Stop conditions

Stop immediately, preserve the working copy and report only a non-sensitive stop reason if any of the following occurs:
- source provenance or owner authorization is missing;
- source may be live, shared or subject to active writers;
- WAL/rollback-journal capture completeness is uncertain;
- source and working-copy hashes do not match the manifest;
- file identity differs from the approved target;
- opening would create a file or require write/recovery behavior;
- SQLite reports corruption, malformed content or unexpected recovery requirements;
- schema differs materially from the reviewed source declarations;
- required tables/columns are missing or unexpected tables/columns affect ownership interpretation;
- user_id values are NULL, non-integer, zero, negative, out of range or otherwise malformed beyond the approved reconciliation rule;
- recovery-confirmation ownership is ambiguous or cannot be uniquely resolved under the already approved rule;
- existing AuthorizationFence rows conflict with the approved logical contract;
- any unexpected write, lock contention, file mutation or tool behavior is observed;
- the aggregate output would expose or permit reconstruction of individual user/payment records.

No automatic repair, normalization, guessed ownership, silent omission or automatic unblocking is permitted.

## 10. Required inspection report

A future report should contain only:
1. opaque target identifier and provenance-manifest reference;
2. source/copy hash verification status;
3. SQLite version and journal/capture facts that were approved for disclosure;
4. schema fingerprint and structural comparison result;
5. integrity-check status;
6. aggregate-only bootstrap candidate and exception counts;
7. explicit unknowns and limitations;
8. stop/pass status for each approved gate;
9. confirmation that the inspection used read-only access and made no database changes, supported by the inspection procedure/evidence.

Do not report raw user IDs, Telegram IDs, financial answers, payment payloads, charge IDs, chat contents, credentials or connection strings. Avoid small-cell detail that could identify a person through inference; aggregate disclosure thresholds must be set by the owner before inspection.

## 11. Separation from migration approval

Passing a read-only inspection does not authorize a migration.

The following remain independent gates:
- target acquisition and read-only inspection approval;
- acceptance of the inspection findings and target compatibility;
- final migration artifact review and approval by exact checksum;
- migration runner implementation approval;
- isolated migration test authoring and execution approval;
- adapter/repository/runtime integration approval;
- target-specific execution approval;
- production/Neon/Infrlo configuration, deployment and operational approval.

The G317 artifact remains unexecuted and unvalidated by SQLite. Its SHA-256 manifest proves the exact authored bytes only; it is not evidence that the SQL parses or is safe to apply to a real target.

## 12. Current project decision and next safe step

Current decision:
- G304 remains BLOCKED because no safe offline SQLite copy is available.
- No acquisition or inspection is authorized by G318.
- Production, Infrlo and Neon remain outside scope.
- Continue documentation/static review only until the owner separately authorizes a named offline target and bounded read-only procedure.

Next safe step after G318 is a documentation-only review of the inspection acceptance checklist and report schema against G306/G309. If the owner later supplies an offline copy, do not open it automatically: first obtain explicit approval for that exact file, acquisition provenance, read-only tool and query list.

## 13. Non-actions

For G318:
- no database file was located, copied, opened, mounted, attached or inspected;
- no SQLite command, SQL, PRAGMA, integrity check or data query was run;
- no user or payment data was accessed;
- no source code, tests, SQL, schema or runtime files were changed;
- no tests, compilation or GitHub Actions were run;
- no Telegram/provider call, billing operation, deployment, merge or PR workflow change was performed.
