# G313 — WP-A2 logical-to-physical DDL decision matrix

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only logical/physical mapping
Status: decision matrix prepared; no executable SQL or DDL

## 1. Purpose and authority

G313 translates the approved O300 logical schema and O308/O310 migration-ledger decisions into a field-by-field SQLite-first physical design matrix. It identifies which properties are already fixed, which are inherited from current Python domain contracts, and which physical choices remain open.

Reviewed current branch artifacts:
- G301, blob SHA `d1e2c09d87d7afe4f1e316b7fc160a3f0afc0b09`;
- G308, blob SHA `f871e4e836c4abbede53a7bb2cb76584f8552bbb`;
- G310, blob SHA `6cd6c7932a8acc4f78cecd9c087f3154c683a3f2`;
- G311, blob SHA `16b3f2c91f7d5771094591b5a55a461864b3bbd7`;
- G312, blob SHA `ba6457ee38e9275f98a4efc4b19e93960509a9d0`;
- `external_operation.py`, blob SHA `d7afd92a65e29467398a275a87151cdcceb94f18`;
- `user_authorization_fence.py`, blob SHA `c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a`;
- `generation_models.py`, blob SHA `d81ae490e2e7f8b9386bd45042cf7b33520f96e4`.

This is a documentation mapping, not a new domain contract. It does not choose unresolved SQL expressions, create a migration payload, prove backend atomicity, or authorize DDL.

## 2. Status vocabulary

- **APPROVED LOGICAL** — table/field/invariant is part of the approved O300 logical schema or O308/O310 decision.
- **MODEL-DERIVED** — value representation or validation is supported by the current typed Python model and G301 round-trip contract; it is not automatically permission to add a stricter SQL CHECK.
- **PHYSICAL CHOICE OPEN** — exact SQL declaration, enforcement mechanism, collation, key/index form, FK action or backend-specific behavior still needs review.
- **TARGET UNKNOWN** — requires inspection of the intended offline SQLite file; static source cannot establish it.

Where a field has more than one status, the table states the approved logical requirement first and then the open physical detail.

## 3. Global SQLite representation matrix

| Logical value | SQLite physical representation | Status | Notes |
|---|---|---|---|
| UUID | TEXT, canonical lowercase hyphenated UUID | MODEL-DERIVED | Adapter must parse and reject noncanonical text; exact CHECK expression is not selected. |
| Positive user ID / signed counter | INTEGER | APPROVED LOGICAL + MODEL-DERIVED | IDs must be positive where required; persisted counters/versions must fit SQLite signed 64-bit range. |
| Boolean | INTEGER, values 0 or 1 | APPROVED LOGICAL | Exact CHECK syntax remains part of DDL review. |
| Enum/status/domain/reason | TEXT with exact StrEnum value | APPROVED LOGICAL + MODEL-DERIVED | No free-form values; exact CHECK list must match current enum contract. |
| SHA-256/HMAC digest | TEXT, 64 lowercase hexadecimal characters | APPROVED LOGICAL + MODEL-DERIVED | No raw references or key material. |
| Timestamp | TEXT, canonical UTC RFC 3339, six fractional digits, trailing Z | MODEL-DERIVED / G301 CONTRACT | Naive and noncanonical values rejected by adapter. Do not add chronological ordering CHECKs deferred by O308-01. |
| Nullable UUID/digest/lease fields | Same representation, nullable as specified per column | APPROVED LOGICAL | Nullability and paired-field invariants are table-specific. |
| Foreign-key relationship | SQLite FOREIGN KEY | APPROVED LOGICAL | Exact ON DELETE/ON UPDATE action is PHYSICAL CHOICE OPEN; default proposal is restrictive/no cascade pending retention/legal review. |

G301 specifies a manager-owned single physical SQLite connection and transaction for related operation/alias/audit/notification/fence mutations, with foreign-key enforcement enabled and verified by the SQLite session boundary. This is a transaction/session requirement, not a substitute for exact FK declarations.

## 4. Platform migration ledger: schema_migrations

This is platform migration bookkeeping, not a sixth O300 domain table.

| Field | Logical requirement | Candidate SQLite representation | Status / open physical detail |
|---|---|---|---|
| migration_key | Stable, never-reused `YYYYMMDD_NNN_short_slug`; approval/publication date; NNN unique within date; lowercase ASCII slug with underscores | TEXT NOT NULL | APPROVED by O308-02/O310-01. Whether it is PRIMARY KEY or UNIQUE with a separate surrogate/key is open; O308/O310 require uniqueness, not a specific key declaration. Exact slug length/grammar and CHECK implementation remain open. |
| checksum | SHA-256 of exact immutable artifact bytes; UTF-8 without BOM, LF; no runtime normalization | TEXT NOT NULL; candidate 64 lowercase hex | Algorithm and byte contract APPROVED by O310-02. Physical encoding/length/CHECK is not explicitly selected; 64 lowercase hex is the natural candidate consistent with G301 digest representation. No uniqueness on checksum is approved or required. |
| applied_at | Time successful migration receipt is committed; receipt is immutable | TEXT NOT NULL; candidate canonical UTC timestamp | Field and successful-receipt meaning APPROVED by O308-02. Reusing G301's canonical UTC six-fraction Z representation is a consistency proposal; exact ledger timestamp encoding/SQL validation remains open. |
| schema_version | Resulting logical version; continuous chain from 0; each migration advances exactly one; first receipt records 1 | INTEGER NOT NULL; candidate positive signed-64-bit value | Semantics APPROVED by O310-03. SQLite INTEGER representation is consistent with G301. Exact CHECK upper bound and any unique constraint/index on schema_version remain to be explicitly fixed in the DDL packet. |

### 4.1 Ledger invariants

Approved logical invariants:
1. One successful receipt per never-reused migration_key.
2. A migration_key cannot be accepted with a different checksum.
3. An applied receipt is immutable; successful history is not rewritten or deleted.
4. The unmigrated logical version is 0; the first successful migration produces version 1.
5. Every migration declares from_schema_version and to_schema_version, with to = from + 1.
6. Applied transitions form one continuous chain from 0; two different migration keys cannot claim the same transition.
7. Unknown keys/checksums, missing receipts, duplicate/skipped/regressing transitions and unsupported current versions fail closed.
8. The first migration creates schema_migrations, five O300 tables, required indexes/constraints, separately approved bootstrap and the 0→1 receipt in one transaction only where exact backend atomicity is proven.

Physical enforcement still open:
- PRIMARY KEY versus UNIQUE for migration_key;
- whether schema_version receives a UNIQUE constraint/index to enforce one resulting version per transition;
- exact checksum encoding and CHECK;
- exact applied_at representation and CHECK;
- exact version range CHECK;
- enforcement of receipt immutability (restricted runner/repository authority, triggers, or another reviewed mechanism);
- exact introspection/fingerprint rules and transaction atomicity proof.

The receipt does not need from_schema_version or to_schema_version columns under the approved O308/O310 logical ledger: the stored schema_version is the resulting version. The artifact itself declares the transition. Adding extra ledger columns requires a separate design justification and approval.

## 5. O300 domain table field matrix

### 5.1 external_operations

One durable row per logical provider-side effect. There are 22 logical fields.

| Field | SQLite type | Logical nullability / constraint | Status and physical note |
|---|---|---|---|
| operation_id | TEXT | PK; canonical UUID | APPROVED LOGICAL; canonical UUID validation also required by adapter. |
| domain | TEXT | NOT NULL; product/payment/operational | APPROVED LOGICAL; exact enum CHECK. |
| operation_type | TEXT | NOT NULL; 1..100 chars; trimmed canonical string | APPROVED LOGICAL + MODEL-DERIVED; exact length/trim CHECK. |
| provider | TEXT | NOT NULL; 1..80 chars; trimmed canonical string | APPROVED LOGICAL + MODEL-DERIVED; exact length/trim CHECK. |
| user_id | INTEGER | Nullable only for global operational scope; if set, positive; PRODUCT/PAYMENT require positive | APPROVED LOGICAL + MODEL-DERIVED; domain/scope cross-field CHECK. |
| generation_id | TEXT | Nullable UUID; PRODUCT requires it; PAYMENT forbids it; OPERATIONAL pairs it with user_id | APPROVED LOGICAL + MODEL-DERIVED; canonical UUID adapter validation and cross-field CHECK. |
| external_reference_hash | TEXT | Nullable except PAYMENT; lowercase SHA-256 hex | APPROVED LOGICAL + MODEL-DERIVED; digest and paired-version invariants. |
| reference_algorithm_version | TEXT | Nullable iff digest absent; 1..40 chars | APPROVED LOGICAL + MODEL-DERIVED; supported value currently hmac-sha256-v1. |
| reference_key_version | TEXT | Nullable iff digest absent; 1..80 chars | APPROVED LOGICAL + MODEL-DERIVED; key lifecycle/rotation policy remains open. |
| fingerprint_hash | TEXT | NOT NULL; lowercase SHA-256 hex | APPROVED LOGICAL + MODEL-DERIVED; exact 64 lowercase hex. |
| fingerprint_schema_version | INTEGER | NOT NULL; 1..9223372036854775807 | APPROVED LOGICAL + MODEL-DERIVED; signed-64-bit bound required. |
| workflow_id | TEXT | Nullable canonical UUID; correlation only, not identity | APPROVED LOGICAL; canonical UUID adapter validation. |
| status | TEXT | NOT NULL; exact ExternalOperationStatus | APPROVED LOGICAL + MODEL-DERIVED; exact allowed values in G301/current enum. |
| attempt_count | INTEGER | NOT NULL; 0..9223372036854775807 | APPROVED LOGICAL + MODEL-DERIVED; signed-64-bit bound. |
| fencing_version | INTEGER | NOT NULL; 0..9223372036854775807 | APPROVED LOGICAL + MODEL-DERIVED; signed-64-bit bound. |
| lease_owner | TEXT | Nullable; if present non-empty, <=128 chars | APPROVED LOGICAL + MODEL-DERIVED; trim/canonical expression needs DDL review. |
| lease_token | TEXT | Nullable canonical UUID | APPROVED LOGICAL + MODEL-DERIVED; paired lease-state invariant. |
| lease_expires_at | TEXT | Nullable canonical UTC timestamp | APPROVED LOGICAL + MODEL-DERIVED; no chronological relation to created_at approved. |
| created_at | TEXT | NOT NULL canonical UTC; ExternalOperationRecord.created_at | APPROVED LOGICAL + MODEL-DERIVED; must remain separate from envelope_created_at. |
| envelope_created_at | TEXT | NOT NULL canonical UTC; ExternalOperationEnvelope.created_at | APPROVED LOGICAL + MODEL-DERIVED; must remain separate from created_at. |
| updated_at | TEXT | NOT NULL canonical UTC | APPROVED LOGICAL + MODEL-DERIVED; no updated_at >= created_at CHECK under O308-01. |
| completed_at | TEXT | Nullable canonical UTC; required only for SUCCEEDED | APPROVED LOGICAL + MODEL-DERIVED; state consistency is required; no completed_at >= created_at CHECK under O308-01. |

Required cross-field/domain constraints:
- domain ∈ {product, payment, operational}; status is one of the eight exact ExternalOperationStatus values.
- PRODUCT and PAYMENT require positive user_id. PRODUCT requires generation_id. PAYMENT forbids generation_id. OPERATIONAL requires user_id and generation_id to be both present or both absent.
- external_reference_hash, reference_algorithm_version and reference_key_version are all NULL or all non-NULL. PAYMENT requires all three.
- fingerprint_schema_version >= 1; attempt_count and fencing_version are non-negative and fit signed 64-bit SQLite INTEGER.
- CLAIMED/RUNNING require lease_owner, lease_token and lease_expires_at all present; all other states require all three NULL.
- SUCCEEDED requires completed_at; every other status requires completed_at NULL.
- No chronological CHECK for updated_at, completed_at or lease_expires_at may be added unless a separate model/adapter contract decision is approved.

Physical questions:
- exact SQL expressions for scope and lease/status consistency;
- canonical UUID and full timestamp validation boundary (adapter, CHECK, or both);
- exact collation/trim enforcement;
- FK delete/update actions for child tables;
- exact partial-index predicate syntax and query-plan evidence.

### 5.2 external_operation_identity_aliases

One row per accepted versioned identity alias. There are 9 logical fields.

| Field | SQLite type | Logical nullability / constraint | Status and physical note |
|---|---|---|---|
| domain | TEXT | NOT NULL; exact domain enum | APPROVED LOGICAL. |
| user_id | INTEGER | NOT NULL; positive | APPROVED LOGICAL + MODEL-DERIVED. |
| provider | TEXT | NOT NULL; 1..80 chars | APPROVED LOGICAL + MODEL-DERIVED. |
| operation_type | TEXT | NOT NULL; 1..100 chars | APPROVED LOGICAL + MODEL-DERIVED. |
| external_reference_hash | TEXT | NOT NULL; lowercase SHA-256 hex | APPROVED LOGICAL + MODEL-DERIVED. |
| reference_algorithm_version | TEXT | NOT NULL; 1..40 chars; supported algorithm | APPROVED LOGICAL + MODEL-DERIVED. |
| reference_key_version | TEXT | NOT NULL; 1..80 chars | APPROVED LOGICAL + MODEL-DERIVED; key lifecycle remains open. |
| operation_id | TEXT | NOT NULL; FK to external_operations.operation_id | APPROVED LOGICAL; exact FK action open. |
| created_at | TEXT | NOT NULL canonical UTC | APPROVED LOGICAL + MODEL-DERIVED. |

Approved key/uniqueness:
- composite primary identity: (domain, user_id, provider, operation_type, external_reference_hash, reference_algorithm_version, reference_key_version);
- reverse lookup index on operation_id;
- an alias maps to only one operation;
- repository verifies alias domain/user/provider/operation_type equal the parent envelope;
- initial envelope digest alias is inserted in the same transaction as the operation;
- conflict must not remap an alias or silently update an operation.

Physical questions:
- exact composite PRIMARY KEY column order is specified logically above; exact SQLite declaration/collation remains to be reviewed;
- exact FK ON DELETE/UPDATE action remains open; use restrictive/no-cascade as the safe proposal pending retention approval;
- whether to add a redundant explicit UNIQUE constraint in addition to the composite PK is not required by the logical contract.

### 5.3 external_operation_audit_events

Append-only state/evidence audit. There are 9 logical fields.

| Field | SQLite type | Logical nullability / constraint | Status and physical note |
|---|---|---|---|
| event_id | TEXT | PK; canonical UUID | APPROVED LOGICAL + MODEL-DERIVED. |
| operation_id | TEXT | NOT NULL; FK to external_operations.operation_id | APPROVED LOGICAL; FK action open. |
| domain | TEXT | NOT NULL; exact domain enum; must equal parent operation domain | APPROVED LOGICAL; cross-row equality requires repository validation or a separately reviewed DB mechanism. |
| action_code | TEXT | NOT NULL; 1..80 chars | APPROVED LOGICAL; exact canonical trim check. |
| prior_status | TEXT | Nullable; exact ExternalOperationStatus | APPROVED LOGICAL + MODEL-DERIVED. |
| resulting_status | TEXT | NOT NULL; exact ExternalOperationStatus | APPROVED LOGICAL + MODEL-DERIVED. |
| actor_ref_hash | TEXT | Nullable lowercase SHA-256 hex | APPROVED LOGICAL + MODEL-DERIVED. |
| evidence_ref_hash | TEXT | Nullable lowercase SHA-256 hex | APPROVED LOGICAL + MODEL-DERIVED. |
| created_at | TEXT | NOT NULL canonical UTC | APPROVED LOGICAL + MODEL-DERIVED. |

Approved behavior:
- insert-only repository contract; no ordinary update/delete;
- duplicate event_id with identical content may be idempotent; same ID with different content is hard conflict;
- parent domain and status transition must be validated;
- audit and state mutation commit/rollback together;
- ordinary cancellation/account deletion does not delete audit rows.

Physical questions:
- immutability enforcement mechanism is open; do not silently add triggers before review;
- FK delete action and legal retention/hold/delete/access policy remain open;
- exact status-transition validation cannot be represented by enum CHECK alone and requires repository/domain validation or separately reviewed mechanism.

### 5.4 external_operation_notifications

Minimal typed outbox records; not a provider-effect lease owner. There are 8 logical fields.

| Field | SQLite type | Logical nullability / constraint | Status and physical note |
|---|---|---|---|
| notification_id | TEXT | PK; canonical UUID | APPROVED LOGICAL + MODEL-DERIVED. |
| operation_id | TEXT | NOT NULL; FK to external_operations.operation_id | APPROVED LOGICAL; FK action open. |
| notification_kind | TEXT | NOT NULL; 1..80 chars | APPROVED LOGICAL; exact canonical trim validation. |
| recipient_ref_hash | TEXT | NOT NULL; lowercase SHA-256 hex | APPROVED LOGICAL + MODEL-DERIVED. |
| template_key | TEXT | NOT NULL; 1..100 chars | APPROVED LOGICAL; exact canonical trim validation. |
| created_at | TEXT | NOT NULL canonical UTC | APPROVED LOGICAL + MODEL-DERIVED. |
| delivered_at | TEXT | Nullable canonical UTC | APPROVED LOGICAL + MODEL-DERIVED; no delivered_at >= created_at CHECK under O308-01. |
| delivery_unknown | INTEGER | NOT NULL; 0 or 1 | APPROVED LOGICAL; boolean representation. |

Approved uniqueness/checks:
- UNIQUE(operation_id, notification_kind);
- delivery_unknown ∈ {0,1};
- delivered_at IS NULL OR delivery_unknown = 0.

Physical questions:
- exact uniqueness constraint form and FK action;
- exact immutable/append/update transition policy for delivered_at and delivery_unknown;
- no lease owner, retry count, next_attempt_at or raw recipient ID may be invented in this adapter/DDL;
- delivery side effect remains governed by ExternalOperation and approved dispatch marker/fencing model.

### 5.5 user_authorization_fences

One durable authorization fence per user. There are 5 logical fields.

| Field | SQLite type | Logical nullability / constraint | Status and physical note |
|---|---|---|---|
| user_id | INTEGER | PK; positive | APPROVED LOGICAL + MODEL-DERIVED. |
| authorization_version | INTEGER | NOT NULL; 0..9223372036854775807 | APPROVED LOGICAL + MODEL-DERIVED; signed-64-bit maximum. |
| dispatch_blocked | INTEGER | NOT NULL; 0 or 1 | APPROVED LOGICAL; boolean representation. |
| reason | TEXT | Nullable; exact AuthorizationFenceReason | APPROVED LOGICAL + MODEL-DERIVED. |
| updated_at | TEXT | NOT NULL canonical UTC | APPROVED LOGICAL + MODEL-DERIVED. |

Exact model-aligned invariants:
- version 0 requires dispatch_blocked=1 and reason=NULL;
- version > 0 requires a valid non-NULL reason;
- authorized_restore requires dispatch_blocked=0;
- privacy_revoke, ai_revoke and account_close require dispatch_blocked=1;
- transition is CAS on user_id + expected authorization_version;
- exactly one row must be affected; missing/stale row fails closed; no implicit insert;
- version exhaustion fails closed.

Physical questions:
- exact CHECK expression and CAS update statement are not authored here;
- no FK to legacy user tables is assumed;
- bootstrap inserts only version-zero blocked rows and never unblocks or overwrites existing fences;
- retention/deletion policy for fences is unresolved; no cascading deletion is authorized.

## 6. Index and key matrix

The following access paths are required by G301. This matrix preserves the logical requirement but does not choose final SQL syntax, names, collation, partial-index predicates or query-plan changes.

| Table | Logical key/index | Status | Remaining physical review |
|---|---|---|---|
| external_operations | PRIMARY KEY(operation_id) | APPROVED LOGICAL | Exact declaration and UUID adapter validation. |
| external_operations | (status, lease_expires_at, updated_at, operation_id) | APPROVED LOGICAL | Exact index name/order and query-plan validation. |
| external_operations | (status, updated_at, operation_id) | APPROVED LOGICAL | Same. |
| external_operations | (domain, status, updated_at, operation_id) | APPROVED LOGICAL | Same. |
| external_operations | (user_id, domain, created_at) | APPROVED LOGICAL | NULL user_id behavior and query plans. |
| external_operations | partial (workflow_id) where non-NULL | APPROVED LOGICAL | Partial-index syntax and actual query plan. |
| external_operations | partial (generation_id, domain, status) where generation_id non-NULL | APPROVED LOGICAL | Partial-index syntax and actual query plan. |
| external_operation_identity_aliases | composite PK over all seven identity fields | APPROVED LOGICAL | Exact PK declaration/collation. |
| external_operation_identity_aliases | (operation_id) | APPROVED LOGICAL | Exact index declaration. |
| external_operation_audit_events | PRIMARY KEY(event_id) | APPROVED LOGICAL | Exact declaration. |
| external_operation_audit_events | (operation_id, created_at, event_id) | APPROVED LOGICAL | Exact index declaration. |
| external_operation_audit_events | (created_at, event_id) | APPROVED LOGICAL | Retention scan plan; legal policy still open. |
| external_operation_notifications | PRIMARY KEY(notification_id) | APPROVED LOGICAL | Exact declaration. |
| external_operation_notifications | UNIQUE(operation_id, notification_kind) | APPROVED LOGICAL | Exact unique constraint/index declaration. |
| external_operation_notifications | (delivered_at, delivery_unknown, created_at) | APPROVED LOGICAL | Query plan and NULL ordering behavior. |
| user_authorization_fences | PRIMARY KEY(user_id) | APPROVED LOGICAL | Exact declaration. |
| schema_migrations | UNIQUE(migration_key) | APPROVED LOGICAL | PK versus UNIQUE implementation open. |
| schema_migrations | UNIQUE(schema_version) | PHYSICAL CHOICE OPEN | Candidate to enforce one receipt per resulting version; confirm in exact DDL decision. |

## 7. Foreign keys and deletion behavior

G301 requires child references from aliases, audit events and notifications to external_operations. It does not approve cascading deletion. G301 explicitly requires reviewing all FK delete actions and defaults to RESTRICT/no cascade until legal retention is approved.

Therefore:
- do not use ON DELETE CASCADE by default;
- do not assume account deletion can delete operation/audit/notification/fence history;
- exact ON DELETE and ON UPDATE declarations remain PHYSICAL CHOICE OPEN;
- any alternative requires an explicit retention/legal rationale and owner review.

## 8. Deferred or prohibited constraints under current approvals

Do not add:
1. updated_at >= created_at;
2. completed_at >= created_at;
3. delivered_at >= created_at;
4. any timestamp-order constraint not enforced by the current model, unless O308-01 is superseded by a separately approved model/adapter contract change;
5. new notification lease/retry/scheduling fields;
6. raw provider references, charge IDs, HMAC keys, prompts, financial answers or application payloads;
7. implicit fence-row creation or bootstrap unblocking;
8. cascading deletion of payment/audit/fence records without a separately approved retention policy.

## 9. DDL readiness classification

| Area | Status | Reason |
|---|---|---|
| Five O300 table identities and logical fields | DESIGN BASELINE FIXED | O300/G301 approved. |
| Field SQLite affinity and core nullability | DESIGN BASELINE FIXED | G301 SQLite-first logical mapping. |
| Domain enum/scope/lease/fence invariants | DESIGN BASELINE FIXED | G301 and current domain models. |
| Timestamp chronology | CLOSED FOR CURRENT DESIGN | O308-01 explicitly defers stronger chronological checks. |
| schema_migrations logical fields and unique migration key | DESIGN BASELINE FIXED | O308-02. |
| migration key/checksum/version/atomicity/conflict semantics | DESIGN BASELINE FIXED | O310-01..05 via G311. |
| Exact schema_migrations physical DDL | OPEN | Key declaration, encoding/checks, timestamp and version constraints need final review. |
| Exact SQL CHECK expressions, FK actions and immutability enforcement | OPEN | Must be reviewed as a coherent artifact; cross-row invariants may require repository enforcement. |
| Exact index SQL and query plans | OPEN | G301 gives logical index plan; target version/cardinality evidence unavailable. |
| Actual target SQLite schema/data/bootstrap coverage | UNKNOWN / G304 BLOCKED | No offline SQLite copy. |
| SQLite first-migration atomicity proof | OPEN | Exact DDL/DML set not authored or proven. |
| PostgreSQL parity/atomicity/concurrency | OPEN, SEPARATE GATE | Logical mapping does not establish PostgreSQL readiness. |

## 10. Recommended next documentation-only step

Prepare G314: a bounded physical enforcement decision packet for the still-open items:
1. schema_migrations primary/unique key and version uniqueness;
2. checksum text encoding and validation;
3. applied_at timestamp representation;
4. immutability enforcement for migration receipts and audit rows;
5. exact FK delete/update actions;
6. adapter-versus-CHECK enforcement split for UUID/timestamp/cross-row invariants;
7. exact partial-index predicates and index naming policy.

G314 should ask only for owner choices where a genuine policy choice exists. It must not present SQL snippets as executable DDL. Keep G304 blocked and do not move to DDL authoring until a separate explicit approval.

## 11. Permissions and non-actions

G313 is documentation-only. It does not authorize:
- SQL/DDL or migration payload authoring/execution;
- tests or test edits, compilation or GitHub Actions;
- SQLite/PostgreSQL/Neon/Infrlo/production access;
- adapter, repository, capability or migration-runner implementation;
- runtime wiring or startup changes;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

No database was opened, no SQL was executed, no source or test files were changed, and no tests, compilation, Actions, runtime or production operation was performed.
