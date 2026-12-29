# G404 — Administrative recovery boundary and execution model decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G399-C, G400, G401, G402-A, G403 and current active-branch source snapshot
Scope: source-derived decision packet and operational boundary design only. No application code, tests, SQL/DDL, database access, role/grant changes or runtime changes.

## 1. Status and authority

**Status: DECISION_PACKET — OWNER DECISION REQUIRED — NOT AUTHORIZED FOR IMPLEMENTATION OR DATABASE OPERATIONS.**

G404 turns the G400 administrative-recovery alternatives into an explicit decision packet. It preserves all existing user, payment, refund, subscription, AI, reminder and operator-review functionality. It does not authorize implementation of a queue, worker, schema, role, credential, service deployment or command changes.

This packet does not approve:
- a Neon project, branch, database, schema, endpoint or connection;
- inspection or mutation of any Neon branch or database;
- PostgreSQL or SQLite schema artifacts, DDL, migrations, backfills or grants;
- creating a recovery queue/table or reusing an existing table for a different purpose;
- adding a second process, worker, bot poller, deployment or secret;
- changing admin Telegram commands, payment flags, BOT_TOKEN, DATABASE_URL or runtime configuration;
- payment/refund/cancellation execution, production activation, PR, merge or deployment.

## 2. Source facts and current risk

The source inventory in G399-C and the G400/G403 architecture review establish:

1. Admin recovery/reconciliation handlers are registered in the same `commercial.py` application process as ordinary user-facing handlers.
2. The inspected deployment uses one configured database backend/identity for these paths; no separate admin database credential or recovery service was established by the source review.
3. Active admin direct-SQL paths include payment-event review, payment recovery, orphan Star payment recording, refund review, subscription-chain/cancellation review and AI/ExternalOperation reconciliation.
4. Some of these operations perform multi-table writes and row locking. They are not merely read-only dashboards.
5. Typed payment/refund/cancellation capabilities coexist with legacy direct-storage helpers. The presence of a typed capability in one path does not prove that the corresponding admin/recovery path has migrated.
6. The G395 ExternalOperation schema includes an `external_operation_notifications` table, but G399-B found no corresponding SQLite adapter implementation for the notification writer/claim/ack methods. It is not an operational admin-command queue or a proven generic work queue.
7. Startup still performs schema DDL and data backfills (G382/G403). Runtime privilege reduction cannot be considered complete until startup mutation and active direct-SQL callers are separated.

The immediate risk is privilege coupling: if normal bot handlers and admin recovery run with the same database login, the database cannot distinguish their authority. Application-level Telegram admin checks do not create database-role isolation.

## 3. Decision to be made

Choose one of two deployment boundaries for administrative recovery.

### Option A — isolated recovery service/worker

Admin commands authenticate the operator and create a narrowly defined, durable recovery request. A separate recovery process consumes only requests that are valid, authorized and in an allowed state. The recovery process uses a dedicated database identity and has no Telegram polling responsibility.

**Advantages**
- Actual database-credential separation from normal user-facing handlers.
- Normal bot process does not possess the recovery database credential.
- Recovery worker can be independently paused, monitored, rate-limited and audited.
- A compromised ordinary handler cannot directly exercise the recovery role merely by reaching an admin code path.
- Supports a narrow permission manifest for reviewed recovery operations.

**Costs and risks**
- Additional process/deployment, secret distribution, monitoring and operational ownership.
- Requires a durable request/claim protocol, concurrency fencing and crash recovery.
- Requires a clear operator-to-request authorization proof and replay protection.
- A second service can introduce duplicate-consumer or stuck-request failure modes if claims and finalization are weak.
- If the service also needs Telegram, the bot token must not be copied casually; prefer a narrow authenticated internal interface or an explicitly designed notification boundary.

**Required invariants**
1. The admin handler verifies the Telegram actor against the configured operator allow-list and validates the requested action before recording it.
2. The durable request records a stable request ID, operation kind, target business identifier, requesting operator, bounded reason/reference, creation time, expiry and immutable request digest. It must not store bot tokens, database URLs, role passwords or raw provider secrets.
3. The worker revalidates the request state and allowed operation kind; it does not trust a Telegram callback payload as sufficient authority.
4. Claim is atomic and uses a unique lease token plus monotonically increasing fencing version. Stale workers cannot finalize.
5. External provider calls occur outside database transactions and only through the already approved ExternalOperation/payment workflow.
6. Before dispatch, the worker verifies current payment/event evidence, ownership, authorization fence, expected version and exact target operation.
7. Ambiguous provider outcomes transition to UNKNOWN/NEEDS_REVIEW; no blind replay.
8. Finalization is compare-and-set and records immutable audit evidence, actor, decision, evidence reference/hash and outcome.
9. Requests expire safely. Expiry is not proof that an external operation did not happen.
10. No arbitrary SQL, arbitrary table/column selector, free-form command or caller-supplied SQL is accepted.

**Important boundary:** Option A is a deployment and authority decision, not a permission to implement a queue or worker. The request store and exact transaction contract still need a separate schema and implementation approval.

### Option B — same-process typed administrative capability

Admin handlers remain in the existing Telegram bot process, but all active admin/recovery direct SQL is replaced with explicit, purpose-bound typed capabilities and service contracts. Admin authorization and operator audit are enforced before invoking those capabilities.

**Advantages**
- Lower deployment and operational complexity.
- Reuses the existing Telegram router, bot token and process supervision.
- Can remove ad hoc SQL and make allowed administrative operations explicit.
- A useful transitional step while the full PostgreSQL adapter set is being built.

**Costs and risks**
- Does not create database-level separation when the same process uses one PostgreSQL login.
- A defect or compromise in the normal bot process can potentially reach the same database credential and any admin capability available in that process.
- Fine-grained application capabilities reduce accidental misuse but do not constrain a stolen DB credential.
- A future move to a separate worker may still require extracting the same service contracts.

**Required invariants**
1. Every admin command uses a typed service/capability; no direct SQL remains in handlers.
2. Admin actor identity, allow-list decision, operation kind, target and bounded reason are validated server-side.
3. Every mutation has an explicit transaction purpose, ownership check, Authorization Fence behavior where applicable, concurrency predicate and idempotency key.
4. Provider calls remain outside DB transactions and are fenced by ExternalOperation.
5. Every result is auditable and unknown outcomes remain unresolved until positive evidence exists.
6. The shared runtime role is explicitly documented as shared authority; it must not be represented as isolated or least-privileged relative to admin operations.

**Important boundary:** Option B improves code structure but cannot satisfy a requirement for database-enforced separation between ordinary and recovery authority.

## 4. Comparison

| Criterion | Option A: separate worker | Option B: same process |
|---|---|---|
| DB credential isolation | Yes, if secrets and deployment are truly separate | No |
| Deployment complexity | Higher | Lower |
| Durable request/claim lifecycle | Required | Not required for synchronous handler path, but operation workflows still need durable state |
| Failure isolation | Better | Shared process failure domain |
| Auditability | Strong request-to-execution chain | Strong only if consistently implemented in typed services |
| Operational cost | Additional service and monitoring | Minimal additional infrastructure |
| Least-privilege objective | Supports distinct DB grants | Cannot separate admin grants from normal runtime grants |
| Transitional usefulness | Long-term target | Useful intermediate migration boundary |

## 5. Recommendation

**Recommend Option A as the target architecture** because the project has an explicit PostgreSQL least-privilege objective (G378/G381) and active admin recovery paths currently share the normal bot process/database identity.

Option B is acceptable only as a clearly labelled transitional architecture if the owner prioritizes near-term simplification and accepts that it is not database-role isolation. It must not be used to claim that the normal runtime identity is unable to perform admin recovery.

A staged route is possible without discarding either option:
1. First define typed admin service contracts and remove direct SQL from handler functions.
2. Keep the same process temporarily only if its shared privilege is explicitly accepted and no production least-privilege claim is made.
3. Extract the already-defined services behind a durable request boundary.
4. Introduce a separate worker and distinct recovery identity only after its schema, role and deployment are independently approved and tested.
5. Revoke admin/recovery permissions from the normal runtime role only after all active callers and startup mutation have been reconciled.

This sequence does not imply that Option B is already approved or that the current application is safe for restricted PostgreSQL credentials.

## 6. Recovery request model — design constraints, not a schema

If Option A is selected, the request record should be a command envelope, not a second payment ledger.

Minimum logical fields:
- `request_id`: stable opaque identifier;
- `request_kind`: closed allow-list of recovery actions;
- `subject_kind` and `subject_id`: exact payment, event, subscription chain, AI request or ExternalOperation identifier;
- `requested_by`: authenticated Telegram operator ID;
- `reason_code`: bounded enumerated reason, with optional short sanitized note;
- `request_digest`: canonical digest over immutable request fields;
- `state`: PENDING, CLAIMED, DISPATCHING, SUCCEEDED, FAILED_DEFINITE, UNKNOWN, NEEDS_REVIEW, REJECTED or EXPIRED;
- `lease_token`, `lease_expires_at`, `fencing_version`, `attempt_count`;
- `created_at`, `expires_at`, `updated_at`;
- `result_reference` and bounded `error_category`, not raw provider payloads.

The exact state set, whether a distinct audit table is needed, retention, privacy classification and relation to existing ExternalOperation audit records remain unresolved. Do not implement this model or create DDL from this conceptual list.

The request record must not become a duplicate payment ledger. Payment facts remain in the existing payment/event/ExternalOperation records. The request records the operator's intent and the controlled execution lifecycle.

## 7. Relationship to existing ExternalOperation

ExternalOperation remains the authority for an external side effect, not a generic admin task queue.

For any recovery request that can trigger a provider-side action:
1. Validate the admin request.
2. Resolve the exact existing payment/event/chain evidence.
3. Create or claim the appropriate ExternalOperation using its established identity and fencing rules.
4. Perform the provider call outside the DB transaction.
5. Finalize only from positive provider evidence.
6. If evidence is incomplete or outcome ambiguous, mark the operation for review and keep the request unresolved.

Do not create a second ExternalOperation for the same real-world action, manufacture a CLAIMED/RUNNING operation to adopt an old unresolved record, or treat absence from history as proof of no effect. Preserve the previously approved refund and cancellation invariants.

The G395 `external_operation_notifications` table is not approved as the request queue. G399-B identified a missing SQLite notification adapter path; its intended delivery protocol is distinct and remains unresolved.

## 8. Neon tooling and safety posture incorporated from the supplied setup guide

The supplied Neon agent-setup link resolves to the official Neon documentation for connecting an AI agent. The current workspace already exposes the Neon integration tools and has the `neon` and `neon-postgres` skills available; therefore a duplicate installation or a second MCP connection is not required for this work.

The official Neon MCP documentation warns that the server has broad database-management capabilities and recommends MCP for development/testing only, not production environments. It also recommends reviewing every requested action and limiting access server-side.

For this project, the operational rules are:
- Do not connect an agent MCP session to production data.
- Prefer read-only access for discovery and schema review.
- If a future isolated test target is explicitly approved, scope the integration to that one project and, where possible, to a dedicated least-privilege Postgres role.
- Suppress secrets in tool results; never copy connection strings, role passwords or tokens into chat, repository files or logs.
- Do not rely only on model-side confirmation prompts: use server-side read-only/project/role restrictions because programmatic tool execution may not show every individual action prompt.
- Use the existing Neon integration only for the specific approved task. The current G404 work requires no Neon API call, target inspection or database connection.
- Neon CLI guidance is not directly actionable in this phone-only workflow without a user-controlled terminal and authenticated local workspace. Do not ask the user to install CLI tooling merely to complete this source-only design step.

This tooling guidance does not select a Neon project/branch/database/schema, authorize inspection, create a test branch, or authorize SQL execution.

## 9. Owner decision packet

The owner should decide:

**D404-01 — Administrative recovery execution boundary**
- A: separate recovery worker/service with dedicated database identity (recommended).
- B: same-process typed admin capability as a transitional design, explicitly accepting no DB credential isolation.

**D404-02 — Transitional phase**
- If A is selected, may typed admin service contracts be implemented first in the existing repository before the separate worker is deployed?
- This would authorize only the specifically scoped source-code work later described in a separate implementation request; it would not authorize schema, DB or deployment work.

**D404-03 — Request persistence**
- If A is selected, authorize a separate design packet for the durable recovery-request schema and lifecycle, or require a non-database queue design review first.
- No existing table is assumed reusable.

No retention duration is proposed here. Payment and audit evidence retention, personal-data minimization and unresolved-operation preservation require a separate legal/privacy decision. UNKNOWN and NEEDS_REVIEW evidence must not be deleted by ordinary cleanup.

## 10. Required validation before implementation

Regardless of the option, implementation planning must include:
- repository-wide caller inventory for every admin/recovery helper, including callback registration and worker reachability;
- exact allow-list and operator identity source;
- action-by-action capability contracts and allowed state transitions;
- proof that no admin handler retains direct SQL after migration;
- tests for unauthorized actor, forged target, duplicate request, concurrent claim, stale lease, wrong evidence, duplicate provider event, ambiguous provider result, commit outcome unknown, audit failure and recovery retry;
- negative tests proving that user-facing runtime cannot invoke unapproved recovery actions;
- PostgreSQL 17 adapter parity and isolated integration tests before any production-role change;
- operational runbook, monitoring, pause/kill switch and manual review process;
- separate security review of Neon project scope, role ownership, grants and secret distribution.

No implementation or tests are included in G404.

## 11. Explicit non-actions

During G404:
- no application code or tests were changed;
- no SQL, DDL, migration manifest or grant was authored;
- no Neon project, branch, endpoint, role or database was inspected or modified;
- no connection string, token or password was requested or exposed;
- no worker, service, bot poller or deployment was created;
- no Telegram command, payment flag, runtime setting or production data was changed;
- no migration, backfill, payment, refund, cancellation, merge, PR or deployment was performed.

## 12. Next dependency

After the owner selects D404-01, the next safe source-only step is to define the selected administrative service boundary and its caller migration sequence. If Option A is selected, prepare a separate recovery-request lifecycle/schema decision packet before authoring any migration or implementation. If Option B is selected, document explicitly that DB privilege isolation remains unsatisfied and continue typed-capability migration without claiming otherwise.
