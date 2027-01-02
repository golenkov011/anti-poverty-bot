# G406 — Recovery API, durable request and worker security contract

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: G405-A owner decision record
Status: DESIGN CONTRACT ONLY — NOT AUTHORIZED FOR IMPLEMENTATION.

## 1. Purpose and approved decisions

G406 formalizes the API and worker boundary selected in G404-A and G405-A:
- isolated recovery service with a dedicated database identity;
- private authenticated API as the bot submission path;
- stable request ID plus immutable canonical digest;
- at-most-once behavior after the committed execution boundary;
- no automatic replay of ambiguous effects;
- Telegram actor allow-list plus independent bot-to-service authentication;
- retention duration deferred to legal/privacy review.

This is a contract and threat-boundary document. It does not create an API, worker, queue, schema, SQL/DDL, tests, credentials, Neon resources or deployment.

## 2. Trust boundaries

### Ordinary Telegram bot
Trusted only to:
- derive Telegram actor ID from the authenticated update context;
- enforce the configured operator allow-list;
- validate the closed operator action input;
- create one stable request ID and canonical request digest;
- submit the exact envelope to the private API.

It is not trusted with recovery database credentials, worker leases, execution state transitions or arbitrary recovery authority.

### Private recovery API
Trusted to:
- authenticate the bot service independently of Telegram actor authentication;
- validate and normalize the request envelope;
- enforce request ID/digest idempotency;
- durably persist request plus initial audit event;
- acknowledge acceptance only after commit is known successful;
- expose a narrowly scoped status lookup for the same request identity.

It must not execute provider-side payment/refund/cancellation effects in the HTTP request handler.

### Recovery worker
Trusted to:
- claim eligible requests atomically;
- validate request digest, schema version, expiry, action allow-list and authoritative target evidence;
- invoke only approved typed recovery capabilities and existing ExternalOperation workflows;
- finalize request state using lease/fencing compare-and-set;
- keep ambiguous work unresolved for evidence-based reconciliation.

It must not poll Telegram or expose arbitrary SQL execution.

### PostgreSQL
Authoritative for durable request lifecycle and its audit references. It is not a replacement for existing payment/event/ExternalOperation records.

## 3. Logical API contract

The following paths are proposed private service routes, not implemented endpoints:

### Submit
`POST /internal/v1/recovery-requests`

Request:
- `requestId`: opaque UUID generated once by the bot;
- `schemaVersion`: fixed positive integer;
- `requestKind`: closed allow-list enum; exact action values are not yet approved;
- `subjectKind`: closed enum paired with requestKind;
- `subjectId`: opaque identifier validated for the corresponding subject kind;
- `requestedBy`: Telegram numeric actor ID represented as a canonical decimal string;
- `reasonCode`: closed enum; no arbitrary free-form command;
- `reasonNote`: optional sanitized short note with strict maximum length and no secrets;
- `createdAt`: canonical UTC timestamp;
- `expiresAt`: canonical UTC timestamp bounded by server policy;
- `requestDigest`: SHA-256 digest of canonical immutable fields, excluding the digest field itself.

The service derives authenticated service identity from the transport credential, never from a caller-supplied JSON role or actor field.

Success response is returned only after durable commit:
- `201 Created`: new request committed;
- `200 OK`: same request ID and same digest already exists; return existing current state;
- `409 Conflict`: same request ID exists with a different digest;
- `400/422`: malformed or semantically invalid request;
- `401/403`: service authentication or authorization failure;
- `503`: service cannot establish a definite commit result; caller must retry the exact same request ID and digest, not create a new request.

A transport timeout is an unknown submission outcome. The bot must retain and retry the original request identity.

### Status
`GET /internal/v1/recovery-requests/{requestId}`

- Requires the same service authentication.
- Returns only the request status and bounded non-sensitive metadata needed by the submitting bot.
- Does not expose database rows, raw evidence, provider payloads, worker lease tokens, credentials or internal stack traces.
- A not-found result after an ambiguous submit does not authorize creating a new request ID; retry the original submit with the same digest.

No public Internet exposure is approved. Private network placement, ingress allow-list and transport termination remain deployment decisions.

## 4. Canonical request identity

The digest is calculated from a versioned canonical serialization of immutable request fields:
- request ID;
- schema version;
- request kind and subject kind/ID;
- requesting operator;
- reason code and sanitized note;
- creation and expiry timestamps.

Canonicalization must define UTF-8 encoding, field order, null handling, timestamp normalization, string normalization policy and exact hash algorithm. SHA-256 is proposed. Digest version is bound to schemaVersion.

Mutable lifecycle fields such as state, lease, attempt count, result and updatedAt are excluded.

The server independently recomputes the digest. It does not trust a digest supplied by the bot without recomputation. Same ID plus same recomputed digest is an idempotent replay. Same ID plus any immutable field difference is a conflict and security audit event.

A digest is an integrity/idempotency mechanism, not authentication. API service authentication remains independent.

## 5. Request state model

Request states are separate from ExternalOperation states.

| State | Meaning | Automatic action |
|---|---|---|
| PENDING | Durable request accepted, not yet claimed | Eligible for claim if not expired |
| CLAIMED | Worker owns a lease; execution boundary not crossed | Reclaim only after safe expiry proof |
| EXECUTING | Committed marker says external execution may have begun | Never auto-replay |
| SUCCEEDED | Requested administrative workflow completed with positive evidence | Terminal |
| FAILED_DEFINITE | Definitive no-effect failure established | Terminal or new separately authorized request |
| UNKNOWN | Outcome cannot be established | Reconcile only |
| NEEDS_REVIEW | Invariant, evidence, lease or persistence conflict | Manual evidence-based review |
| REJECTED | Request failed authorization/schema/business preconditions before execution | Terminal |
| EXPIRED | Request expired before execution boundary | Terminal |

Permitted transitions:
- PENDING → CLAIMED, REJECTED, EXPIRED;
- CLAIMED → EXECUTING, PENDING only when the system proves execution never began, or NEEDS_REVIEW;
- EXECUTING → SUCCEEDED, FAILED_DEFINITE, UNKNOWN, NEEDS_REVIEW;
- UNKNOWN → SUCCEEDED or FAILED_DEFINITE only with positive evidence and audited reconciliation; otherwise NEEDS_REVIEW;
- NEEDS_REVIEW → SUCCEEDED, FAILED_DEFINITE or REJECTED only through an authorized, audited resolution supported by evidence.

No transition may be inferred solely from lease expiry, missing provider history or an absent database row.

## 6. Claim, lease and fencing contract

A worker claim must be atomic in one database transaction:
1. select an eligible PENDING request under concurrency-safe locking;
2. validate not expired and not previously claimed/executed;
3. assign an unpredictable lease token;
4. increment a monotonically increasing fencing version;
5. set lease expiry and increment attempt count;
6. append an audit event;
7. commit.

Every subsequent worker-owned mutation includes request ID, exact lease token and fencing version in its compare-and-set predicate. A stale worker cannot finalize after a newer claim.

A CLAIMED lease can be reclaimed only if the committed state proves the execution marker was never written. Once EXECUTING is committed, lease expiry means UNKNOWN/NEEDS_REVIEW, never automatic retry.

Lease duration, heartbeat policy, worker concurrency and clock-skew tolerance require operational tuning and tests before implementation.

## 7. External execution boundary

For an action that can cause an external side effect:
1. validate request and operator authorization evidence;
2. resolve exact authoritative payment/event/subscription/chain/ExternalOperation records;
3. verify ownership, Authorization Fence, expected versions and all operation-specific invariants;
4. reserve or claim the existing ExternalOperation using its established identity and fencing rules;
5. commit request state EXECUTING before the external call;
6. invoke provider outside all database transactions;
7. classify result as positive success, definitive no-effect, or ambiguous;
8. finalize ExternalOperation under its own established rules;
9. finalize request state with a separate fenced transaction and append audit evidence.

If step 8 succeeds but step 9 fails or has an unknown commit outcome, do not repeat the provider call. Reconcile both durable records from positive evidence.

The request workflow must not create a second ExternalOperation for the same real-world effect, manufacture a CLAIMED/RUNNING record to adopt legacy unresolved work, or interpret absence of history as NO_EFFECT.

## 8. Authentication and authorization

Two independent checks are required:

1. **Operator authorization:** bot derives Telegram actor ID from update context and checks the configured operator allow-list. A user-supplied actor ID or callback field is not authoritative.
2. **Service authentication:** bot authenticates to the private recovery API with a dedicated service credential or mutually authenticated channel. It must not reuse BOT_TOKEN, DATABASE_URL or a Neon password.

The API validates service identity, request schema and request digest. The worker independently validates request kind, expiry, immutable fields, actor reference and allowed operation.

Exact choice among mTLS, signed requests or a short-lived service token, key rotation, secret storage, replay window and ingress network policy remain unresolved. Do not select or generate credentials in this document.

## 9. Database privilege boundary

Minimum logical identities:
- ordinary bot runtime: no recovery DB credential and no direct recovery execution rights;
- recovery API intake: only the minimum permission to persist a new request and its initial audit event, plus read the idempotent status needed for retries;
- recovery worker: only the request claim/finalize operations and the reviewed business capabilities required for approved recovery actions;
- migration executor: separately controlled schema ownership/migration permissions;
- out-of-band recovery administrator: emergency access, not embedded in application runtime.

Separating API-intake and worker database identities is recommended as a stronger defense-in-depth boundary, even if they are deployed as components of one recovery service. Whether to require two logins or one dedicated recovery login with constrained code paths remains an explicit owner/security decision. No role names, grants or ownership are selected.

The normal runtime must not own schema objects, write migration ledgers or run DDL/backfills at startup. G382/G383/G403 and G399-C remain blockers to claiming PostgreSQL least-privilege readiness until reconciled.

## 10. Audit and privacy

Every lifecycle mutation should append an audit event containing:
- request ID and immutable digest;
- actor ID and allow-list decision reference;
- service identity and worker version;
- transition, attempt and fencing version;
- operation/ExternalOperation reference where applicable;
- evidence reference/hash and bounded outcome/error category;
- timestamp.

Do not store raw Telegram update payloads, provider responses, tokens, database URLs, SQL, stack traces or unnecessary financial narratives.

Retention duration, deletion exceptions, privacy classification, legal basis and export procedure remain unresolved. UNKNOWN and NEEDS_REVIEW records are not eligible for routine cleanup.

## 11. Failure and recovery semantics

| Failure window | Required outcome |
|---|---|
| Bot fails before submit | No request exists; operator can initiate a new intent |
| API rejects before commit | Definite rejection |
| API commits but response is lost | Retry same ID/digest; return existing request |
| Same ID, different digest | Conflict; no execution |
| API commit outcome unknown | No success claim; retry exact same ID/digest |
| Worker crashes before claim | PENDING remains eligible |
| Worker crashes in CLAIMED, no execution marker | Reclaim only after lease expiry and proof no dispatch began |
| Worker crashes after EXECUTING commit | UNKNOWN/NEEDS_REVIEW; no automatic replay |
| Provider timeout or connection loss | UNKNOWN pending evidence reconciliation |
| ExternalOperation finalized, request finalization uncertain | Reconcile both; never repeat provider call |
| Stale worker responds late | Fencing CAS rejects stale write |
| Audit persistence fails | Fail closed; do not report success; preserve unresolved operation |
| Request expires before execution | EXPIRED |
| Request expires after execution marker | Remain UNKNOWN/NEEDS_REVIEW, not EXPIRED |

## 12. Observability and operations

Required before deployment:
- separate health/readiness endpoints that reveal no secrets or personal data;
- metrics for pending age, claim age, unknown/review counts, rejected requests and worker errors;
- structured logs with request ID, state transition and bounded error category only;
- operator-visible pause/kill switch for new claims and a separate safe shutdown for in-flight work;
- manual review runbook and evidence checklist;
- alerting for stuck CLAIMED/EXECUTING, rising UNKNOWN/NEEDS_REVIEW, audit failures and database unavailability;
- backup/restore and recovery exercises on a disposable target;
- no second Telegram poller and no BOT_TOKEN in the recovery service by default.

No monitoring, service, endpoint or deployment is created by G406.

## 13. Unresolved decisions and gates

1. Exact request kinds and allowed subject kinds, mapped to existing admin handlers.
2. Exact authentication mechanism, key rotation and private network policy.
3. Whether API intake and worker use two separate PostgreSQL logins.
4. Exact PostgreSQL provider/project/branch/database/schema and disposable PG17 target.
5. Schema DDL, indexes, constraints, append-only audit model and migration runner.
6. Retention and legal/privacy review.
7. Full PostgreSQL adapter/caller parity and removal of startup DDL/backfills.
8. Test strategy: concurrency, duplicate submit, stale lease, commit unknown, provider ambiguity, audit failure, role-denial and PostgreSQL 17 integration.
9. Backup, restore, monitoring, pause/kill and operational runbook.
10. Separate source implementation, schema artifact, database operation and deployment approvals.

## 14. Explicit non-actions

No application code, tests, OpenAPI file, SQL/DDL, migration, database/Neon inspection, branch or role creation, grants, credentials, API, worker, queue, endpoint, deployment, runtime configuration, Telegram polling, payment flag, provider action, PR, merge or release was performed.

## 15. Next safe step

Prepare G407 as a source-derived inventory mapping every existing administrative/recovery command to a closed request kind, required evidence, typed capability and unresolved legacy SQL path. This is needed before choosing the final request-kind allow-list or authoring implementation. G406 does not authorize implementation.
