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

The G374 Authorization Fence and G395 ExternalOperation artifacts were applied in the same isolated branch transaction with the immutable migration ledger bootstrap. Their receipts were inserted at schema versions 1 and 2. G517 is prepared as schema version 3 and must be applied only after the manifest and exact artifact checksum are verified.

## Compatibility boundary

Adding these columns does not complete PostgreSQL USER_DATA capability composition. It does not implement adapters, transaction UoW, reminder occurrence delivery, payment settlement, or runtime wiring. PostgreSQL remains unsupported by the application runtime until all corresponding schema, adapter, integration and least-privilege gates pass.
