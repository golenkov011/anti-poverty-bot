# Generation G351 — A4.5.1 diagnostic progress USER_DATA UoW

Date: 2026-12-28

## Scope

Migrate the diagnostic progress read/write/delete path used by `bot.py` to the purpose-bound USER_DATA transaction. Source and tests only.

## Implemented

- Added `DiagnosticProgressRecord` and `UserDataDiagnosticProgressCapability`.
- SQLite capability requires:
  - an active caller-owned USER_DATA write transaction;
  - the same user's Authorization Fence locked first;
  - exact current privacy-consent version and an unblocked general fence for reads/writes.
- Save validates bounded JSON, exact user ownership and consistency between payload `current_step` and the row's step before writing.
- Read returns only a record when current privacy consent is valid.
- Delete remains available after privacy revoke so the user can remove an unfinished draft; it does not restore or unblock any fence.
- Added pure `serialize_progress_payload` and `deserialize_progress_record` functions in `storage.py`. Legacy `save_progress` and `get_progress` now delegate to these helpers but still exist for compatibility.
- `bot.persist_progress` now writes through the USER_DATA UoW.
- Diagnostic start now reads the progress record through the USER_DATA UoW and validates/deserializes it outside the transaction.
- `/cancel` now deletes unfinished diagnostic progress through the USER_DATA UoW.
- The runtime `bot.py` no longer calls legacy `save_progress`, `get_progress`, or `delete_progress`.

## Tests authored

New file: `tests/test_diagnostic_progress_uow.py`.

Five test functions cover six execution cases:
- atomic save and read under current consent;
- save denied for missing consent or blocked fence;
- read denied after privacy-consent version changes;
- delete allowed after privacy revoke;
- same-user fence lock order enforced.

Tests have not been executed.

## Boundaries and remaining work

- No DDL or migration was needed: the existing `diagnostic_progress(user_id,answers_json,current_step)` schema is reused.
- No PostgreSQL adapter; USER_DATA remains fail-closed on PostgreSQL.
- `storage.save_progress`, `storage.get_progress`, and `storage.delete_progress` remain as legacy compatibility functions, but the inspected bot runtime no longer calls them.
- Other profile writers, plan creation/carry-forward, financial snapshots, expense data and reminder settings remain in the G350 audit backlog.
- No production database, Telegram API, merge or deployment was used.

## Commits

- Regression tests: `16549d63df9ad58ed06c421539bd318b8d685368`
- Diagnostic progress contract: `7b18d467bd12d74df1f36fbc879fa07e97899db2`
- Transaction manager validation: `bbf0885651e2a87b07ac0f7c6610a5022a79b6d0`
- SQLite capability: `f77652ae9297decf25100a2ca1a1ceaeaee4f9ec`
- SQLite capability wiring: `2788fa2e264898346c16705abc6cbda05db351c4`
- Pure serialization/deserialization helpers: `d69955a6827fc749ff9c467bb6893f4a50c62bde`
- Ownership and step validation: `88ae208f0c2f5fcf5cefa90cb5a8f80b24d54775`
- Regression fixture alignment: `d0587c1a80b1c44743dbd1694f052e8653a030eb`
- Bot runtime integration: `1b9b7dfd535184e30d2dd9f5395bc163a78e7f00`
- Capability-set field correction: `92d652b4d16400f9c6868e62231467499a77d56a`
