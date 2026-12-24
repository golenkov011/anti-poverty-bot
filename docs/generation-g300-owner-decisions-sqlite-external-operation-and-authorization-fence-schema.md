# G300 — Owner decision packet: SQLite schema contract for ExternalOperation and UserAuthorizationFence

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: proposals only; all decisions below are OPEN.

## 1. Purpose and boundary

G299 established that the transaction manager and SQLite session seam exist, but no concrete durable ExternalOperation repository or UserAuthorizationFence adapter can be built from the current schema. This packet asks the owner to approve the logical SQLite schema contract only so that a later implementation packet can be prepared.

This packet does not authorize SQL/DDL or migration code, database access or live schema inspection, Neon or Infrlo changes, repository/capability implementation, runtime wiring or payment workflow changes, tests, compile, Actions, provider/Telegram, production, deployment, merge or PR workflow.

The approved O150/O246/O282/O292 semantics remain authoritative. This packet proposes only how to represent those semantics durably.

## 2. Recommended logical schema

Use five logical tables, with one canonical provider-effect lease stored on the operation row. This is a normalized model; it does not create a second payment journal or a second reminder lease.

### 2.1 external_operations

One row per logical external effect.

Proposed field groups:
- primary identity: operation UUID, domain, user ID (nullable only for global operational work), generation UUID where applicable, provider, operation type;
- immutable request identity: versioned external-reference HMAC digest and its algorithm/key versions, fingerprint hash and fingerprint schema version, optional workflow UUID;
- lifecycle: status, attempt count, monotonic fencing version, created/updated/completed timestamps;
- current lease: owner, lease token, lease expiry; populated only in CLAIMED/RUNNING states.

Do not store raw provider charge/reference IDs, secrets, payment payloads, AI prompts/answers or Telegram chat content in this table. Keep the immutable fingerprint to the already approved strict allowlist. A lease is not a second journal: the current lease is part of the one ExternalOperation record.

### 2.2 external_operation_identity_aliases

One row per accepted versioned identity alias, referencing one operation UUID.

Proposed uniqueness:
- the complete canonical identity tuple including domain, user, provider, operation type, external-reference digest, algorithm version and key version must be unique;
- an alias may never be remapped to a different operation;
- alias insertion/rotation and operation creation must be in the same transaction.

This supports O150 HMAC dual-read/rotation without storing raw provider identifiers.

### 2.3 external_operation_audit_events

Append-only audit records for state transitions, identity alias changes and other approved audit actions.

Proposed fields correspond to the existing typed audit event: event UUID, operation UUID, domain, action code, prior/resulting status, actor reference hash, optional evidence reference hash and UTC timestamp.

No update/delete API is exposed through the repository capability. Retention and deletion remain governed by the separately approved legal/data-retention decisions; append-only does not mean indefinite retention.

### 2.4 external_operation_notifications

Durable notification/outbox records only where the existing typed notification contract requires them.

Proposed uniqueness: one notification of a given kind per operation, using the contract's (operation_id, notification_kind) identity. Store only minimal typed routing/state fields; do not copy operation payloads or sensitive provider data into the outbox.

This is not a second provider-effect journal and does not own provider invocation leases.

### 2.5 user_authorization_fences

One row per user, separate from G34 lifecycle and payment records.

Proposed fields correspond to the pure domain record:
- user ID as primary key;
- monotonic signed-64-bit authorization version;
- dispatch-blocked boolean;
- transition reason;
- UTC updated timestamp.

Bootstrap policy: version zero is blocked, has no transition reason, and is fail-closed. A missing row is also fail-closed; a caller must not infer authorization from absence. Transitions use compare-and-swap on user ID + expected version and increment the version exactly once. Authorized restore is an explicit transition, never an implicit row recreation.

## 3. Owner decisions

### O300-01 — Logical table separation

Recommended: approve the five-table logical model in section 2: operation, identity aliases, audit, notification outbox, authorization fence. Do not combine audit or aliases into unstructured JSON columns, and do not create a separate payment/refund/reminder operation journal.

Reason: the contracts require independent uniqueness, append-only audit, atomic alias mapping and a separate per-user authorization fence.

### O300-02 — Canonical identity uniqueness

Recommended: enforce a database uniqueness constraint over the complete versioned identity tuple in section 2.2. Operation creation, alias registration and conflict resolution must occur in the same transaction. An identity collision with a different immutable fingerprint is a hard conflict, not an update.

Reason: O150 requires one logical operation across HMAC key/algorithm rotation, with no raw external identifier.

### O300-03 — Lease and fencing ownership

Recommended: store one current lease and monotonic fencing version on external_operations. Do not add a separate lease table or let payment/reminder domains create independent provider-effect leases. Only ExternalOperation owns provider-effect lease/fencing; P remains exclusively owned by PaymentTransactionCapability.

Reason: O150, O246 and O282 prohibit competing lease authorities and duplicate P acquisition.

### O300-04 — Audit immutability and retention

Recommended: expose audit append only through the repository; no general update/delete capability. Retention/deletion must follow the later legal retention schedule and approved category rules, not a hard-coded indefinite policy.

Reason: O150 requires append-only audit only during the approved retention window; O292 leaves legal periods unresolved.

### O300-05 — Notification outbox identity

Recommended: enforce unique (operation_id, notification_kind) and keep outbox state separate from operation business status. The outbox must not become a second provider-effect lease or a retry authority.

Reason: the existing repository contract requires idempotent enqueue while the operation lifecycle remains canonical.

### O300-06 — Authorization-fence bootstrap

Recommended: one durable row per user; missing row and version-zero row both fail closed. Version-zero is blocked. Every state change is a compare-and-swap transition that increments the monotonic version; only an explicit AUTHORIZED_RESTORE transition can unblock.

Reason: O246 requires a separate durable fence with monotonic version and block state; the pure model defines version zero as blocked.

### O300-07 — Migration and startup policy

Recommended: schema changes must be delivered through an explicit, reviewed migration artifact and readiness gate. Do not add ExternalOperation/Fence DDL or ALTER statements to routine init_db()/init_commercial_db() startup. A missing or incompatible schema must fail closed; readiness is read-only.

Reason: runtime startup DDL would mix schema rollout with service startup and bypass the separate migration gate. Existing storage initialization already contains additive migrations, so this boundary must be explicit.

### O300-08 — SQLite/PostgreSQL contract parity

Recommended: approve one logical schema and invariant contract across backends, but implement and verify SQLite first as the currently selected bounded WP-A2 adapter. Do not claim PostgreSQL support until a separately reviewed PostgreSQL adapter and concurrency acceptance exist. Do not change STORAGE_BACKEND or DATABASE_URL as part of this decision.

Reason: the current session adapter is SQLite-only; backend parity cannot be inferred from Protocol compatibility.

## 4. Constraints that remain explicitly unresolved

This packet does not decide:
- legal retention periods, legal basis or jurisdiction;
- HMAC key ownership, storage, rotation and compromise procedure;
- backup region, RPO/RTO and restore verification;
- PostgreSQL adapter implementation or Neon schema deployment;
- numeric lease durations (must be based on verified provider timeout bounds);
- provider-specific refund/recurring semantics;
- global AI quota and spend caps;
- any production migration/rollout window.

These remain separate owner/legal/provider decisions under the prior registers.

## 5. Acceptance criteria for a later schema design

Before DDL implementation is authorized, the design must include:
1. exact columns, types, nullability, checks, primary/foreign keys and unique constraints;
2. indexes for operation identity lookup, lease recovery, unresolved scans and fence lookup;
3. SQLite-compatible atomic compare-and-swap semantics and equivalent Postgres contract;
4. explicit transaction boundaries for operation + alias + audit + outbox;
5. fence lock/check/transition ordering relative to P and ExternalOperation;
6. safe bootstrap for existing users without silently authorizing them;
7. category-based retention and legal-hold placeholders without inventing periods;
8. read-only schema readiness queries;
9. migration rollback/restore strategy and evidence plan.

## 6. Approval format

The owner may approve all recommended decisions together or identify individual O300 decisions to revise. Approval applies only to the logical schema design contract. It does not authorize DDL, migration code, tests, database/Neon operations, adapter implementation or runtime wiring; each requires its own exact approval.

## 7. Evidence base

- G297: SQLite adapter/application wiring feasibility audit.
- G298: WP-A1 conformance and WP-B payment-lock readiness review.
- G299: WP-A2 SQLite persistence and same-session composition feasibility.
- Current domain contracts: external_operation.py, external_operation_repository.py, transaction_uow.py, user_authorization_fence.py.
- All source details must be re-fetched and fingerprinted before any future implementation package.

No code, tests, schema, DB/Neon, provider, Telegram, Actions, production, deployment, merge or PR workflow actions were performed for this packet.


## 8. Owner approval record — 2026-12-24

The project owner explicitly approved **all recommended decisions O300-01 through O300-08**, without requested amendments, in the recommended wording presented in this document.

Approval scope is limited to the logical SQLite schema contract and architectural representation described above:
- five logical tables: ExternalOperation, identity aliases, audit events, notification outbox, and UserAuthorizationFence;
- canonical versioned identity uniqueness;
- one ExternalOperation-owned lease/fencing authority;
- append-only audit subject to separately approved retention rules;
- idempotent notification outbox identity;
- fail-closed authorization-fence bootstrap and monotonic compare-and-swap transitions;
- explicit migration/readiness gate separate from routine startup;
- one logical SQLite/PostgreSQL contract, with SQLite-first implementation and no implied PostgreSQL support.

**This approval does not authorize** DDL, schema or migration code, database/Neon access or changes, adapter/repository/capability implementation, application/runtime wiring, payment workflow migration, test authoring or execution, compilation, GitHub Actions, Telegram/provider calls, Infrlo or production changes, deployment, merge, or PR workflow changes. Each such activity remains subject to a separate explicit approval with exact scope.

All unresolved legal, retention, HMAC key lifecycle, backup/RPO/RTO, provider semantics, lease-duration, quota and production-rollout decisions remain OPEN.
