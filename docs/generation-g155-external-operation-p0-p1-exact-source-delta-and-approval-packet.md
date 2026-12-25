# G155 — ExternalOperation P0/P1 Exact Source Delta and Approval Packet

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** exact scope proposal only; no source-change approval requested or inferred  
**Depends on:** G148–G154, G106, G131–G153

## 1. Purpose

G155 converts the approved O150-01..08 decisions and G154 contract refinements into a file-by-file implementation proposal with exact current-branch SHA preconditions.

This is an approval packet, not an implementation. No source file, schema, migration, test, database, Telegram integration, CI, production, deployment, merge or PR workflow was changed.

The work is split deliberately:
- **P0:** source-level domain/repository/coordinator contracts and transaction capability interfaces;
- **P1:** persistent SQLite/PostgreSQL adapters, composed transaction managers, readiness adapter and payment capability adapters;
- **P2/P3:** refund/cancellation orchestration and narrow existing handler integration;
- **P4:** acceptance tests and controlled integration evidence.

P0 source approval would not authorize P1, schema, tests, provider integration or production.

## 2. Current source SHA preconditions

All values below were fetched from the exact working branch during G155 preparation. Any changed SHA invalidates the corresponding patch until re-fetched and re-reviewed.

| File | Current SHA | Current relevant locations |
|---|---|---|
| `external_operation.py` | `18ab2b92b7b81efc3832c8810d95fb812cead97a` | envelope lines 98–148; record lines 150–196; reconciliation 310–344; lease expiry 346–374; transition graph near module top |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` | UoW Protocol lines 135–245; repository Protocol lines 248–255 |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` | coordinator 36–314; prepare 107; claim 132; mark_running 175; finish 208; expire_lease 242; reconcile 278 |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` | fingerprint value 115 onward; generation-bound builder 160 onward |
| `readiness_contracts.py` | `bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d` | ReadinessRepository Protocol starts at line 106 |
| `application_ports.py` | `71f7b9778026059951da403cd41958d29ade0150` | existing generic application ports; no payment/external-operation composed UoW |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | backend connection/context helper `get_db()` starts at line 103 |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | initializer line 32; chain DDL line 45; chain access/update functions around 611–714, 986, 1161, 1233–1241; event finalizer line 1528; chain listing 1605; admin reconciliation finalizer 4114 |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | purchase `_buy` line 561; chain cancellation handler around 1100–1180; user cancellation around 1180–1260; refund handler around 1300–1510 |

The line numbers are orientation only; implementation must use exact symbol names and re-check SHA/line ranges immediately before any authorized edit.

## 3. P0 — exact source contract delta proposal

### P0-1 — `external_operation.py`

**Permitted symbols/areas if separately approved:**
- `ExternalOperationEnvelope` and validation:
  - add opaque `workflow_id: UUID | None`;
  - add explicit non-secret reference canonicalization/key-version metadata and fingerprint schema version;
  - require PAYMENT external-effect operations to have a canonical reference identity;
  - preserve PRODUCT generation_id validation exactly; PAYMENT must continue to reject generation_id.
- Add immutable canonical identity value object:
  - domain, user_id, provider, operation_type, external-reference digest alias/version;
  - fingerprint compared separately from the unique identity;
  - typed conflict error for same identity/different fingerprint.
- Add PAYMENT-specific fingerprint builder:
  - deterministic versioned canonical serialization;
  - strict scalar allowlist;
  - no generation_id and no reuse of generation-only builder;
  - reject unknown fields/types.
- Add a verified reconciliation result type that is not treated as proof merely because it is a dataclass. Construction/use must be restricted to the trusted reconciliation service boundary.
- Refine transition helpers:
  - separate expired CLAIMED release from expired RUNNING → UNKNOWN;
  - keep UNKNOWN non-claimable automatically;
  - exact status/token/fencing requirements remain mandatory.
- Remove any public state-transition path that accepts a bare `evidence_verified: bool` as sufficient proof.

**Do not change:** PRODUCT generation fence semantics, unrelated domains, existing successful state transitions except the narrowly specified CLAIMED expiry contract.

### P0-2 — `external_operation_repository.py`

**Permitted Protocol delta:**
- canonical identity lookup;
- atomic `insert_operation_if_absent` / prepare-or-get with fingerprint conflict behavior;
- digest alias lookup/registration semantics for key rotation;
- exact CLAIMED expiry/release method separate from RUNNING expiry;
- transaction-bound audit insertion and rowcount/CAS guarantees;
- separate read-only ExternalOperation query Protocol for readiness.

Repository contract must guarantee:
- same identity + same fingerprint → existing canonical operation;
- same identity + different fingerprint → typed conflict;
- aliases from different still-valid HMAC key versions resolve to one operation;
- concurrent prepare cannot create two operations;
- audit is inserted only with first prepare;
- no nested connection, implicit commit, DDL or network I/O.

### P0-3 — `external_operation_coordinator.py`

**Permitted coordinator delta:**
- add caller-owned UoW methods such as `prepare_in`, `claim_in`, `mark_running_in`, `finish_in`, `expire_claimed_in`, `expire_running_in`, `reconcile_in`;
- preserve standalone wrappers only when they open a purpose-bound UoW and delegate to the same `*_in` methods;
- no nested UoW when a caller-owned composed transaction is supplied;
- require verified evidence from the trusted reconciliation boundary, never a caller boolean;
- inject per-operation lease policy; remove the two-minute constructor default as an implied production policy;
- preserve exact fencing, status checks and audit/state atomicity;
- make network I/O impossible inside coordinator/UoW methods.

### P0-4 — new `transaction_uow.py`

Add G106-compatible contracts only:
- `TransactionPurpose` with PREPARE, CLAIM, FINALIZE, RECONCILE and READINESS purposes;
- `TransactionManager` Protocol;
- `ComposedUnitOfWork` Protocol;
- purpose-bound Payment and ExternalOperation capabilities;
- a distinct read-only readiness capability with no mutating methods.

Rules:
- one manager owns one connection and one transaction;
- one commit or rollback;
- no nested UoW;
- no raw connection to handlers;
- READINESS + write=True rejected before SQL;
- no AI, product, reminder or lifecycle capability in payment UoW;
- no network inside transaction.

No concrete DB driver implementation belongs in P0.

### P0-5 — `readiness_contracts.py`

Only if needed after collision review:
- add read-only operation-schema/readiness DTOs and Protocol methods;
- keep the current ReadinessRepository contract compatible;
- no mutating methods in the read-only capability;
- no schema creation or repair from readiness.

### P0 exit criteria

P0 is complete only when:
1. the contract types and exact methods are internally consistent;
2. no PAYMENT type requires or fabricates generation_id;
3. identity alias rotation cannot duplicate an operation;
4. reconciliation is verifier-bound;
5. CLAIMED and RUNNING expiry have distinct exact-CAS semantics;
6. readiness is structurally read-only;
7. transaction-bound coordinator calls cannot open nested UoWs;
8. all changes are reviewed against the SHA preconditions above.

P0 alone does not persist operations and does not make refunds production-ready.

## 4. P1 — exact new persistence and transaction adapter proposal

These are new files and require a separate P1 source approval plus schema/migration approval.

| New file | Responsibility | Required behavior |
|---|---|---|
| `external_operation_sqlite.py` | SQLite implementation of operation repository/UoW | caller-owned connection, atomic operation+audit, alias uniqueness, exact CAS, SQLite locking contract |
| `external_operation_postgres.py` | PostgreSQL implementation | equivalent observable semantics, row locks/isolation, alias uniqueness, exact CAS |
| `transaction_sqlite.py` | SQLite TransactionManager/composed UoW | one connection/transaction for Payment + ExternalOperation |
| `transaction_postgres.py` | PostgreSQL TransactionManager/composed UoW | same transaction and lock semantics |
| `payment_repository.py` | PaymentOwnerKey and PaymentUnitOfWork Protocol | exact payment, intent, event, chain, subscription and refund-review capabilities |
| `payment_sqlite.py` | SQLite transaction-bound Payment adapter | uses same connection as ExternalOperation |
| `payment_postgres.py` | PostgreSQL transaction-bound Payment adapter | parity with SQLite |
| concrete readiness adapter (name to be fixed before P1) | read-only schema/version/constraint check | NOT_READY on missing/incompatible schema; no DDL/DML |

The operation and digest-alias schema must be versioned and migrated explicitly. No migration location or DDL is authorized by this packet. Do not append these migrations to `init_commercial_db()` or any application startup initializer.

## 5. P2/P3 — payment integration boundaries

These changes require separate exact approval after P0/P1 and schema readiness.

### P2 — payment application capability
- New `payment_refund_coordinator.py`: generic operation state + Payment UoW + ExternalOperation UoW composition.
- Prepare/claim/RUNNING commit before provider call.
- On provider success, local payment/refund/event/chain updates and operation SUCCEEDED + audit commit atomically.
- If Telegram success is confirmed but local commit fails, reconcile and finalize locally; never repeat provider call.
- Refund and auto-renew cancellation remain separate operations linked by workflow_id.
- Cancellation success is not undone if refund later fails.

### P3 — Telegram gateway and existing handlers
- New `telegram_stars_refund_gateway.py`: narrow gateway for refund, auto-renew cancellation and complete transaction-history retrieval; typed definitive/unknown outcomes.
- `commercial.py`: restrict integration to the exact refund handler, exact chain cancellation handler and user cancellation path after compatibility review. Keep invoice purchase and unrelated commands out of this patch.
- `commercial_storage.py`: only the exact payment/chain/event functions needed for the new capability; no broad rewrite or unrelated schema cleanup.
- Cancellation identity uses the exact first charge ID stored on the matching `telegram_subscription_chains.initial_charge_id`; missing/ambiguous mapping blocks Telegram call.
- Refund identity uses the exact original charge being refunded, not the latest subscription charge unless they are identical by verified record.

## 6. P4 — tests and evidence (not authorized yet)

Candidate test files:
- `tests/test_external_operation_contracts.py`
- `tests/test_external_operation_repository.py`
- `tests/test_external_operation_postgres.py`
- `tests/test_payment_refund_operations.py`
- `tests/test_payment_refund_postgres.py`
- existing `tests/test_payment_event_finalization.py` only if a specific regression test is required by approved P2/P3 scope.

Required evidence includes:
- HMAC dual-read/alias rotation and concurrent prepare;
- same identity/same fingerprint idempotency and mismatch conflict;
- verifier provenance, complete pagination, exact recipient/amount;
- CLAIMED safe release vs RUNNING UNKNOWN;
- stale owner/fencing rejection;
- one transaction across payment + operation + audit;
- rollback/failure injection;
- no network inside transaction;
- exact first-charge chain identity and multiple chains per user;
- SQLite/PostgreSQL observable parity;
- readiness read-only SQL proof.

No tests have been authored or run under G155.

## 7. Required approvals and explicit exclusions

To begin **P0 source edits**, the owner must explicitly approve the P0 file list and exact scope in Section 3. This G155 document is not that approval.

To begin **P1**, obtain separate approval for:
- all new adapter files;
- exact schema/DDL and migration artifact;
- SQLite/PostgreSQL transaction ownership and lock behavior.

To begin **P2/P3**, obtain separate approval for exact payment source functions and gateway/handler changes.

To author or execute tests, obtain separate approvals. GitHub Actions remain prohibited before 2027-01-01 absent separate explicit permission.

Still prohibited without separate explicit approval:
- any database access or modification;
- Telegram API or live payment/refund/cancellation;
- production, Infrlo, Neon production or deployment;
- merge, PR base/state/close changes;
- billing/paid service activation.

G34 and O-113 remain separate lifecycle/legal/retention blockers.

## 8. Current readiness conclusion

- Owner decisions O150-01..08: approved and recorded in G153.
- Contract refinement G154: completed and readback-verified.
- Exact P0/P1 source delta: mapped in G155.
- Source implementation: not started under this packet.
- Schema/migration: not approved.
- Tests/compile/Actions: not run.
- Telegram integration/live payments: not performed.
- Refund/cancellation production readiness: not certified.

**Requested next approval:** P0 source edits only, limited to the five file areas in Section 3. P1 adapters, schema, tests, P2/P3 integration and all runtime/production actions remain outside that request.
