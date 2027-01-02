# G393 — ExternalOperation query/index and adapter semantic parity audit

Дата: 2026-12-28  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Исходный HEAD: 0b9deca3747b68d92eca29907fb884fe88978a15 (G392)  
Тип работы: read-only source/contract review; no code or SQL changes.

## 1. Executive findings

G393 checked G392's PostgreSQL schema proposal against the actual SQLite repository implementation and backend-neutral contracts.

Five findings must be carried into the next design revision:

1. **The concrete SQLite ExternalOperation repository is Payment-only.** Its docstring and runtime protocol PaymentExternalOperationCapability intentionally exclude PRODUCT generation locks, operational notification outboxes, broad queue scans and schema readiness.
2. **The broader ExternalOperationUnitOfWork contract is wider than the active payment capability.** It includes lock_product_context, notification enqueue, due-operation scans and unresolved-operation scans. Those are not methods of the active Payment capability and are not implemented by SQLiteExternalOperationRepository.
3. **The notifications table and several indexes are schema/readiness objects without an active payment-capability caller.** They should not be treated as permission requirements for the current Payment UoW.
4. **G392's proposed native PostgreSQL UUID columns need explicit row normalization.** Current SQLite mapper calls UUID(row["operation_id"]) and the same pattern for generation/workflow/lease IDs, expecting string-like values. psycopg native UUID values may already be uuid.UUID; passing them unchanged to UUID(...) is not a safe drop-in.
5. **The SQLite adapter uses broad row rewrites and SQLite-specific conflict syntax.** PostgreSQL implementation must preserve immutable operation envelope fields, use explicit ON CONFLICT targets, and enforce row locks/CAS on the same connection.

These findings do not invalidate native UUID or the complete four-table schema proposal, but they require a clearer distinction between current Payment scope and broader future PRODUCT/operational scope.

## 2. Contract layering

### 2.1 Active Payment capability

transaction_uow.PaymentExternalOperationCapability explicitly documents that it:
- is a restricted surface available inside a Payment UoW;
- excludes PRODUCT generation locks;
- excludes operational notification outboxes;
- excludes broad queue scans;
- excludes schema mutation/readiness methods;
- relies on sibling PaymentTransactionCapability for payment-scope locking.

Its methods cover:
- get by operation ID;
- get by identity alias;
- get by workflow;
- register HMAC aliases;
- insert-or-get;
- claim;
- transition;
- release expired CLAIMED with proof;
- expire RUNNING to UNKNOWN;
- reconcile UNKNOWN/NEEDS_REVIEW with verified evidence;
- mark NEEDS_REVIEW.

### 2.2 Concrete SQLite implementation

SQLiteExternalOperationRepository in sqlite_payment_capabilities.py has the same Payment-only intent. It requires the caller's active transaction and the same user's payment lock. It does not open/commit/close connections.

The class implements the active payment methods above and appends audit events internally. It does not expose:
- lock_product_context;
- append_audit_event as a public generic method;
- enqueue_notification;
- list_due_operations;
- list_unresolved_operations;
- schema_ready.

### 2.3 Broader repository contract

external_operation_repository.ExternalOperationUnitOfWork is a broader backend-neutral contract. It includes product context locking, generic operation queries, notification outbox operations and broad scans. It is not the same protocol as PaymentExternalOperationCapability.

Therefore:
- do not implement all broad methods on the Payment capability merely to satisfy the general repository protocol;
- do not grant the public bot payment runtime access to operational notifications or PRODUCT generation rows;
- define separate purpose-bound capabilities if PRODUCT/operational workflows become active;
- preserve the narrow Payment interface already enforced by the transaction manager.

## 3. Active query-to-index mapping

### 3.1 Queries with confirmed active callsites

| Active query | SQL predicate/order | Supporting object | Verdict |
|---|---|---|---|
| _read(operation_id) | external_operations WHERE operation_id=? | external_operations PK | Directly required |
| get_operation_by_workflow | domain='payment', user_id, workflow_id, operation_type; ORDER BY created_at, operation_id; LIMIT 2 | partial idx_external_operations_workflow_id_where_workflow_id_not_null plus row filtering | Active and useful; query's exact user/domain/type predicates must remain |
| get_operation_by_identity | exact composite alias identity columns | composite PK on external_operation_identity_aliases | Directly required |
| _insert_alias verification | exact composite alias identity columns | composite PK | Directly required |
| _append_audit idempotency | external_operation_audit_events WHERE event_id=? | audit_events PK | Directly required |
| list_unresolved_external_operations | status IN ('unknown','needs_review'), ORDER BY updated_at, operation_id, bounded LIMIT | idx_external_operations_status_updated_at_operation_id | Active direct operator read; remains a legacy direct SQL path until separately migrated |
| operation claim/transition/review/reconcile | UPDATE by operation_id + expected status/fencing_version; transition also lease_token | external_operations PK + row/CAS predicates | PK supports row identity; exact CAS predicates provide correctness |

The active workflow lookup uses a single-column partial workflow_id index. It can narrow the candidate set, after which user_id/domain/operation_type are verified. If a future query-plan review finds it insufficient, any composite replacement must be justified by observed query plans on the approved PG17 target.

### 3.2 Objects without an active Payment-capability query

| Object | Current source usage | Status |
|---|---|---|
| idx_external_operations_status_lease_expires_at_updated_at_operation_id | no active due-operation scan in Payment capability | broader/future scan; no Payment grant rationale yet |
| idx_external_operations_domain_status_updated_at_operation_id | no domain-filtered broad queue method in Payment capability | broader/future scan |
| idx_external_operations_user_id_domain_created_at | no user-scoped operation listing method in Payment capability | broader/future query |
| idx_external_operations_generation_id_domain_status_where_generation_id_not_null | generation/product lookup not exposed by Payment capability | PRODUCT scope only |
| idx_external_operation_identity_aliases_operation_id | no reverse alias-list query in active Payment capability | broader/future lookup |
| idx_external_operation_audit_events_operation_id_created_at_event_id | no audit history list method in Payment capability | audit-history/future operator read |
| idx_external_operation_audit_events_created_at_event_id | no global audit-time scan in Payment capability | broader/future operator read |
| external_operation_notifications + delivery index | no notification enqueue/delivery worker in Payment capability or inspected runtime callsites | operational outbox scope, not active Payment runtime |

The schema artifact and SQLite readiness capability require these objects even though the current Payment capability does not use all of them. A future PostgreSQL schema can preserve the full artifact, but its runtime GRANT manifest must be narrower than the schema object inventory.

Do not remove these objects from the immutable SQLite artifact. If a PostgreSQL-specific migration deliberately omits unused objects, that requires a separately approved schema-scope decision and a distinct fingerprint/readiness contract; it cannot be inferred from this audit.

## 4. UUID type mapping correction

G392 proposed native PostgreSQL UUID for:
- operation_id;
- generation_id;
- workflow_id;
- lease_token;
- event_id;
- notification_id;
- foreign-key operation_id columns.

This is consistent with the Python domain model, which uses uuid.UUID, but the current SQLite mapper uses calls such as UUID(row["operation_id"]), UUID(row["generation_id"]), UUID(row["workflow_id"]) and UUID(row["lease_token"]), expecting string-like values. A psycopg row may return native uuid.UUID objects for UUID columns. Passing a UUID object directly to uuid.UUID(...) is not a safe assumption.

Required adapter contract:
- normalize database values through one explicit helper accepting only uuid.UUID or canonical UUID string;
- return the existing UUID object unchanged when already typed;
- parse strings with UUID(value);
- reject all other types;
- bind UUID objects or canonical strings consistently;
- test NULL handling and round-trip for every UUID field;
- never stringify or hash a raw provider reference as a substitute for the HMAC identity digest.

This is a row-mapper requirement, not a reason to abandon native UUID.

## 5. SQLite-specific SQL semantics that require explicit PostgreSQL mapping

### 5.1 Alias insertion

SQLite uses INSERT OR IGNORE INTO external_operation_identity_aliases.

PostgreSQL adapter must use an explicit conflict target for the exact composite alias key:
- ON CONFLICT over the full alias primary key;
- DO NOTHING only for that intended uniqueness conflict;
- then read the exact alias row and verify it still points to the same operation_id;
- any different operation_id is an identity conflict.

Do not use broad ON CONFLICT DO NOTHING without a target if it could hide unrelated constraint violations.

### 5.2 Audit append idempotency

SQLite _append_audit():
- selects by event_id;
- if present, compares the full immutable event payload;
- if absent, inserts the event.

PostgreSQL adapter must make this concurrency-safe:
- attempt insert with conflict handling scoped only to event_id;
- if conflict, read the existing immutable event in the same transaction;
- compare all fields exactly;
- same event ID + same content is idempotent;
- same event ID + different content is a hard conflict;
- never update an existing audit event.

### 5.3 Operation state updates

SQLite claim/transition paths build the full record and UPDATE many columns, including envelope identity fields, even though the domain transition should not change those immutable values.

For PostgreSQL:
- update only mutable state fields: status, attempt_count, fencing_version, lease_owner, lease_token, lease_expires_at, updated_at, completed_at;
- keep operation_id/domain/provider/user_id/generation_id/reference hashes/algorithm/key versions/fingerprint/workflow/envelope_created_at immutable after insert;
- require exact status/fencing_version and, for lease transitions, exact lease_token in WHERE;
- check rowcount = 1;
- append audit event in the same transaction;
- use SELECT ... FOR UPDATE on the exact operation row where the transaction contract requires serialization;
- preserve the preceding same-user Authorization Fence and Payment scope lock order.

This is safer and more faithful to the immutable envelope contract than mechanically copying the SQLite full-row UPDATE.

### 5.4 Row representation

The SQLite repository uses sqlite3.Row or tuple-compatible _row_dict. PostgreSQL implementation must not reuse it with psycopg dict_row without a deliberate adapter mapper. Use one explicit mapping convention and test every field conversion.

## 6. Index and schema scope decision required

There are two valid design paths, but neither is selected here:

**Path A — full ExternalOperation schema context**
- create all four tables;
- preserve all ten indexes;
- implement audit immutability;
- include notifications/outbox and broad PRODUCT/operational schema in structural fingerprint;
- keep Payment runtime grants limited to the active Payment capability;
- reserve notifications and broad scans for separate future capabilities.

**Path B — Payment-only PostgreSQL schema context**
- include only objects required by active Payment capability and active operator reads;
- defer notification/outbox and PRODUCT-specific objects;
- define a distinct schema version/fingerprint/readiness context;
- do not claim parity with the full SQLite artifact;
- separately approve the narrower product scope and update the migration/manifest contract.

Path A offers broader cross-backend schema parity but creates unused tables/indexes and additional maintenance surface. Path B is smaller but diverges from the existing SQLite schema artifact and requires an explicit compatibility contract. The choice is an owner design decision, not an implementation convenience.

## 7. Required PostgreSQL 17 tests

- native UUID values and string UUIDs both round-trip through the mapper;
- invalid UUID database values fail closed;
- exact alias ON CONFLICT target ignores only alias-PK conflict;
- alias mapped to another operation raises identity conflict;
- concurrent alias insertion cannot create two operations for one identity;
- duplicate audit event with identical content is idempotent;
- duplicate audit event ID with different content conflicts;
- audit event UPDATE/DELETE/TRUNCATE fails;
- operation envelope fields cannot be rewritten by state transition;
- concurrent claim has one winner;
- stale status/fencing_version/lease_token updates affect zero rows and fail;
- row lock and payment-scope lock are on the same connection and in correct order;
- unresolved operation list is bounded and deterministic;
- broad due scan and notification APIs are not exposed through Payment capability;
- if full schema Path A is selected, all 10 indexes and notification objects are fingerprinted even when not granted to Payment runtime;
- if Path B is selected, readiness/fingerprint explicitly excludes deferred objects and no code claims full artifact parity.

## 8. Required amendments to G392 before DDL approval

1. Clarify that native UUID needs a PostgreSQL row mapper; SQLite mapper is not reusable unchanged.
2. Keep PaymentExternalOperationCapability narrow; do not implement broad product/notification methods as part of payment adapter.
3. Mark notification table/index as not active in current Payment runtime.
4. Classify indexes into active, broader operator/future, and product/outbox groups.
5. State explicitly whether the PostgreSQL schema will reproduce the full SQLite artifact or a separately approved Payment-only context.
6. Ensure mutable-only UPDATE semantics and exact ON CONFLICT targets are part of the adapter contract.
7. Add query-plan evidence to justify any new/changed index; no speculative indexes.

No DDL artifact should be authored until the schema-scope choice and the G377 fingerprint scope are approved.

## 9. Verification / non-actions

- Inspected sqlite_payment_capabilities.py ExternalOperation repository implementation.
- Inspected transaction_uow.py Payment capability contract.
- Inspected external_operation_repository.py broader generic contract.
- Inspected commercial_storage.py active unresolved-operation query.
- Compared active queries against the ten SQLite artifact indexes.
- No tests, SQL, DDL, database, Neon, role grants or runtime were changed.
- No GitHub Actions, merge, PR or deployment occurred.

## 10. Verdict

G392's type mapping is viable only with an explicit UUID mapper and narrow Payment capability boundary. The full SQLite artifact includes broader PRODUCT/operational/outbox objects that are not active in the current Payment capability. Index and schema scope must therefore be decided explicitly before PostgreSQL DDL is authored.

Next safe step G394: update the design decision register with the two schema-scope paths and exact owner choices required. No DDL or database work is authorized by G393.
