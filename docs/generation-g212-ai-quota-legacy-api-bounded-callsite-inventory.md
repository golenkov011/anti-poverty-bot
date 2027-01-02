# G212 — AI quota legacy API bounded callsite inventory

**Status:** bounded static inventory; not a repository-wide proof  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Scope:** inspect exact source files listed below; no source/test/schema/migration changes, no compile/tests/Actions/DB/provider/Telegram/production/deploy/merge/PR operations.

## 1. Purpose and limitation

G211 identified legacy AI quota/accounting functions that remain defined alongside the current request-ledger API. This document records occurrences in a bounded set of source and test files fetched from the branch. It does not claim that every repository file, dynamic import, indirect call, or external script has been inspected. No legacy function is approved for deletion.

## 2. Source baseline

| File | Blob SHA |
|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` |
| `tests/test_postgres_integration.py` | `a5f09c7499cfe40c19d5d898bd32f70011e9590d` |
| `tests/test_commercial_storage.py` | `a79620fcdc5f456ae84ecab0b6ab106d29da63e7` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |

## 3. Occurrence counts in inspected files

Counts are literal identifier occurrences, including imports, definitions, tests and calls; they are not counts of runtime executions.

| Identifier | `commercial.py` | `tests/test_postgres_integration.py` | `tests/test_commercial_storage.py` | `bot.py`, `main.py`, `ai_assistant.py` |
|---|---:|---:|---:|---:|
| `reserve_ai_request` | 0 | 2 | 9 | 0 |
| `settle_ai_request` | 0 | 0 | 3 | 0 |
| `consume_ai_quota` | 0 | 0 | 9 | 0 |
| `can_spend_ai_budget` | 0 | 0 | 5 | 0 |
| `record_ai_cost` | 0 | 0 | 2 | 0 |
| `begin_ai_request` | 2 | 5 | 9 | 0 |
| `settle_ai_request_by_id` | 2 | 5 | 6 | 0 |
| `fail_ai_request_by_id` | 0 | 3 | 4 | 0 |

## 4. Static conclusions supported by this bounded review

1. The inspected active `/ask` module imports and uses `begin_ai_request` and `settle_ai_request_by_id`; it does not import the older aggregate APIs listed above.
2. The inspected integration and storage test files still exercise both the legacy aggregate functions and the newer request-ledger functions. Removing legacy APIs would therefore require a deliberate test migration, not merely deleting unused production imports.
3. `fail_ai_request_by_id` is exercised in the two inspected test files but is not imported by the inspected `commercial.py`. The current `/ask` handler leaves a provider exception in the reserved state for manual reconciliation; the source path does not currently classify a definitive rejection and call the failure finalizer.
4. `ai_assistant.py`, `bot.py`, and `main.py` contain no occurrences of the eight identifiers in this bounded scan.
5. The legacy `settle_ai_request()` and `record_ai_cost()` are not shown to be active production callers by this scan. Absence from the three inspected runtime modules is not proof of repository-wide absence.

## 5. Required next inventory pass

Before deprecating or changing any legacy API:
- inspect every tracked Python module and script in the branch, including admin/maintenance utilities;
- inspect all imports, aliases, `getattr`/dynamic dispatch and monkeypatch fixtures;
- classify each occurrence as definition, import, direct call, test-only call or indirect reference;
- inspect full call context for every test reference;
- reconcile the inventory with the G54 caller manifest and later source changes;
- record an explicit zero-caller proof for each API proposed for removal.

## 6. No authorization implied

This inventory does not authorize edits to any legacy API, tests, quota period logic, database schema, migration, or runtime behavior. O203-06 remains open. Any implementation and any test execution require their own explicit approval under the project permission boundaries.
