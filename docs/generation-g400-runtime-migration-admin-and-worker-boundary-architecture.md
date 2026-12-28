# G400 — Runtime, migration, administration and worker boundary architecture

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G371-G383, G395-G399-A/B/C
Scope: proposed source architecture and migration boundaries only. No code, DDL, grants, database access or runtime changes.

## 1. Status

**Status: PROPOSED_ARCHITECTURE — NOT OWNER-APPROVED — NOT AUTHORIZED FOR IMPLEMENTATION OR DATABASE OPERATIONS.**

G400 converts the findings from G382/G383 and G399-A/B/C into a staged architecture proposal. It is intentionally not an ADR marked Accepted: owner decisions about target, namespace, roles, backup and inspection remain open under G397.

The proposal preserves the existing product scope. It does not remove payments, AI, task tracking, reminders, admin recovery or ExternalOperation functionality. It separates responsibilities so that each can be implemented and verified without granting broad database powers to the normal bot process.

## 2. Current-state problem

The inspected source shows five responsibilities combined in one application process and one configured database identity:

1. normal Telegram user handlers;
2. payment, subscription, refund and cancellation workflows;
3. admin recovery/reconciliation commands;
4. reminder worker and expired-data cleanup;
5. schema creation, compatibility DDL and data backfill during startup.

Specific evidence:
- `main.py:main()` calls `init_db()` and `init_commercial_db()` before creating the Telegram Bot and starting workers;
- `commercial_storage.py` has 122 top-level functions, with typed UoW wrappers coexisting with direct `get_db()` SQL;
- `bot.py` and `commercial.py` actively call both typed UoW paths and direct SQL helpers;
- admin recovery handlers run inside the same `commercial.py` router/process as user-facing handlers;
- `reminder_worker` runs in the same process as polling, reads due rows, sends Telegram messages and advances schedule rows without a durable claim/lease protocol;
- PostgreSQL transaction session/factory exists, but PostgreSQL USER_DATA, payment, refund, subscription, ExternalOperation and readiness adapters do not.

A restricted runtime role will not work while startup performs DDL/backfills. A broad runtime role would defeat G378/G381 least-privilege intent. G400 proposes removing this conflict at the architecture boundary rather than weakening privileges.

## 3. Target architecture (proposed)

Separate the application into five execution responsibilities. They may initially remain in one repository, but their database capabilities and deployment identities must be explicit.

### 3.1 Migration/bootstrap command

Purpose:
- apply reviewed, immutable schema migrations;
- perform separately versioned and idempotent compatibility backfills;
- record migration receipts;
- expose a controlled recovery/rollback procedure.

Rules:
- invoked manually or by a separately authorized release operation, never as an implicit side effect of bot startup;
- uses a migration executor identity with narrowly defined ability to assume the approved schema owner only for the migration transaction;
- reads exact migration artifacts and verifies raw-byte checksums before execution;
- takes the migration lock and writes DDL plus ledger receipt atomically where PostgreSQL supports the required transaction semantics;
- never receives the Telegram bot token unless a migration specifically needs an external service (none should);
- does not accept or process user updates.

The current G374/G376/G395 artifacts and G376/G395 manifest chain remain immutable. Any new schema or changed artifact requires a new versioned migration and separate approval. G400 does not authorize creating one.

### 3.2 Normal application runtime

Purpose:
- process user-facing Telegram commands and callbacks;
- execute only typed application capabilities;
- call external providers outside DB transactions;
- preserve payment inbox/settlement, authorization-fence, idempotency and audit invariants.

Required startup behavior:
1. load and validate runtime configuration;
2. open a read-only readiness session;
3. verify the approved schema version and structural manifest;
4. verify runtime role ownership/membership/effective privileges;
5. fail closed if any check is unavailable or mismatched;
6. only then start Telegram polling.

Normal startup must not call schema-creating or schema-altering functions. The application role must not own schema objects and must not have CREATE/ALTER/DROP, migration-ledger write or owner-role privileges.

### 3.3 Administrative recovery responsibility

Purpose:
- review unresolved payment events and ExternalOperations;
- perform approved payment recovery/refund/cancellation reconciliation;
- review unresolved AI requests;
- write auditable operator decisions.

Two deployment choices remain open:

**Option A — isolated recovery worker/service (recommended for actual DB-role separation).**
- Admin commands create a validated, durable, auditable recovery request.
- A separate worker/service consumes only authorized requests.
- It uses a dedicated recovery identity with a narrow, reviewed capability set.
- Its credentials are not present in the normal user-facing bot process.
- It records operator identity, decision reason, evidence hashes and outcome.
- The worker never performs a provider-side action merely because a Telegram admin command was received; each operation follows the approved ExternalOperation workflow.

**Option B — typed admin capability in the same bot process.**
- Legacy direct SQL is replaced with explicit admin/recovery UoW capabilities.
- Telegram admin authorization and audit are enforced in the application.
- However, if the same process uses one PostgreSQL login, the database cannot distinguish ordinary handlers from admin command paths. This improves code boundaries but does not provide DB-credential isolation.

Recommendation: A if a separate deployment/worker can be operated safely. B is a transitional source architecture only and must not be described as database-level privilege isolation. Do not select either deployment without owner review of cost, operations and secret exposure.

### 3.4 Reminder worker

Purpose:
- select due reminders safely;
- authorize consent/entitlement;
- send Telegram messages;
- record outcome and schedule the next attempt.

Proposed durable delivery lifecycle:
1. In one short DB transaction, atomically claim one due reminder and persist a unique lease token, lease expiry, attempt number and delivery state.
2. Commit before calling Telegram.
3. Call Telegram outside the DB transaction.
4. On confirmed success, finalize using a compare-and-set predicate on reminder identity, lease token and attempt/fencing version.
5. On a definite pre-send failure, release or reschedule according to a bounded retry policy.
6. On ambiguous send outcome or expired in-flight lease, move to an explicit UNKNOWN/NEEDS_REVIEW state; do not assume the message was not delivered and automatically send again.

A lease prevents two live workers from concurrently claiming the same reminder. It does **not** create exactly-once Telegram delivery: a process can crash after Telegram accepts the message but before the DB records success. Telegram sendMessage does not provide an idempotency key in this workflow. The system must choose an explicit at-least-once/duplicate-risk policy or an at-most-once/possible-missed-reminder policy. G400 recommends conservative UNKNOWN handling for ambiguous sends rather than blind replay.

Schema design is still open. G349 identified additive changes to `user_reminders` and `task_reminders` as one candidate. A dedicated delivery/outbox table is an alternative. No DDL is authored or approved here.

The same durable claim/finalize pattern should be considered for the G395 `external_operation_notifications` table. G399-B found that the inspected SQLite adapter does not implement the repository protocol's `enqueue_notification` / `list_due_operations` surface. The table must either gain a real writer/claim/ack path or remain explicitly dormant until a separately approved schema decision; do not claim it is an operational outbox today.

### 3.5 Readiness responsibility

Readiness must be read-only and report independent typed results:
- migration ledger and expected schema version;
- G396 PostgreSQL 17 structural fingerprint;
- G381 role/membership/ownership/effective-privilege security result;
- Authorization Fence bootstrap/readiness result;
- target identity match.

Only the conjunction of all required matches can report database readiness. A structural match is not a security match; a security match is not proof of correct data bootstrap; none of them enables payments by itself.

## 4. Capability and module boundaries

### 4.1 Keep the existing typed capability design

Preserve the current transaction-purpose separation:
- USER_DATA;
- payment PREPARE/CLAIM/FINALIZE/RECONCILE;
- payment REFUND;
- payment inbox receive;
- subscription-update inbox receive;
- subscription-update application;
- subscription cancellation;
- read-only READINESS.

PostgreSQL adapters must implement the same behavioral contracts with PostgreSQL-specific row locks, conflict semantics, affected-row assertions and transaction boundaries. Do not mechanically port SQLite lock-order markers or placeholder syntax.

### 4.2 Add terms acceptance to a typed boundary

G399-C found that `accept_terms` and `has_accepted_terms` are active direct-SQL functions in the same module as USER_DATA wrappers.

Proposed boundary:
- add a narrowly typed terms-acceptance capability to USER_DATA (or a separately named purpose if owner/security review requires it);
- expose `accept_terms(user_id,version,accepted_at)` and `has_accepted_terms(user_id,version)` through that capability;
- preserve the exact accepted version and idempotent update semantics;
- ensure the final pre-checkout decision reads the required terms version through the typed capability;
- retain application-level validation of user identity and exact version;
- do not create or imply acceptance from merely displaying terms.

No implementation or schema change is authorized by this proposal.

### 4.3 Migrate direct SQL by domain, not by one giant rewrite

For each active legacy helper:
1. identify all handlers/workers/admin callers;
2. define the exact typed capability contract and transaction purpose;
3. implement a replacement without changing user-visible behavior;
4. add behavior, concurrency, rollback and error-path tests;
5. migrate one caller group at a time;
6. verify no remaining active callers;
7. only then deprecate/remove the direct helper.

Initial order:
- terms acceptance and privacy/subscription prechecks;
- reminder worker candidate/advance paths and expired expense cleanup;
- payment-event/admin-review/recovery/cancellation helpers;
- AI reconciliation/admin review;
- remaining plan/task/financial compatibility helpers.

No function should be removed solely because it is import-only in one file. Verify repository-wide reachability first.

## 5. Migration boundary and startup extraction

### 5.1 Separate three categories currently combined in startup

**Schema DDL**
- core `user_answers`, `diagnostic_progress`;
- 23 commercial tables and indexes;
- G374 Authorization Fence;
- G376 migration ledger;
- G395 ExternalOperation schema.

**Compatibility data backfills**
- task reminder rows copied from open action tasks;
- action task plan identifiers;
- subscription last-payment charge identifiers;
- money-column conversion and any other legacy data normalization.

**Runtime readiness**
- read-only verification only; no schema mutation or backfill.

Each schema change/backfill must have an explicit version, checksum, precondition, idempotency behavior, expected row-count/result evidence, failure behavior and recovery plan. Do not mix data backfills into an application's first startup.

### 5.2 Proposed command boundaries

Names are illustrative, not approved CLI interfaces:
- `python manage_db.py inspect`: read-only target/schema identity and readiness report;
- `python manage_db.py plan`: show pending migration keys/checksums and expected actions;
- `python manage_db.py migrate`: execute only after explicit release authorization;
- `python manage_db.py verify`: read-only post-migration ledger/structure/security verification;
- `python manage_db.py backfill <version>`: explicit versioned data backfill, separately authorized.

No command may infer the target from an ambient default URL. The target must be explicit, allow-listed and independently confirmed. Credentials are injected by deployment secret management and never written to Git or command output.

G400 does not implement these commands or authorize a target.

## 6. Database identity model

Proposed logical identities:
1. **schema/object owner:** NOLOGIN; owns approved schema objects;
2. **migration executor:** controlled login; may assume owner only for the migration operation under approved membership semantics;
3. **application runtime:** no object ownership, no schema DDL, no migration-ledger mutation, no access to recovery credentials;
4. **readiness inspector:** read-only access to the approved catalogs and application objects needed for checks;
5. **recovery executor:** only if Option A is selected; narrow audited access to recovery capability operations;
6. **out-of-band recovery administrator:** not present in worker environment and used only for emergency restore/ownership recovery.

Exact names, grants, membership edges and target schema remain undecided under G397. This logical list is not a GRANT manifest.

## 7. Data and payment safety invariants

- User data remains protected by Authorization Fence and explicit privacy consent.
- AI dispatch and answer delivery retain separate consent checks.
- Paid follow-up remains gated by current subscription and privacy consent.
- Payment inbox receipt is not payment settlement.
- Provider calls remain outside DB transactions.
- Payment, refund, subscription cancellation and ExternalOperation state transitions remain idempotent and evidence-based.
- Unknown provider outcomes are not converted into failures or retried blindly.
- Account close requires the exact cancellation receipt and preserves payment/audit evidence.
- Immutable ExternalOperation audit events and migration ledger receipts are not modified/deleted by runtime.
- Terms acceptance is explicit and versioned.
- Reminder delivery must define ambiguous-send behavior and not claim exactly-once.
- No live user data is copied to test fixtures.

## 8. Proposed incremental implementation sequence

| Generation | Scope | Gate before start |
|---|---|---|
| G401 | Terms acceptance capability contract and caller migration plan | Source-only approval; no DB work |
| G402 | Reminder delivery state/lease and outbox contract | Owner approval of additive schema direction |
| G403 | Startup DDL/backfill extraction design and command interface | Owner approval of migration process boundary |
| G404 | Direct admin/recovery SQL replacement contracts | Owner decision on same-process vs isolated recovery execution |
| G405 | PostgreSQL capability-builder parity and per-purpose adapter implementation plan | G397 target/namespace/role decisions and separate implementation approval |
| G406 | PostgreSQL migration runner/readiness implementation plan | Disposable PG17 target, backup/restore and implementation approval |

The exact generation numbering is organizational; it does not imply these scopes have been approved.

## 9. Verification plan (future)

Before any PostgreSQL production activation:
- unit tests for every typed capability and purpose allow-list;
- fake-driver tests for commit/rollback/unknown outcomes and resource cleanup;
- SQLite parity tests for preserved existing behavior;
- isolated PostgreSQL 17 integration tests for row locks, `FOR UPDATE SKIP LOCKED`, uniqueness, CAS/fencing, transaction rollback and trigger immutability;
- migration runner tests for checksum mismatch, predecessor mismatch, duplicate application and unknown commit reconciliation;
- readiness tests for target mismatch, namespace mismatch, owner/grant drift and unavailable catalogs;
- reminder concurrency/crash tests including send-success/DB-finalize-failure;
- admin authorization and audit tests;
- full test suite and a separate commercial-readiness review.

GitHub Actions quota constraints and the absence of an approved disposable PostgreSQL target mean these checks are not performed by G400.

## 10. Decision requests to preserve for owner review

No immediate choice is assumed. The following must be decided before the corresponding work:
- G397 O397-01..06: test target, exact identity, schema namespace, role names, recovery plan and read-only inspection permission;
- recovery deployment: isolated recovery service vs same-process capability-only boundary;
- reminder delivery policy for ambiguous send outcomes;
- reminder lease schema direction: existing-table additive fields vs dedicated delivery/outbox table;
- ExternalOperation notification outbox: implement the missing adapter path vs keep dormant pending separate schema decision;
- migration command deployment and operator authorization model.

## 11. Explicit non-actions

No code changed; no new tests authored or executed; no DDL or GRANT SQL; no Neon/PostgreSQL connection or catalog inspection; no database, branch, schema, role or credential created; no backup/restore; no migration runner, adapter, worker or outbox implemented; no runtime configuration or payment flags changed; no merge, PR or deployment.
