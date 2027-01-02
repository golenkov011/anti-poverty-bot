# G518 — PostgreSQL reminder occurrence ledger

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21

## Scope

G518 adds the PostgreSQL mapping of the approved reminder occurrence ledger:

- public.reminder_deliveries with UUID occurrence identity;
- unique delivery key and unique optional ExternalOperation link;
- user/task source identity and positive schedule/task revision checks;
- occurrence lifecycle state constraint;
- restrictive foreign key to public.external_operations;
- due-order and user/source/revision indexes;
- trigger preventing mutation of occurrence identity and preventing replacement of a previously attached ExternalOperation.

The artifact is migrations/postgres_reminder_deliveries_v4.sql, with exact raw UTF-8 SHA-256:

638f884e3abfdff078b7fbc160deb6e0003687e06f7933039d1d3b504da27487.

## Isolated target and execution

Owner-authorized test target only:
- Neon project: little-dawn-86154256;
- branch: br-rough-king-bhj6emv5 (antibednost-test-2026-12-21);
- database: neondb.

Precondition was verified: migration ledger at schema version 3 and the target table/function absent. The exact G518 artifact was applied transactionally with its ledger receipt at schema version 4.

Post-application read-only verification confirmed:
- migration ledger contains versions 1, 2, 3 and 4 in order;
- G518 receipt checksum matches the artifact checksum;
- reminder_deliveries exists and is empty;
- both declared secondary indexes and unique indexes exist;
- the immutable-identity trigger exists;
- no reminder occurrences were seeded.

## Boundary

G518 does not activate the reminder worker, enable PostgreSQL runtime, modify production, or authorize merge/deployment. Adapter code and PostgreSQL parity tests remain separate gates. The test target is PostgreSQL 18.7, not PostgreSQL 17.
