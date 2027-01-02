# G308 — Owner decisions: timestamp contract and migration metadata

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: both recommended design decisions approved; documentation only.

## 1. Context

G301 now stores both distinct ExternalOperation creation timestamps:
- `created_at` = `ExternalOperationRecord.created_at`;
- `envelope_created_at` = `ExternalOperationEnvelope.created_at`.

G307 found that the current Python models do not enforce chronological ordering between:
- record `updated_at` and record `created_at`;
- record `completed_at` and record `created_at`;
- notification `delivered_at` and notification `created_at`.

G301 currently lists these chronological CHECK constraints as unresolved proposals. Enforcing them only in SQL would reject some values accepted by the current Python domain model.

G302/G305 also found no dedicated migration runner or migration ledger in the reviewed runtime source. O300-07 requires an explicit reviewed migration artifact and read-only readiness gate, outside routine startup DDL.

No source, test, SQL, database or environment changes are authorized by this packet.

## 2. O308-01 — Chronological timestamp invariants

**Owner decision: Option A approved — preserve the current domain contract; do not enforce chronological ordering in DDL yet.**

Approved direction:
- keep canonical UTC timestamp type/format validation;
- do not add CHECK constraints for `updated_at >= created_at`, `completed_at >= created_at`, or `delivered_at >= created_at`;
- retain state/lease consistency checks;
- if stricter chronology is later desired, first approve a separate domain-model and adapter-validation change, then align tests and DDL.

Option B (making chronology normative and changing models, adapters, tests and DDL) was not selected.

Reason: the database must not silently impose stronger acceptance rules than the current typed model without a deliberate contract change. Option A preserves exact round-trip compatibility and avoids a hidden source/schema split.

## 3. O308-02 — Migration metadata mechanism

**Owner decision: Option A approved — a dedicated `schema_migrations` metadata table, separate from the five O300 domain tables.**

Approved design direction:
- one row per immutable migration key;
- columns: migration_key, checksum, applied_at, schema_version;
- unique migration_key;
- immutable applied receipt; no SQL body, credentials, user IDs or application payloads;
- runner verifies checksum and refuses altered/reused migration keys;
- this is infrastructure bookkeeping, not a sixth domain table.

Option B (`PRAGMA user_version` as the sole migration record) was not selected.

Reason: G300 calls for a versioned migration artifact and G302 calls for migration identity/checksum evidence. A small metadata table supports both and has a straightforward PostgreSQL analogue. Its exact DDL remains part of a separately approved migration artifact.

## 4. Owner approval record

On 2026-12-24 the owner explicitly approved both recommended options:
- O308-01 Option A;
- O308-02 Option A.

This closes the two owner design questions in G308. It does not close the G304 offline-database inspection gate, establish live database facts, or authorize implementation.

## 5. Scope and non-permissions

Approval means design direction only. It does not authorize:
- SQL/DDL or migration implementation;
- test authoring or execution, compilation or GitHub Actions;
- database/Neon/Infrlo access, reads or writes;
- creating or changing any environment;
- adapter/repository/capability implementation;
- runtime wiring, payment workflow changes, Telegram/provider calls;
- production, deployment, merge or PR workflow changes.

G304 remains blocked because no offline SQLite copy is available. The live production DB is not a substitute.

## 6. Current status

- O300-01..08: approved (logical five-table model only).
- O308-01 Option A: approved; chronology CHECK constraints deferred unless a separate domain-contract change is approved.
- O308-02 Option A: approved; dedicated `schema_migrations` metadata table selected as design direction.
- G301: updated for full model round-trip fields; timestamp chronology remains intentionally unenforced.
- G302/G305/G306: source-derived migration/bootstrap design; actual DB facts remain unknown.
- G307: conformance review completed.
- G304: blocked; no offline database copy.
- DDL/migration/adapter/tests/runtime: not authorized and not started.
