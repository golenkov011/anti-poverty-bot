# G27 — cross-manifest generation migration scope validator

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: pure validator + synthetic tests; not executed against actual manifests or DB.

## Added files
- tools/generation_migration_scope_validator.py — compares batch table classes with the provisional table ownership manifest.
- tests/test_generation_migration_scope_validator.py — 11 synthetic test functions.

## Enforced rules
- Every batch table must exist in the ownership manifest and its LegacyTableClass must match the proposed owner class.
- PRODUCT backfill requires the generation registry to exist in the ownership manifest as OPERATIONAL and to be an explicit parent dependency for each product table containing rows.
- Product rows may be mapped only when the table is confirmed and explicitly allowlisted.
- PAYMENT, OPERATIONAL and CONSENT_EVIDENCE rows must remain separate from product backfill.
- MIXED_QUARANTINE rows must be fully quarantined.
- New foundation tables cannot unexpectedly contain legacy rows.
- Duplicate batch table entries fail closed.

## Limits
This is a manifest consistency guard, not an owner approval or migration executor. G25 remains provisional; D-07 and D-08 remain open. No real data, DB schema, DDL, backfill, runtime tests or Actions were touched. Tests were not run.

## Next
G28: produce a unified release evidence checklist that ties each Generation Foundation gate to source artifacts, adapter tests, real DB proof, owner decision and release blocker. This will prevent a design document or synthetic test from being mistaken for production readiness.
