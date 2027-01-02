# G372-A — PostgreSQL USER_DATA schema decision and fence bootstrap packet

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 1cb633fbe606be36a3e7de68ec4cfcc3af53f90d
Type: design/owner-decision packet only; no executable SQL or migration artifact.

## 1. Purpose and authority

G372 found that PostgreSQL USER_DATA cannot be implemented safely against the current source-declared schema: the PostgreSQL DDL for `user_authorization_fences` is missing, and several dialect/constraint gaps remain.

G372-A turns those findings into a bounded PostgreSQL design and owner-decision packet. Its recommendations O372A-01..08 were explicitly approved by the owner on 2026-12-28; the approval receipt is recorded in `docs/generation-g372a-owner-approval-record.md`. G373 is the separate PostgreSQL session/factory implementation contract. Approval of this packet does not authorize implementation or database access.

Authority and limits:
- The ten-capability USER_DATA contract and fail-closed requirement are established by G371 and current `transaction_uow.py`.
- O300-01..08 and the G301/G303/G307 logical model govern the Authorization Fence/ExternalOperation domain semantics.
- O308/O310 and G314/G315 decisions are relevant to migration bookkeeping and SQLite physical design. G314/G315 explicitly do not authorize PostgreSQL physical DDL.
- G302/G306 provide a source-derived 24-table candidate-user inventory; they do not prove any live PostgreSQL or SQLite population.
- G304 remains blocked because no safe offline SQLite copy is available. Production/Infrlo/Neon are not substitutes.
- This document does not authorize exact DDL authoring, a migration runner, test execution, database access, or a target environment change.

## 2. Recommended design decisions

The following recommendations are approved design decisions as recorded in the owner approval receipt. Their implementation remains subject to the separate gates in Section 4.

### O372A-01 — PostgreSQL fence representation

Recommended logical-to-physical mapping:

| Field | PostgreSQL type | Required invariant |
|---|---|---|
| `user_id` | BIGINT | PRIMARY KEY; positive; signed 64-bit |
| `authorization_version` | BIGINT | NOT NULL; 0 through 9223372036854775807 |
| `dispatch_blocked` | BOOLEAN | NOT NULL |
| `reason` | TEXT | NULL or exact enum: privacy_revoke, ai_revoke, account_close, authorized_restore |
| `updated_at` | TEXT for initial parity | NOT NULL; timezone-aware value validated by adapter |

Row-local state constraints must preserve the pure domain model:
- version 0 requires blocked=true and reason=NULL;
- version > 0 requires a valid reason;
- authorized_restore requires blocked=false;
- privacy_revoke, ai_revoke and account_close require blocked=true.

Use PostgreSQL-native BOOLEAN, not SQLite INTEGER 0/1. Keep the existing domain enum strings unchanged. Adapter validates the timestamp and constructs the exact domain DTO. No timestamp chronology rule is added beyond the current model.

Reason to keep `updated_at` as TEXT in the first parity slice: current SQLite fence storage and the approved logical contract serialize timestamps as text. Moving it to TIMESTAMPTZ would require an explicit conversion/round-trip contract and is not needed to solve the missing-table blocker. The adapter must serialize one canonical UTC form for newly written fence values and safely parse supported existing values; no silent normalization of unknown rows.

### O372A-02 — Initial fence state and bootstrap

Recommended invariant:
- a newly bootstrapped fence is always version=0, blocked=true, reason=NULL;
- a migration never automatically unblocks a user based on an old `privacy_acceptances` row;
- a missing fence remains fail-closed for reads/dispatch paths that require it;
- only the explicit consent lifecycle may transition an existing fence to authorized_restore after current-version consent is explicitly accepted;
- an account-close fence remains irreversible under the current lifecycle contract.

For a populated existing database, the candidate set must be the DISTINCT positive `user_id` values from all 24 direct user-ID tables inventoried in G302/G306, not just `user_answers`, `diagnostic_progress`, active subscriptions or current consent. This includes users represented only by retained payments, payment locks, subscription chains, Telegram payment events and review records.

Special cases:
- NULL, zero, negative, malformed and out-of-range IDs are migration blockers, not values to coerce.
- `admin_id` is never an account owner.
- `ai_request_reconciliation_confirmations` contributes no independent user; ownership is joined only through exact `request_id` to `ai_requests`.
- A legacy `payment_recovery_confirmations.user_id` that is NULL may be resolved only through one exact, unique `charge_id` match to `payments.charge_id`; unmatched or ambiguous rows are quarantined and counted without exposing identifiers.
- Existing fence rows are preserved only if they satisfy the domain invariants. Invalid rows stop the migration; never rewrite or unblock them automatically.

For a genuinely empty new database, the migration candidate set may be empty. This must be established by approved target inspection, not assumed from the name of a branch, project or environment.

### O372A-03 — Existing-user consent and new-user lifecycle

Keep the migration and runtime lifecycle separate.

Migration/bootstrap:
1. create the fence table and approved supporting schema;
2. enumerate the full source population;
3. insert only missing version-zero blocked fences;
4. preserve valid pre-existing fences without changing their version or state;
5. report aggregate counts only;
6. reconcile candidate count = inserted + valid already-present rows, with zero unexplained invalid/orphan records.

Runtime for a new user:
1. begin one USER_DATA write UoW;
2. create only a version-zero blocked fence if absent, in the same transaction;
3. lock/read that fence;
4. process the explicit current privacy-consent action;
5. perform the authorized_restore CAS transition and write the exact consent version in that same transaction;
6. commit once.

This mirrors the current SQLite lifecycle shape. A handler must not write consent first and create/restore the fence later. A generic read/lock method must not create a missing fence as a side effect.

Existing user with consent row but no fence:
- remain fail-closed;
- do not infer authorization from the legacy consent row;
- use the explicit consent lifecycle only after the product's user-facing re-consent path is approved and available;
- do not backfill an unblocked state.

### O372A-04 — Ownership and referential integrity

Recommended enforcement layers:
- database: primary keys, unique constraints, NOT NULL, positive numeric bounds, stable enums, row-local state checks, and foreign keys where existing data and deletion semantics prove safe;
- adapters: canonical UUID/timestamp parsing, type conversion and result mapping;
- repositories/capabilities: cross-row ownership equality, status transitions, compare-and-swap, idempotency and transaction composition.

Do not add foreign keys mechanically to every `user_id` column. First validate all legacy rows and the exact lifecycle deletion order. Candidate relationships for a later FK matrix include:
- task_reminders → action_tasks by exact task and user;
- task_schedule_events → action_tasks by exact task and user;
- plan_diagnostic_links → action_plan_revisions and financial_snapshots by exact plan/snapshot and user;
- action_plan_revisions.previous_plan_id → prior plan revision, if the full legacy relationship is proven;
- AI reconciliation confirmations → ai_requests by request_id;
- USER_DATA user-owned rows → the authorization fence only where bootstrap completeness and account lifecycle semantics are proven.

Use RESTRICT/NO ACTION as the initial deletion posture. Do not use cascading deletes to implement privacy revoke or account close: the lifecycle capability must own the explicit table order and preserve payment/audit evidence. In particular, retain paid `payments`, `subscriptions`, `telegram_subscription_chains`, `telegram_payment_events` and `confirmed_payment_reviews`; do not broaden deletion to those tables. Existing lifecycle lists explicitly include ephemeral `payment_intents` and `payment_recovery_confirmations`.

No FK is approved by this packet. Each candidate requires row-count/orphan analysis and a specific delete/update action decision.

### O372A-05 — Boolean, integer and timestamp compatibility

- Fence `dispatch_blocked` is PostgreSQL BOOLEAN.
- `user_answers` already declares native BOOLEAN fields; bind Python bool values there.
- Existing commercial DDL declares several flags as INTEGER, including reminder/task flags and subscription `auto_renew`. Bind integer 0/1 to those columns unless a separate migration changes their types.
- BIGINT counters and monetary fields must be range-checked before binding; never clamp or wrap.
- Keep existing commercial timestamp columns as TEXT for initial parity. Do not rely on lexicographic timestamp ordering until all writers/readers and legacy rows are proven to use a canonical UTC representation.
- Keep `expense_breakdowns.data_json` as TEXT for initial parity; JSONB is a separate schema and adapter change.
- Do not use a global bool/int or timestamp conversion that ignores the declared column contract.

### O372A-06 — Index design

Retain existing primary/unique keys and indexes. A query-driven index review should at least evaluate:

| Query family | Candidate index shape | Evidence/condition |
|---|---|---|
| Fence lookup/lock | PK `(user_id)` | Required exact per-user lock |
| Diagnostic history | `financial_snapshots(user_id, recorded_at DESC)` | Bounded newest-first history |
| Active task calendar | `action_tasks(user_id, status, due_at, created_at)` | Calendar and open/done projections |
| Task schedule history | `task_schedule_events(user_id, task_id, created_at, event_id)` | Ordered per-task history |
| Task reminder delivery | `task_reminders(enabled, next_at)` plus ownership lookup | Existing due scan; verify worker query plan |
| User reminder settings | PK `user_reminders(user_id)` | Exact user lookup |
| AI quota by period | `ai_usage(period, user_id)` | Global period aggregate currently filters by period |
| AI request owner/state | `ai_requests(user_id, status, period)` | Add only if matching production query plan/workload justifies it |
| Plan history | `action_tasks(user_id, status, plan_id, created_at)` | Validate against GROUP BY/order plan |

These are candidate shapes, not approved index DDL. Avoid duplicate indexes where an existing PK/unique/index already covers the access path. Validate with EXPLAIN on an isolated test database after schema and test-target approval; do not query production.

## 3. PostgreSQL migration and readiness boundaries

### 3.1 Migration artifact and receipt

Carry forward the approved migration-ledger direction:
- dedicated `schema_migrations` metadata table, separate from domain tables;
- stable, never-reused migration key;
- SHA-256 over exact immutable UTF-8/LF artifact bytes;
- monotonic resulting schema version;
- immutable successful receipt;
- same transaction for schema transition and receipt only where PostgreSQL DDL transaction semantics prove atomicity.

The exact PostgreSQL receipt DDL, trigger enforcement and runner locking/recovery still require a PostgreSQL-specific physical design review. Do not assume the SQLite trigger syntax or migration artifact can be copied to PostgreSQL.

### 3.2 Manual migration vs startup readiness

Migration must be an explicit, manually invoked operation against one exact approved target. Normal startup may only run a read-only readiness check. It must not create/alter tables, backfill fences, seed data, rewrite receipts or repair schema.

If required schema or migration receipts are missing/mismatched, readiness fails closed and protected USER_DATA/payment workflows remain unavailable.

### 3.3 Target approval

No target database was accessed for G372/G373. No target may be inferred from `DATABASE_URL`, `STORAGE_BACKEND`, Neon project/branch name or application configuration.

Before any future target inspection:
- owner identifies the exact isolated disposable PostgreSQL database;
- owner separately approves read-only metadata/aggregate inspection;
- exact hostname is allowlisted by the test harness;
- production credentials/host are prohibited;
- no new Neon/Infrlo environment is created without explicit approval.

Before any migration execution, the owner must separately approve the exact immutable artifact checksum, target identity, backup/recovery protocol and execution scope.

## 4. Owner decision register

The following decisions should be approved as a complete packet or explicitly revised before PostgreSQL DDL authoring:

| ID | Recommended choice | Boundary |
|---|---|---|
| O372A-01 | PostgreSQL fence uses BIGINT + BOOLEAN + TEXT with exact domain CHECK invariants | No SQL authoring/execution |
| O372A-02 | Bootstrap every candidate user to version-zero blocked; never auto-restore from legacy consent | No target read or data write |
| O372A-03 | New-user bootstrap + explicit consent grant are one USER_DATA transaction; legacy consent without fence remains blocked | No runtime implementation |
| O372A-04 | Layered constraints; FK candidates individually proven; RESTRICT/NO ACTION, no cascade | No FK/index DDL |
| O372A-05 | Per-column bool/integer mapping; preserve TEXT timestamps/JSON initially | No type migration/backfill |
| O372A-06 | Query-driven candidate indexes only; avoid duplicates | No index DDL |
| O372A-07 | PostgreSQL-specific migration ledger/runner/readiness review; startup readiness read-only | No runner implementation |
| O372A-08 | Exact isolated test target must be separately named and approved before inspection or execution | No Neon/Infrlo access |

Owner approval of these design choices would still not authorize:
- executable DDL or migration payload authoring;
- applying a migration or seeding fences;
- database/Neon/Infrlo access;
- PostgreSQL adapter/session/capability implementation;
- test authoring/execution, compilation or GitHub Actions;
- runtime backend switch, payment enablement, deployment, merge or PR workflow.

Those require separate gates.

## 5. Implementation dependency order after approval

1. Exact PostgreSQL schema artifact and constraint/index matrix.
2. Isolated target read-only schema/aggregate inspection, if a safe target is supplied and approved.
3. Migration runner/readiness implementation and migration acceptance tests.
4. PostgreSQL transaction session/factory with one connection, begin/commit/rollback/close tests.
5. Complete ten-capability builder; no partial capability exposure.
6. Fence + privacy/lifecycle adapters, then diagnostic/history, paid follow-up/reminders/expenses, then AI gates.
7. Full SQLite/PostgreSQL contract parity, concurrency, rollback, ownership and idempotency suite.
8. Separate production readiness review and backend activation approval.

The G371 implementation sequence remains unchanged: G373 is the PostgreSQL session/factory foundation, followed by G374-G378. This G372-A packet is a design/decision prerequisite and does not consume or renumber those implementation work packages.

## 6. Verification and non-actions

- Static repository source and prior design-document inspection only.
- No live PostgreSQL catalog, SQLite file, Neon or Infrlo accessed.
- No SQL executed; no DDL/migration artifact authored.
- No source code or tests changed.
- No tests, compile, Actions, Telegram/provider or AI request run.
- No production configuration, merge, PR or deployment changed.
- PostgreSQL USER_DATA remains not ready and must remain fail-closed.
