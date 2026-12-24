# G310 — WP-A2 owner decisions: migration identity, checksum and schema versioning

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline: G309 commit 18956fd0b8995d9468b3b91a9b74e9db5f00a256
Review type: owner decision packet; recommendations only; no implementation authority.

## 1. Purpose

G309 defines the migration runner and read-only readiness lifecycle. O308-02 already selected a dedicated schema_migrations table with migration_key, checksum, applied_at and schema_version, unique migration_key and immutable successful receipts.

The following details are still normative gaps. This packet asks the owner to choose the exact design direction before any future DDL or runner implementation is considered.

These decisions are limited to migration identity/versioning design. They do not authorize SQL/DDL, migration code, tests, compilation, database/Neon access, adapters, runtime wiring, production, deployment or Actions.

## 2. O310-01 — migration_key format

### Option A — stable readable key (recommended)
Use a stable, never-reused identifier with this logical format:

    YYYYMMDD_NNN_short_slug

Rules:
- date is the artifact's first approval/publication date, not its execution date;
- NNN is a sequence unique within that date;
- slug is lowercase ASCII with underscores and describes the schema transition;
- once published, migration_key never changes, even if the artifact is superseded;
- a corrected artifact receives a new key; never recycle an old key.

Advantages: readable in operational evidence, deterministic, independent of branch name/path and simple to audit.

### Option B — opaque UUID key
Use a generated UUID as migration_key and keep human-readable description only in a separate manifest.

Advantages: avoids naming collisions by construction.
Trade-off: harder to inspect and reconcile manually; still requires a stable artifact manifest.

**Recommendation:** Option A.

## 3. O310-02 — checksum algorithm and canonical bytes

### Option A — SHA-256 over exact immutable artifact bytes (recommended)
- checksum algorithm is SHA-256;
- artifact is UTF-8 without BOM and uses LF line endings;
- checksum is computed over the exact bytes stored in the approved artifact;
- runtime must not trim, reformat, normalize whitespace or convert line endings before verification;
- migration_key and checksum receipt fields are metadata outside the hashed payload, avoiding self-reference;
- any byte-level edit changes the checksum and invalidates the prior approval.

For a multi-file migration, a deterministic manifest must enumerate relative paths and per-file SHA-256 values in a fixed ordering/encoding. That packaging contract must be approved before using multi-file artifacts.

### Option B — normalized semantic checksum
Normalize line endings and selected formatting before hashing.

Advantages: some harmless formatting changes do not alter the digest.
Trade-off: canonicalization rules become another parser/implementation surface; different tools can produce different bytes if rules are underspecified.

**Recommendation:** Option A. Begin with one immutable migration payload file per migration; defer multi-file bundles until needed.

## 4. O310-03 — schema_version semantics

### Option A — monotonic resulting version (recommended)
- empty/unmigrated target is logical version 0;
- each migration declares from_schema_version and to_schema_version;
- to_schema_version must equal from_schema_version + 1;
- schema_migrations.schema_version stores the resulting to_schema_version;
- applied migrations form a continuous chain from 0 to the current version;
- no two different migration keys may claim the same transition;
- hotfix/correction is a new forward migration and advances the version;
- readiness accepts only an explicitly supported current version.

Advantages: simple ordering and gap detection, unambiguous current version, easy readiness checks.

Trade-off: metadata-only migrations would also need a version transition, which is desirable for audit consistency but may create additional version numbers.

### Option B — independent migration sequence and schema version
Migration receipts are ordered by migration sequence; schema_version may remain unchanged for metadata-only migrations or non-structural changes.

Advantages: separates artifact history from schema shape.
Trade-off: more complex readiness and chain validation; multiple receipts may report the same version.

**Recommendation:** Option A.

## 5. O310-04 — first migration and ledger bootstrap atomicity

### Option A — create ledger and first domain schema in one approved migration transaction (recommended)
The first migration:
1. creates schema_migrations;
2. creates the five O300 domain tables and required indexes/constraints;
3. performs only the separately approved bootstrap steps included in that artifact;
4. inserts the immutable receipt for migration 0→1;
5. commits as one transaction on a backend where the exact DDL/DML set is transactionally atomic.

If the backend cannot guarantee the complete transaction, its first-migration recovery protocol must be designed and approved separately before execution. No partial success receipt is allowed.

Advantages: no target is left with a ledger that claims a schema transition that did not happen, or a schema transition with no matching receipt.

### Option B — bootstrap ledger in a separate preparatory migration
Create schema_migrations first, then apply domain schema in a later migration.

Advantages: separates platform metadata from domain schema.
Trade-off: introduces a valid intermediate state and requires explicit readiness rules for a ledger-only target.

**Recommendation:** Option A, with backend-specific atomicity evidence required.

## 6. O310-05 — checksum/key conflict and history integrity

### Option A — fail closed on any history conflict (recommended)
- same migration_key + same checksum + exact valid receipt + matching schema state: already applied;
- same migration_key + different checksum: hard conflict;
- unknown migration_key or unsupported checksum: hard conflict;
- duplicate, skipped or regressing schema transition: hard conflict;
- missing receipt for a schema transition: not ready;
- no automatic receipt rewrite, deletion, checksum replacement or history repair.

### Option B — allow a reviewed repair command
A separate operator command could reconcile a known partial or damaged ledger after backup and explicit approval.

Trade-off: creates a powerful history mutation path and requires a distinct audit/recovery protocol.

**Recommendation:** Option A for the initial implementation. Any repair utility must be a separate future owner decision and approval.

## 7. Summary of recommended choices

| Decision | Recommended option | Result |
|---|---|---|
| O310-01 migration_key | A | Readable immutable key YYYYMMDD_NNN_slug |
| O310-02 checksum | A | SHA-256 of exact immutable UTF-8/LF artifact bytes |
| O310-03 schema_version | A | Strict monotonic 0→1→2 chain |
| O310-04 first migration | A | Ledger, domain schema, approved bootstrap and receipt in one transaction where supported |
| O310-05 history conflicts | A | Fail closed; no automatic repair |

## 8. What approval would and would not mean

Approval of recommended options would close these five design questions only.

It would not authorize:
- SQL/DDL authoring or execution;
- migration runner implementation;
- test authoring or execution, compilation or GitHub Actions;
- database, Neon, Infrlo or production access;
- adapter/repository/capability implementation;
- runtime wiring or changes to main.py startup;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

A later exact DDL/migration artifact must still be reviewed and separately approved. G304 remains blocked until a safe offline SQLite copy exists and a separate read-only inspection is approved.

## 9. Current evidence and blockers

- O308-01 Option A and O308-02 Option A are approved.
- G301 defines the five domain tables; chronology CHECK constraints remain deferred under O308-01.
- G302/G306 define a source-derived fence bootstrap plan; actual target rows/counts/schema are unknown.
- G305 found no dedicated migration runner or ledger in the reviewed runtime source.
- G309 defines the proposed runner/readiness boundary.
- No offline SQLite copy is available; no live database may be substituted.
- SQLite/PostgreSQL transaction and DDL atomicity must be established separately; parity is not assumed.

## 10. Owner response format

The owner may approve all recommended options together, approve individual options, select alternatives, or request changes.

A concise approval can be stated as:
"Утверждаю все рекомендованные варианты O310-01–O310-05."

No approval is inferred from silence or from a general instruction to continue.
