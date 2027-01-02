# G26 — table ownership manifest validator

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: pure validator + synthetic tests; validator has not been executed against the live branch manifests.

## Added files
- tools/generation_table_ownership_validator.py — compares function/table references with proposed table ownership manifest.
- tests/test_generation_table_ownership_validator.py — 9 synthetic tests.

## Checks
- every function-referenced table has exactly one ownership entry;
- duplicate and missing entries fail;
- only explicitly new foundation tables may exist without source-manifest references;
- declared source function counts match the current function manifest;
- overlapping function labels are emitted as review warnings, not silently converted into ownership;
- MIXED_QUARANTINE tables must remain quarantined;
- PAYMENT tables must remain separate;
- malformed manifest structures fail clearly.

## Limits
The validator checks manifest structure and static reference coverage only. It does not prove table ownership, inspect physical DDL, resolve transitive/dynamic SQL, validate foreign keys or approve D-01–D-10. It must not be used as a substitute for read-only schema profiling after D-08.

Tests and validator execution were not run. No DB, DDL, migration, Actions, production, Neon, Infrlo, provider API or secrets were touched.

## Next
G27: add a pure cross-manifest dependency validator connecting the table ownership manifest, migration batch planner and Generation Foundation schema/operation contracts. It should reject migration plans that include PAYMENT/MIXED/consent tables in product-generation backfill.
