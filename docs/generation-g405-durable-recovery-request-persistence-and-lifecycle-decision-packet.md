# G405 — Durable recovery-request persistence and lifecycle decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: G404-A owner decision record
Status: DESIGN / OWNER DECISION PACKET — NOT APPROVED FOR IMPLEMENTATION.

## 1. Purpose and scope

G404-A accepts a separate administrative recovery worker with a dedicated PostgreSQL database identity. G405 addresses the next unresolved design question: how the Telegram bot submits an authenticated recovery request to that worker, and how the request is durably claimed, executed, audited and reconciled.

This is a source-derived architecture decision packet only. It does not add application code, tests, SQL/DDL, migrations, queues, roles, credentials, Neon access, worker deployment or runtime configuration.

The design must preserve all existing payment, refund, subscription, AI, ExternalOperation and operator-review behavior. It must not turn the request queue into a second payment journal.

## 2. Current source constraints carried forward

The G399-B/G399-C and G400/G404 source inventories establish:
- administrative review and recovery paths currently live in the Telegram bot process;
- active legacy direct-SQL paths coexist with typed capabilities;
- ExternalOperation is the authority for external side effects, but its notification table is not an implemented generic admin queue;
- SQLite notification writer/claim/ack methods were not found in the inspected adapter;
- startup still performs schema DDL and data backfills;
- PostgreSQL USER_DATA adapters and a final least-privilege caller inventory remain incomplete.

Consequently, no existing table is assumed reusable as a recovery-request queue. In particular, do not repurpose `external_operation_notifications`, payment events, ExternalOperation audit events or payment records.

## 3. Communication and persistence alternatives

### P1 — PostgreSQL-backed durable request inbox

The bot validates the operator and writes a bounded request envelope into a dedicated request store. The separate recovery worker reads and claims requests using its own narrowly scoped database identity. A dedicated submission boundary is needed so the bot can submit requests without receiving recovery execution privileges.

Advantages:
- one transactional authority for request state, claims, expiry and audit references;
- durable claim and fencing semantics can use PostgreSQL transactions and row-level locking;
- request creation can be atomic with its own immutable audit record;
- operational state is inspectable and recoverable using read-only tooling.

Costs / constraints:
- requires a new schema artifact, migration and a specific privilege design;
- if the bot receives direct INSERT/UPDATE access to the same table, its rights must be limited to submission fields and cannot include execution/claim/finalization;
- ordinary runtime must not own the table or have DDL rights;
- separate DB roles do not by themselves enforce column-level workflow transitions; carefully designed SQL functions, constrained grants or a narrow internal submission API may be needed;
- current startup DDL/backfills and direct SQL paths must be separated before runtime least privilege is claimed.

### P2 — External queue/broker

The bot submits a signed, bounded message to a separate durable broker; the worker consumes it and persists the authoritative request and execution lifecycle in PostgreSQL.

Advantages:
- no recovery-table write permission is needed by the bot;
- producer and consumer credentials can be separated at the transport layer;
- broker can provide buffering and delivery controls.

Costs / constraints:
- adds an external service, credentials, availability and potentially recurring cost;
- broker delivery is generally at-least-once, so deduplication and idempotent request ingestion are mandatory;
- broker acknowledgement and database commit are not one atomic transaction; crash windows require inbox deduplication and reconciliation;
- broker message must not become the authoritative payment/refund ledger;
- additional infrastructure is not justified until a concrete need is established.

### P3 — Direct worker HTTP/API submission

The bot sends a request to an authenticated private API hosted with the recovery worker. The API validates the signed request and stores it in the worker's PostgreSQL request store.

Advantages:
- bot does not need the recovery DB credential;
- narrow request schema and rate limits can be enforced at the service boundary;
- no separate broker required for the initial architecture.

Costs / constraints:
- the API must be durably idempotent and return success only after the request and its audit record commit;
- network timeouts create an ambiguous submission result; caller must retry with the same stable request ID and digest;
- requires internal service authentication, TLS, secret rotation, rate controls and monitoring;
- API availability becomes part of the admin recovery path.

## 4. Recommended staged design

Recommend P3 as the initial submission boundary, backed by P1 PostgreSQL persistence inside the recovery service.

The Telegram bot sends an authenticated request to a private recovery API. The API validates a closed request schema and inserts the durable request envelope. The worker loop may be part of the same separately deployed recovery service, but request handling and execution must remain distinct code paths and permissions. If load or buffering later requires a broker, add P2 without changing the authoritative request identity or PostgreSQL lifecycle.

This recommendation minimizes infrastructure while preserving DB credential separation. It does not mean the service or API already exists.

## 5. Request envelope contract

The logical request envelope should contain only:
- stable opaque `request_id` generated by the bot before network submission;
- closed `request_kind` enum;
- exact `subject_kind` and opaque `subject_id`;
- authenticated `requested_by` operator identifier;
- bounded `reason_code` enum and optional sanitized note with strict length limit;
- canonical `request_digest` over immutable request fields;
- `created_at` and bounded `expires_at`;
- request schema version.

It must not contain:
- BOT_TOKEN, DATABASE_URL, role passwords, API keys or bearer tokens;
- raw Telegram update payloads or raw provider responses;
- card/bank credentials or other payment secrets;
- arbitrary SQL, table/column names or executable expressions;
- unnecessary personal or financial details copied from payment records.

The subject reference points to authoritative existing records. It does not duplicate their contents.

## 6. Proposed lifecycle

The request lifecycle is distinct from ExternalOperation:

`PENDING → CLAIMED → EXECUTING → SUCCEEDED`
`PENDING → REJECTED | EXPIRED`
`CLAIMED → PENDING` only when lease expiry proves no execution boundary was crossed
`CLAIMED → NEEDS_REVIEW` when claim/worker state is malformed or execution may have started
`EXECUTING → FAILED_DEFINITE | UNKNOWN | NEEDS_REVIEW`
`UNKNOWN → SUCCEEDED | FAILED_DEFINITE | NEEDS_REVIEW` only after positive evidence and explicit reconciliation
`NEEDS_REVIEW → SUCCEEDED | FAILED_DEFINITE | REJECTED` only through audited operator resolution backed by evidence

The exact state names and allowed transitions require owner approval. Do not equate request state with ExternalOperation state.

### Claim and fencing

- claim is a single atomic transaction;
- claim assigns a random lease token, monotonically increasing fencing version, expiry and attempt count;
- worker must re-read and validate the immutable digest, request kind, expiry, operator authorization proof and exact target;
- all writes are compare-and-set against request ID, lease token and fencing version;
- stale workers cannot finalize;
- lease expiry alone is not proof that no provider action occurred.

### Execution boundary

Before a provider-side effect:
1. revalidate the request and operator authorization;
2. resolve current authoritative payment/event/subscription/ExternalOperation evidence;
3. reserve or claim the existing ExternalOperation using its established identity and fencing rules;
4. commit the transition indicating execution may begin;
5. perform the provider call outside the database transaction;
6. finalize only from positive provider evidence;
7. record the request result in a separate transaction with a CAS predicate.

The request record does not authorize a new external side effect by itself. Existing payment/refund/cancellation capabilities remain authoritative.

### Idempotency and ambiguous submission

- The bot generates request_id once and reuses it on every retry.
- The API accepts a duplicate only if request_id and request_digest match exactly; otherwise it returns a conflict.
- A lost API response after commit must not create a second request.
- A same-ID request with changed operator, action, subject or reason is a conflict.
- API response must distinguish committed, definite rejection and unknown submission outcome.
- The bot must not tell the operator that a request was queued unless durable commit is confirmed.

## 7. Identity, authentication and authorization

- Telegram actor ID is authenticated by the bot update context, not accepted from arbitrary callback data.
- The bot verifies the configured operator allow-list before signing/submitting.
- The recovery API authenticates the bot service using a dedicated rotating service credential or equivalent mutually authenticated channel; never reuse DATABASE_URL or BOT_TOKEN as the internal API secret.
- The worker verifies request signature/digest, schema version, request kind allow-list, expiry, subject format and current state.
- Worker authorization is independent from caller-supplied role labels.
- Service credentials are separate from Neon DB credentials and must be redacted from logs.
- The worker's DB role has no schema ownership, migration-ledger write, arbitrary DDL or general-purpose table access.
- Exact roles, grants, signing mechanism, key rotation and secret storage remain open.

## 8. Relationship to ExternalOperation

The request inbox is an operator-intent and orchestration record. ExternalOperation remains the authority for an external side effect. A request can reference an existing ExternalOperation but must not clone it.

Do not:
- create a second ExternalOperation for the same real-world effect;
- manufacture CLAIMED/RUNNING records to adopt unresolved legacy work;
- infer NO_EFFECT from missing history;
- replay UNKNOWN or NEEDS_REVIEW automatically;
- let request success override a conflicting payment/event ledger.

Preserve prior approved refund/cancellation rules, including positive evidence requirements and manual review of legacy unresolved records.

## 9. Audit and privacy

Audit should link:
- request ID and immutable digest;
- authenticated operator ID and allow-list decision;
- action kind and exact subject reference;
- worker/service version and execution attempt;
- ExternalOperation reference, where applicable;
- evidence reference/hash and final decision;
- timestamps and bounded error category.

Do not store raw provider payloads, tokens, full SQL, financial narratives or unbounded exception strings. Audit append-only guarantees, retention, privacy classification, deletion exceptions and export requirements remain unresolved. UNKNOWN and NEEDS_REVIEW records must not be removed by ordinary cleanup.

## 10. Failure matrix

| Failure | Required behavior |
|---|---|
| API request rejected before commit | Definite rejection; bot may show failure |
| API commits but response is lost | Retry same request ID/digest; return existing committed request |
| Duplicate same ID and digest | Return existing request status; do not create another |
| Same ID with different digest | Conflict and security audit |
| Worker crashes before claim | Request remains PENDING |
| Worker crashes in CLAIMED before execution boundary | Reclaim only after lease expiry and proof no execution began |
| Worker crashes after execution boundary | UNKNOWN/NEEDS_REVIEW; no automatic replay |
| Provider timeout/connection loss | UNKNOWN; reconcile with positive evidence |
| DB commit outcome unknown | Re-read authoritative request and operation state; no duplicate execution |
| Stale worker returns late | CAS rejects stale finalization |
| Audit write fails | Do not report successful completion; fail closed or retain unresolved state |
| Request expires | EXPIRED only if execution never began; otherwise unresolved/review |

## 11. Neon setup and operational constraints

Neon agent setup documentation indicates that the current workspace already has the Neon integration and installed Neon skills; no second MCP connection is required. This is not a claim that the user's phone has a Neon CLI or that local terminal setup is complete.

Neon's official MCP guidance warns that MCP has broad management capabilities and recommends development/testing use rather than production connections. It documents read-only mode, project scoping, limited database roles and secret redaction. For any future explicitly approved inspection, use the narrowest server-side scope and read-only access. Do not connect this agent to production data or retrieve privileged connection strings for this design task.

Official references:
- https://neon.com/docs/ai/agent-setup
- https://neon.com/docs/ai/neon-mcp-server
- https://neon.com/docs/security/security-checklist

No Neon tool was called during G405.

## 12. Owner decisions required

**D405-01 — Submission transport**
- P1 direct database submission with constrained bot permissions;
- P2 external broker;
- P3 private authenticated API backed by PostgreSQL (recommended).

**D405-02 — Request identity**
- accept stable request_id + immutable digest, with same-ID exact retry returning existing status (recommended).

**D405-03 — Execution semantics**
- at-most-once after execution boundary; ambiguous results never auto-replayed (recommended and consistent with existing ExternalOperation rules).

**D405-04 — Request retention**
- specify retention only after legal/privacy review; UNKNOWN/NEEDS_REVIEW are preserved and excluded from ordinary cleanup.

**D405-05 — Operator authentication**
- use Telegram actor identity verified by bot allow-list plus dedicated service authentication to recovery API (recommended); exact signing/key rotation design remains separate.

No approval is implied by these recommendations. Implementation, schema, SQL/DDL, DB inspection, roles/grants, secrets, service deployment and runtime changes require separate authorization.

## 13. Explicit non-actions

No application code, tests, SQL/DDL, migration artifact, database/Neon inspection, branch creation, role/grant/credential change, queue, API, worker, Telegram polling, runtime config, payment flag, provider action, PR, merge or deployment was performed.

## 14. Next dependency

Owner decisions D405-01 through D405-05 are required before any schema or implementation packet. The next safe activity after those decisions is to formalize the selected request persistence and security contracts, then separately seek approval for a narrowly scoped source-only implementation. PostgreSQL target selection and schema/role approvals remain independent gates.
