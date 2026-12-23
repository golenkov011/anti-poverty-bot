# G22 — conservative legacy generation mapping and quarantine classifier

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: pure classifier + synthetic fixtures only. No source DB profiling or migration.

## Added files
- legacy_generation_migration.py — immutable legacy row identity, explicit owner-to-generation mapping, disposition and aggregate report types.
- tests/test_legacy_generation_migration.py — 9 synthetic test functions.

## Classification rules
- PRODUCT row maps only when its table is explicitly allowlisted, legacy owner is valid, mapping record exists, mapping is marked verified, owner matches exactly, and generation/consent-evidence reference is complete.
- Missing mapping, unverified mapping, owner mismatch, invalid owner or unapproved table => QUARANTINE.
- PAYMENT and OPERATIONAL rows => KEEP_SEPARATE; never assign a product generation.
- CONSENT_EVIDENCE => KEEP_SEPARATE for dedicated consent-ledger migration; do not convert it into product data.
- MIXED rows => QUARANTINE pending explicit split.
- Partial generation assignment is rejected.
- Aggregate report contains only counts, not user IDs, row keys or payloads.

## Why this is conservative
No legacy record is assigned to the currently active generation by assumption. This prevents accidental inheritance of old data by a newly consented generation. The classifier is a safety mechanism, not the owner's D-07 decision: table allowlist, evidence standard, treatment of ambiguous records and retention of quarantined data still require explicit approval.

## Limits
The classifier does not read a database, discover tables, validate a real consent ledger, create quarantine storage or execute backfill. Hashes are supplied by caller; key custody/HMAC rules remain D-02. Real migration remains blocked by D-07/D-08 and the explicit test DB permission gate. Tests were not run.

## Next
G23: add a pure deterministic migration batch planner that consumes pre-profiled synthetic table counts and explicit classification decisions, checks parent-first dependencies, computes expected mapped/quarantined/separate totals, and refuses execution if any table is missing from the approved manifest. No DB reads or writes.
