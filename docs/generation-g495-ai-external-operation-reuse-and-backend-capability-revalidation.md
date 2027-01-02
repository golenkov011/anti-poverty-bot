# G495 — AI ExternalOperation reuse and backend capability revalidation

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `187435cedbcb1300104938b6912db10a31fe7cd9`
Scope: current-branch source and test-artifact revalidation only. No source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

Related: G42, G201, G461, G463, G464, G467, G472, G493, G494.

## 1. Executive conclusion

The earlier G461 reuse-gap finding remains valid on the current branch. The current ExternalOperation model still has only PRODUCT, PAYMENT and OPERATIONAL domains. AI consent and quota reservation exist inside USER_DATA, but there is no AI accounting transaction purpose or capability composition.

The current implementation cannot safely represent a user-scoped AI provider invocation by reusing an existing domain:
- PRODUCT requires a generation_id and product-context lock.
- PAYMENT requires payment-specific identity and payment-scope lock.
- OPERATIONAL user scope is coupled to user_id plus generation_id and routes through product context, except the dedicated reminder operation.

The SQLite ExternalOperation adapter remains PAYMENT-only. PostgreSQL has a source-controlled schema artifact and structural tests, but no concrete runtime ExternalOperation repository/capability adapter was found in the current source tree. No AI ExternalOperation path is wired to either backend.

This is a current-branch revalidation, not a new approval to extend the domain, schema, UoW or adapters.

## 2. Current source evidence

The following files were fetched from the branch at baseline HEAD `187435cedbcb1300104938b6912db10a31fe7cd9`:

| File | Blob SHA | Current finding |
|---|---|---|
| `external_operation.py` | `e1ea1fa271849f4bb41df180079218f00f328bb0` | Three domains; payment-only fingerprint safe-field allowlist; current envelope rules. |
| `external_operation_coordinator.py` | `16d954a2fd5397d8013fb5d4424aea8a449941c7` | PRODUCT, PAYMENT, reminder and scoped OPERATIONAL lock routing; no AI-specific route. |
| `external_operation_repository.py` | `31341316a8b609f90304b8034ef9c4d74caeb3bd` | Generic Protocol only; not a concrete database adapter. |
| `transaction_uow.py` | `6df30c6cd572b882caa2917968a64e20dc94459e` | AI consent capability is part of USER_DATA; no AI accounting capability set or purpose. |
| `sqlite_transaction_session.py` | `7b5f4d9bb10d7b7638ae7ee21992ec3e3ca4ae62` | Builds USER_DATA, payment and other current purpose sets; no AI accounting UoW. |
| `sqlite_user_data_capabilities.py` | `6d7c2255a58342bb11c8421aa56baf45d63ec7a2` | AI reservation/authorization remain in the USER_DATA capability implementation. |
| `postgres_transaction_session.py` | `42848a4759a386bc76b95d99563d8a353e418a39` | No AI capability composition; reminder dispatch explicitly fails closed pending its adapter. |
| `sqlite_transaction_lock_order.py` | `566aa5201cda3cb12538d87cacee08c32034fe39` | Tracks fence, payment and reminder occurrence/operation ordering; no AI resource tracker. |
| `tests/test_postgres_external_operation_schema.py` | `6d811909a3b57f53cd0e3d57b97a2c9fabee1955` | Static schema contract requires exactly four ExternalOperation tables and exact declared constraints. |

## 3. Revalidated domain and identity constraints

### 3.1 Domain model

`ExternalOperationDomain` currently declares exactly:
- `PRODUCT`;
- `PAYMENT`;
- `OPERATIONAL`.

The envelope requires a user for PRODUCT and PAYMENT. PRODUCT requires generation_id. PAYMENT forbids generation_id and requires a versioned external-reference digest. The dedicated reminder operation is user-scoped, has no generation_id and forbids external-reference alias fields. Other user-scoped OPERATIONAL operations require user_id and generation_id together.

The coordinator has no AI-specific lock path. It routes PRODUCT through product context, PAYMENT through caller-owned payment locking, reminder through ReminderExternalOperationCapability, and other scoped OPERATIONAL through product context.

### 3.2 Fingerprint and HMAC identity

The existing fingerprint schema is explicitly payment-specific:
- its safe fields are plan_code, operation_variant, subscription_period_days, currency_code and amount_units;
- its builder emits a PAYMENT domain fingerprint;
- the identity type binds domain, user_id, provider, operation_type and versioned HMAC external-reference digest.

Do not reuse the payment allowlist or label an AI fingerprint as PAYMENT. An AI request needs a separately approved, privacy-safe identity contract. It must distinguish stable pre-call logical identity from a provider receipt/request identifier that may only exist after the call. Provider idempotency support must not be assumed.

### 3.3 Schema impact

The PostgreSQL schema structural test explicitly asserts exactly four tables:
- external_operations;
- external_operation_identity_aliases;
- external_operation_audit_events;
- external_operation_notifications.

It also validates the domain and identity constraints. An AI domain or AI-specific identity semantics therefore cannot be introduced by changing only the Python enum or coordinator. SQLite and PostgreSQL artifacts, constraints, manifests, adapter behavior and tests would need a separately versioned and separately approved migration plan. No DDL is authorized by this audit.

## 4. Backend capability state

### SQLite

A concrete SQLite ExternalOperation adapter exists inside `sqlite_payment_capabilities.py`, but it is intentionally PAYMENT-only and requires the payment lock. It must not be widened or relabelled to support AI.

The current SQLite USER_DATA capability implements AI consent, reservation and authorization. It does not expose:
- canonical AI ExternalOperation prepare/claim/transition operations;
- durable invocation-start marker;
- project-owned accounting event and budget bucket operations;
- typed provider evidence settlement;
- evidence-only completion after user revoke/close.

The SQLite lock-order tracker has no AI budget/request/operation resource tracking.

### PostgreSQL

The current session delegates capability construction to a builder. The source inspected here does not provide an AI accounting capability set or concrete PostgreSQL ExternalOperation repository adapter. Existing schema artifacts and static structural tests are not runtime adapter or database-parity evidence.

PostgreSQL AI dispatch must remain unavailable until real adapters and independent-connection concurrency tests exist.

## 5. Existing tests and their limits

The current AI UoW tests cover consent, quota reservation and sequential authorization outcomes. The current ExternalOperation domain and repository tests cover existing domains and contract behavior. The PostgreSQL schema tests statically inspect the DDL artifact.

These test artifacts do not establish:
- AI domain/envelope/identity correctness;
- atomic AI request + ExternalOperation + project budget reservation;
- T2 invocation marker serialization against revoke/account close;
- survival of minimum evidence after revoke/close;
- exactly-once provider usage settlement;
- AI SQLite/PostgreSQL parity across independent connections.

No tests were executed during this revalidation. Test definitions are not reported as passing.

## 6. Required design boundary before source implementation

The minimum safe design must reuse the canonical ExternalOperation lifecycle and journal, not create a second AI journal. It must add only the narrow AI purpose/capability contracts needed for the already documented AI_DISPATCH, AI_EVIDENCE and AI_DELIVERY boundaries.

Before implementation:
1. Reconcile G463/G467 lock acquisition order versus mutation order. Keep these concepts separate in the contract.
2. Resolve the global serialization key against G42's complete bucket key `(period, provider_code, model_route, currency_basis)`.
3. Define AI's stable pre-call logical identity and its separate provider evidence correlation.
4. Define a typed provider-usage/no-charge evidence contract and exact pricing version binding.
5. Define project-owned accounting event and bucket ownership, independent of deletable user usage rows.
6. Resolve D-05/O-113 retention, linkage, purpose, access and duration before changing lifecycle deletion behavior.
7. Define T2/T5 behavior so revoke/close blocks new dispatch but cannot erase evidence for a committed invocation marker.
8. Add TDD cases against real SQLite transaction boundaries, then real PostgreSQL independent-connection parity tests before enabling PostgreSQL.

No provider network I/O may occur while database locks are held. UNKNOWN must remain potentially billable and must not be released or retried without authoritative evidence.

## 7. Implementation boundary

This document does not authorize:
- changing ExternalOperationDomain or fingerprint/identity semantics;
- modifying ExternalOperation SQL schemas or manifests;
- creating migrations or running migration tooling;
- changing TransactionPurpose, UoW protocols or backend adapters;
- changing /ask, admin reconciliation or lifecycle deletion;
- running tests, compile, CI/Actions or runtime checks;
- accessing Neon/production, calling Telegram/provider APIs, merging or deploying.

The current /ask and legacy reconciliation paths remain unchanged until the owner/legal gates and exact source/test scope are resolved.

## 8. Result

G461's central conclusion is reconfirmed at the current branch snapshot: canonical ExternalOperation machinery is reusable in principle, but AI needs a narrow domain and transaction-capability extension. The present PAYMENT adapter, PRODUCT context and generic OPERATIONAL route are not safe substitutes.

Status: source and test-artifact revalidation only. No behavior or runtime state changed.
