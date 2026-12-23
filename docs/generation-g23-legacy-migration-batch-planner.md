# G23 — deterministic legacy migration batch planner

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: pure planner + synthetic tests; no DB profile or migration execution.

## Added files
- legacy_migration_batch_planner.py — immutable table profile/batch plan types, classification count validation, full manifest coverage, parent-first deterministic topological ordering and aggregate totals.
- tests/test_legacy_migration_batch_planner.py — 11 synthetic test functions.

## Guarantees
- Every approved manifest table must have exactly one profile; missing and unexpected tables fail closed.
- Parent table profiles must exist; dependency cycles fail closed.
- Parent-first order is deterministic.
- Mapped + quarantined + separate counts must equal the profiled row count.
- Orphans must be included in quarantine count.
- Unapproved PRODUCT tables cannot contain mapped rows and must quarantine all rows.
- PAYMENT, OPERATIONAL and CONSENT_EVIDENCE remain separate.
- MIXED tables quarantine pending explicit split.
- Report totals are aggregate only.

## Limits
Planner consumes caller-supplied aggregate counts and table metadata. It does not discover tables, inspect a database, validate row contents, choose legacy owner mappings, write quarantine records or execute backfill. D-07 and D-08 remain open. No tests were run.

## Next
G24: compare the planner's required table inventory with the latest machine-readable function/table manifest and the G19 product ownership map; produce a coverage gap report. Do not silently classify mixed tables or infer production schema.
