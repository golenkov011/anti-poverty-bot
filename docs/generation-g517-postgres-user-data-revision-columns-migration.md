# G517 — PostgreSQL USER_DATA revision columns migration

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21

## Scope

Adds the three PostgreSQL revision counters mapped by G510 and approved in O480-03:

- public.action_tasks.task_revision BIGINT NOT NULL DEFAULT 1;
- public.task_reminders.schedule_revision BIGINT NOT NULL DEFAULT 1;
- public.user_reminders.schedule_revision BIGINT NOT NULL DEFAULT 1.

Each column has a CHECK constraint requiring a value >= 1. Existing rows receive the initial revision value 1. The migration is append-only and transitions schema version 2 to 3.

## Target authorization

The owner explicitly authorized migration work only on the isolated Neon test branch:
- project: little-dawn-86154256;
- branch: br-rough-king-bhj6emv5 (antibednost-test-2026-12-21);
- database: neondb.

This does not authorize production use, runtime activation, role/grant changes, merge, or deployment.

## Execution evidence

The G374 Authorization Fence and G395 ExternalOperation artifacts were applied in the isolated branch transaction with the immutable migration ledger bootstrap. Their receipts were inserted at schema versions 1 and 2. G517 was then applied in a separate transaction after checking the v3 manifest entry and exact SQL artifact presence. Its receipt was inserted at schema version 3 with checksum `4883ebf3bc4bf84531eca109c1a01df83a3ed5f94d1a7fd85dc97cf328b417c1`.

## Verification

Read-only catalog verification after application confirmed:

- exactly three migration receipts, at schema versions 1, 2 and 3;
- `action_tasks.task_revision`, `task_reminders.schedule_revision` and `user_reminders.schedule_revision` are `BIGINT NOT NULL DEFAULT 1`;
- all three positive-value CHECK constraints exist;
- the fence and ExternalOperation tables exist and contain zero rows;
- no user fence rows were seeded and no application data was modified by G517.

The Neon test branch is running PostgreSQL 18.7. The host allowlisted in the GitHub Actions integration workflow (`ep-floral-night-bhgqckkb.c-10.eu-central-1.aws.neon.tech`) resolves to this exact branch. This is not a claim of PostgreSQL 17 verification; the CI run will validate this test branch on PostgreSQL 18.7.

## Compatibility boundary

Adding these columns does not complete PostgreSQL USER_DATA capability composition. It does not implement adapters, transaction UoW, reminder occurrence delivery, payment settlement, or runtime wiring. PostgreSQL remains unsupported by the application runtime until all corresponding schema, adapter, integration and least-privilege gates pass.
