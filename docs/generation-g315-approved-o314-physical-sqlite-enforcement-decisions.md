# G315 — approved O314 physical SQLite enforcement decisions

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Decision source: G314, blob SHA 5370eef0ba0f85bc9ae2afe02b689b2628945ab3
Owner response: “Утверждаю.”
Interpretation: approval of all seven recommended choices O314-01..O314-07 in G314.
Review type: owner decision record; documentation only.

## 1. Approval scope

The owner approved all seven G314 recommendations in their recommended wording:

- O314-01 — schema_migrations uses migration_key as PRIMARY KEY; schema_version has a separate UNIQUE constraint; no surrogate key.
- O314-02 — checksum is TEXT containing exactly 64 lowercase hexadecimal characters representing SHA-256; no UNIQUE constraint on checksum; O310 exact-byte hashing contract remains unchanged.
- O314-03 — applied_at is TEXT in canonical UTC RFC 3339 form with exactly six fractional digits and trailing Z; successful receipt commit time.
- O314-04 — migration receipts and audit rows use layered immutability enforcement: restricted repository/capability surface plus database triggers rejecting UPDATE and DELETE; trigger definitions must be included in the future immutable migration artifact. Notification delivery-field transition policy is not decided by this item.
- O314-05 — child references from aliases, audit events and notifications to external_operations use RESTRICT for parent DELETE and UPDATE; no cascade.
- O314-06 — layered enforcement split: database constraints for keys, uniqueness, FKs, booleans, stable enums and row-local invariants; adapters for canonical UUID/timestamp parsing and serialization; repository/domain layer for cross-row consistency, transitions, CAS and transactional composition.
- O314-07 — preserve G301 indexed columns and order; the two partial indexes use explicit IS NOT NULL predicates without extra filters; use deterministic index naming convention documented in G314.

## 2. Decisions carried forward unchanged

These approvals do not reopen or alter:
- O300-01..08 logical contract for the five domain tables.
- O308-01 Option A: no additional timestamp chronology CHECK constraints for updated_at, completed_at or delivered_at under the current model contract.
- O308-02 Option A: separate schema_migrations metadata table with migration_key, checksum, applied_at and schema_version; unique migration_key; immutable successful receipts.
- O310-01..05: stable never-reused migration key; SHA-256 over exact immutable approved artifact bytes; monotonic resulting schema_version; first-migration atomicity only where proven; fail-closed migration-history conflict handling.

Where G314 O314-07 specifies index names, the naming convention is approved as a naming policy only. It does not assert query-plan optimality or authorize extra indexes.

## 3. Explicit limits and unresolved matters

G315 records physical-design decisions only. It does not approve executable SQL, exact DDL text, a migration artifact, a migration runner, triggers implementation, adapters, repositories, capabilities, tests or runtime integration.

The following remain open and must not be guessed:
- exact SQL expressions and declarations for all CHECK, PRIMARY KEY, UNIQUE and FOREIGN KEY constraints;
- exact DDL syntax and trigger bodies;
- exact schema_version upper-bound declaration and supported-version allowlist;
- exact migration_key slug length/grammar;
- schema fingerprint algorithm and canonicalization;
- migration runner lock, backup/restore and uncertain-commit recovery;
- migration artifact packaging beyond the approved one-file immutable payload boundary;
- notification delivery-field transition and immutability policy;
- legal retention, deletion, hold and access policy;
- HMAC key lifecycle;
- actual SQLite target schema/data and bootstrap reconciliation;
- SQLite and PostgreSQL DDL/transaction atomicity evidence;
- PostgreSQL physical parity and concurrency acceptance.

G304 remains BLOCKED: no safe offline SQLite copy is available. Production SQLite, Infrlo and Neon production are not substitutes.

## 4. Permission boundary

Approval of O314-01..O314-07 does NOT authorize:
- SQL/DDL or migration payload authoring or execution;
- schema or trigger implementation;
- migration runner, adapter, repository or capability implementation;
- test authoring/execution, compilation or GitHub Actions;
- SQLite/PostgreSQL/Neon/Infrlo/production access;
- source-code, test, schema or runtime changes;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

No database was opened, no SQL was executed, no source or test files were changed, and no tests, compilation, Actions, runtime or production operation was performed.

## 5. Next safe step

Continue documentation-only work by preparing a separate exact-DDL design and authoring approval packet. It must enumerate every proposed table, column, constraint, trigger, index and migration-ledger object, with exact target assumptions and known unresolved items. Do not write executable SQL or migration code until the owner separately approves that authoring scope. G304 remains blocked pending an offline SQLite copy and separate read-only inspection approval.
