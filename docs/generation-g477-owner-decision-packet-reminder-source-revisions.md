# G477 — Owner decision packet: reminder source revisions and migration boundary

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline: G476, commit ccf826ac5713d23691567a740bad4e13d8f1e060
Scope: decision packet only. No code, tests, SQL, schema or database changes.

## 1. Decision required

G476 completed the repository-wide source audit and found two additional active plan-replacement writers: diagnostic finalization and premium payment settlement. The smallest coherent design remains three source revisions:

1. `user_reminders.schedule_revision`
2. `task_reminders.schedule_revision`
3. `action_tasks.task_revision`

The purpose is to make a reminder occurrence stale whenever the schedule or task state from which it was materialized changes. The counters do not replace the approved occurrence/ExternalOperation ownership model.

This packet asks the owner to approve the logical contract and migration boundary before source implementation.

## 2. Recommended owner decisions

### O477-01 — Approve the three-counter contract

**Recommendation: APPROVE.**

- User daily reminder settings and next occurrence are versioned by `user_reminders.schedule_revision`.
- One task's reminder schedule is versioned by `task_reminders.schedule_revision`.
- Task content/eligibility (currently title, due_at and status) is versioned by `action_tasks.task_revision`.
- Increment only on an effective persisted change, in the same transaction as the change.
- One multi-field settings update increments the user counter once.
- A no-op does not increment.
- Do not introduce a fourth generation/epoch counter, revision history table, generic version framework or trigger-maintained counters.

Reason: the three counters represent three independent invalidation dimensions. A settings-only interval change must not mutate task identity; a task completion/reschedule must not mutate global user preferences.

### O477-02 — Approve baseline revision 1

**Recommendation: APPROVE.**

- Every existing row receives baseline revision 1.
- Every newly inserted row begins at revision 1.
- Revision 1 is a new concurrency epoch; it does not claim to reconstruct the number of historical changes.
- A schema-level default of 1 is recommended to preserve compatibility with existing INSERT statements that omit the new column.
- Subsequent increments remain explicit application writes in the owning transaction.
- No trigger is introduced.

Reason: historical mutation counts cannot be reconstructed reliably from the current tables. A deterministic baseline avoids inventing history and makes all pre-migration occurrences belong to one consistent initial epoch.

### O477-03 — Approve the writer ownership map

**Recommendation: APPROVE.**

The implementation must cover all active writer transactions identified by G476:

- USER_DATA reminder settings capability, including task reminder interval recalculation;
- USER_DATA paid-followup capability and shared adaptive scheduler;
- USER_DATA diagnostic-finalization capability;
- PAYMENT/FINALIZE premium plan settlement capability;
- confirmed reminder delivery finalization through ExternalOperation.

Legacy direct helpers with no in-repository runtime caller must not be silently ignored. Before removing them, inspect tests and compatibility references. Either keep them revision-correct or retire them in a separate reviewed cleanup. The current worker's `advance_reminder()` and `advance_task_reminder()` are active and must remain until the replacement worker is implemented atomically.

Reason: diagnostic finalization and payment settlement are separate transaction boundaries. Moving all writes into USER_DATA would be an unnecessary redesign and could weaken the existing payment proof boundary.

### O477-04 — Approve versioned migration, not startup repair

**Recommendation: APPROVE.**

- Add the three columns through an additive, versioned migration artifact.
- Use the repository's approved migration identity/checksum model.
- Do not introduce new reminder revision DDL/backfill as an unreviewed side effect of normal application startup.
- Startup performs read-only schema/readiness verification and fails closed if the required revision contract is absent.
- Migration must be idempotent and preserve all current reminder/task data.
- The migration must cover `task_reminders` explicitly; current additive column introspection does not cover that table.

Reason: a schema transition needs a stable identity, exact target, recovery evidence and immutable receipt. The repository has migration-ledger design/DDL work but G476 did not find an operational migration runner.

### O477-05 — Backend rollout boundary

**Recommendation: APPROVE a fail-closed staged boundary.**

- Implement and test the schema contract for the currently supported reminder runtime backend first.
- Do not claim PostgreSQL reminder parity until a concrete PostgreSQL reminder/task capability, migration application path and integration tests exist.
- Do not switch production backend or apply migrations to any live database under this work package.
- Keep SQLite and PostgreSQL semantics identical when the PostgreSQL adapter is eventually implemented.

Reason: the generic PostgreSQL transaction session does not itself implement reminder/task writes. A schema-only PostgreSQL migration would not provide working reminder behavior.

## 3. Implementation scope after approval

If O477-01 through O477-05 are approved, the next implementation package should be split into reviewable slices:

1. Schema/migration contract and readiness checks; no execution against a live target.
2. Counter updates in USER_DATA settings/task writers and shared scheduler.
3. Counter updates in diagnostic finalization and PAYMENT/FINALIZE premium plan settlement.
4. Confirmed-delivery finalization contract using ExternalOperation and captured revisions.
5. Tests for exact-once increments, no-op behavior, every plan replacement path, migration/backfill, and stale-worker races.
6. Replace the old reminder worker only after the new occurrence/ExternalOperation path is complete end-to-end.

The implementation must not partially switch the daily reminder path while leaving task reminders on a competing delivery state machine.

## 4. Explicit non-approvals

This packet does not approve:
- executing any migration on SQLite, Neon or another live database;
- changing production storage/backend configuration;
- deploying or restarting the bot;
- invoking Telegram or payment-provider APIs;
- merging the integration branch;
- changing the approved ExternalOperation lifecycle, authorization fence policy or account-deletion policy;
- claiming PostgreSQL reminder parity before the adapter exists.

Each operational action remains subject to its own approval and exact-target verification.

## 5. Owner response

Record each decision as one of:
- APPROVE
- REJECT
- APPROVE WITH CHANGE

For a change, identify the O477 decision and the exact replacement rule. Until the decisions are recorded, keep the work at documentation/design level and do not modify application source, tests or schema.

## 6. Evidence baseline

- G475: `docs/generation-g475-reminder-source-revision-writer-inventory.md`
- G476: `docs/generation-g476-repository-wide-reminder-task-writer-and-migration-audit.md`
- Approved reminder ownership: `reminder_deliveries` owns occurrence identity/schedule/projection; ExternalOperation owns lease/fencing, RUNNING, provider outcome and recovery.
- G309/G376: migration runner/readiness boundary and current migration-ledger implementation status.

Conclusion: approve the three-counter logical contract, baseline 1, complete writer ownership and versioned migration boundary as one coherent design. The code implementation remains gated on these owner decisions and a separately approved migration execution plan.
