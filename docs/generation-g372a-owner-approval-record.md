# G372-A — Owner approval record

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Approved packet: `docs/generation-g372a-postgres-user-data-schema-decision-and-bootstrap-packet.md`
Approval basis: explicit owner message in the project conversation: «Утверждаю».

## Approved decisions

The owner approves the recommended choices O372A-01 through O372A-08 in the referenced G372-A packet:

1. **O372A-01 — Fence representation:** PostgreSQL BIGINT user/version identifiers, native BOOLEAN `dispatch_blocked`, TEXT reason and timestamp, with the exact row-local domain invariants described in the packet.
2. **O372A-02 — Initial state/bootstrap:** new/bootstrap rows begin at version 0, blocked, with NULL reason; migration never infers authorization from legacy privacy-consent rows; missing/invalid fence remains fail-closed.
3. **O372A-03 — New/existing user lifecycle:** bootstrap and explicit current-version consent grant are one USER_DATA transaction; legacy consent without a fence does not restore access.
4. **O372A-04 — Integrity/deletion:** layered constraints; each FK individually proven; RESTRICT/NO ACTION as initial posture; no cascade-based privacy/account deletion; preserve the payment/audit evidence and exact lifecycle deletion boundaries.
5. **O372A-05 — Type compatibility:** per-column BOOLEAN/INTEGER binding; preserve existing TEXT timestamp and JSON contracts initially; no implicit global conversion.
6. **O372A-06 — Index design:** query-driven candidate indexes only; avoid duplicates; validate on an approved isolated database later.
7. **O372A-07 — Migration/readiness boundary:** PostgreSQL-specific migration ledger/runner review; migrations manually invoked; normal startup readiness is read-only and fail-closed.
8. **O372A-08 — Test target:** any future isolated PostgreSQL target must be explicitly named and separately approved before inspection or execution.

## Approval scope and continuing restrictions

This record confirms architecture/design approval only. It does **not** authorize:
- executable PostgreSQL DDL, migration artifact authoring, migration runner implementation or migration execution;
- querying or connecting to Neon, Infrlo, production or any database target;
- creating or seeding fence rows, changing schema, data or runtime configuration;
- PostgreSQL transaction session/factory implementation or PostgreSQL capability adapters;
- test implementation/execution, compilation or GitHub Actions;
- changing production storage backend, enabling payments, deployment, merge or PR operations.

Those activities remain separate approval gates. The G372-A recommendations are now the approved design baseline; any deviation requires a new owner decision.

## Verification

This is a documentation-only owner-decision receipt. No source code, tests, SQL, database, environment or deployment was changed.
