# G377-R3 — Owner decision: PostgreSQL major version

**Decision:** PostgreSQL 17 is approved as the target major version for the Anti-bednost PostgreSQL implementation.

**Owner approval:** Explicitly confirmed by the project owner in the project conversation on 2026-12-28 («Утверждаю»), in response to the question whether PostgreSQL 17 should be the target version.

## Scope

This decision fixes the PostgreSQL major version for subsequent source-level design and implementation work that depends on catalog behavior and version-specific SQL.

## Explicit exclusions

This approval does **not** authorize:
- selecting a target database/schema or assuming the `public` schema;
- connecting to, inspecting, or modifying Neon or any PostgreSQL instance;
- approving a disposable test target, backup, or recovery procedure;
- bootstrapping the migration ledger, seeding authorization fences, or executing any migration;
- implementing or activating the migration runner, readiness checks, PostgreSQL USER_DATA adapters, or runtime backend switching;
- changing production configuration, enabling payments, running deployments, merging branches, or opening pull requests.

Those actions remain subject to their own explicit approval gates.

## Remaining G377-R2 blockers

1. Exact target schema name and schema-selection procedure.
2. Role, ownership, and grants contract.
3. Approved disposable PostgreSQL 17 target plus backup/recovery protocol before any target inspection or execution.

**Status:** OWNER_APPROVED_VERSION_ONLY — DESIGN/ SOURCE WORK MAY CONTINUE; NO DATABASE AUTHORIZATION.
