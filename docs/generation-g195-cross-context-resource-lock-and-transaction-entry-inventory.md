# G195 — Cross-Context Resource, Lock and Transaction Entry Inventory

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** read-only static inventory; documentation only; no implementation authorized.

## 1. Purpose

G195 is the next evidence step after G194. It turns the existing G175/G180 lock-order findings and the current repository Protocols into a resource-level inventory for the proposed UserAuthorizationFence.

It does not select a final global lock order. In particular, it does not adopt either the generation-first or payment-first candidate from earlier design notes. The concrete adapters and several runtime entry points are absent from the inspected source, so a complete total order cannot yet be proven.

## 2. Evidence and inspected branch snapshot

The inventory uses the following exact branch evidence:

| Source | Blob SHA | What it establishes |
|---|---|---|
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | Legacy connection lifecycle and SQLite migration transaction |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | Generation UoW and row-lock/CAS Protocol only |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Generation-bound product UoW Protocols; module states they are unused by current bot runtime |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Durable occurrence/lease/delivery authorization Protocols only |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | Existing payment and AI SQL transaction/lock patterns, as previously inspected in G180 |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | ExternalOperation persistence contract; no concrete adapter in the inspected source |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | Caller-owned UoW contract and payment-scope coordination |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` | Transaction-purpose/capability Protocols, not a concrete manager |

Related design evidence: G170, G175, G180, G192, G193 and G194.

No database was opened, no locks were exercised, and no concurrency or runtime tests were run. This is a source-contract inventory, not a claim about live database lock state.

## 3. Transaction entry-point inventory

| Context / entry family | Current transaction boundary | Known lock/resource behavior | Cross-context status |
|---|---|---|---|
| Diagnostic/profile storage | Legacy functions call `get_db()` independently and commit their own writes | SQLite migration path uses `BEGIN IMMEDIATE`; ordinary profile/progress functions do not show a shared generation fence | No shared UserAuthorizationFence; potential recreate/write-after-cleanup race remains |
| Payment mutations | Individual `commercial_storage.py` functions own their transaction and commit | `payment_user_locks` insert/select; PostgreSQL row lock; exact payment/intent/subscription/chain revalidation | Local payment discipline exists; no atomic shared lifecycle UoW |
| AI reservation | Individual AI accounting transaction | PostgreSQL advisory transaction lock for period budget; SQLite `BEGIN IMMEDIATE` | Not serialized with privacy/AI revoke or G34 close fence |
| AI settlement | Individual AI request transaction | PostgreSQL request row `FOR UPDATE`, then usage aggregate; SQLite `BEGIN IMMEDIATE` | Not serialized with deletion of in-flight AI evidence |
| AI reconciliation prepare | Individual transaction | PostgreSQL request row is locked before confirmation upsert | Opposes reconcile path lock order in G180 |
| AI reconciliation finalize | Individual transaction | PostgreSQL confirmation row then request row then usage row | Potential deadlock with prepare path; no runtime deadlock observed |
| Privacy revoke / account delete | Legacy handler/storage transaction(s) | User-scoped delete loops; no common close fence across product/AI/payment/reminder contexts | Can race with independent writes and in-flight work |
| Product repositories | Protocol only in inspected root module | Context-bound UoW is specified; adapter lock acquisition is unknown | No concrete runtime lock evidence |
| Generation repository | Protocol only in inspected root module | `lock_generation`, CAS state and row_version specified | No concrete runtime lock evidence |
| Reminder delivery | Runtime legacy flow plus pure repository Protocol | Protocol defines occurrence lease, delivery authorization and fenced completion; legacy worker has separate read/send/update calls | No proven serialization with revoke/close |
| ExternalOperation | P0 model/repository/coordinator contracts | Caller-owned UoW; payment-scope lock expected before payment-domain operation work | No persistent SQLite/Postgres adapter or schema in inspected source |

## 4. Resource catalogue and ownership

| Resource | Primary authority | Current evidence | Must not be assumed |
|---|---|---|---|
| UserAuthorizationFence / consent generation | Consent authorization (proposed) | No concrete implementation found in inspected source | A handler-level consent read is not a lock or durable authorization |
| Generation row / close fence | G34 lifecycle | Generation UoW Protocol specifies exact row lock and CAS | Protocol does not prove a concrete row lock exists |
| `payment_user_locks` | Payment | Repeated local payment mutation pattern | It does not serialize AI, product, reminder or lifecycle writes |
| Payment / intent / subscription / chain rows | Payment | Exact revalidation and conditional updates in payment functions | Do not lock these after acquiring lifecycle rows unless a globally proven order permits it |
| ExternalOperation row | ExternalOperation | P0 repository contract | Contract does not prove SQL uniqueness, durable lease or rollback |
| ExternalOperation aliases | ExternalOperation | P0 identity alias contract | Key rotation/alias lookup order is not a substitute for user-scope serialization |
| AI request row | AI accounting | Request-level PostgreSQL row locks and SQLite write transaction | It is not currently bound to consent generation or lifecycle close |
| AI reconciliation confirmation | AI accounting | Separate row lock/upsert | Existing prepare/reconcile order is inverted in PostgreSQL |
| AI usage aggregate | AI accounting | Period budget/advisory lock and row update | It is not the same resource as per-user authorization fence |
| Product rows | Product | Generation-bound Protocols | No concrete adapter/lock order inspected |
| Reminder occurrence / lease | Reminder delivery | Lease/fence Protocols | A lease alone does not prove authorization against a newer close/revoke fence |
| Deletion ledger / receipt | G34 lifecycle | Required by G34 design; no runtime client/adapter established in inspected path | Do not begin cleanup before exact receipt verification |
| Audit / notification outbox | Owning context | Proposed in G34/ExternalOperation contracts | No common append/commit implementation established |

## 5. Confirmed and unresolved lock-order edges

### 5.1 Confirmed local order: payment

The inspected payment pattern is:

1. create/find the per-user `payment_user_locks` row;
2. lock that row on PostgreSQL;
3. read and revalidate exact payment-related records;
4. conditionally update the relevant payment/intent/subscription/chain state;
5. commit within the storage function.

This is the strongest existing local serialization pattern in the reviewed payment code. It does not establish a total order with lifecycle, AI or consent resources.

### 5.2 Confirmed inversion risk: AI reconciliation

G180's static source trace remains the current documented finding:

- prepare: `ai_requests` → `ai_request_reconciliation_confirmations`;
- reconcile: `ai_request_reconciliation_confirmations` → `ai_requests` → `ai_usage`.

For the same request and an existing confirmation row, PostgreSQL can form a wait cycle. This is a source-level risk, not an observed deadlock. A canonical AI order and real PostgreSQL concurrency test remain required before release.

### 5.3 Unresolved cross-context edges

The inspected evidence does not establish safe ordering for:

- UserAuthorizationFence ↔ generation close fence;
- UserAuthorizationFence ↔ AI request/reconciliation rows;
- generation close fence ↔ payment_user_locks;
- generation close fence ↔ product writes;
- generation close fence ↔ reminder delivery authorization;
- payment_user_locks ↔ ExternalOperation row/aliases;
- lifecycle step ↔ ExternalOperation terminal finalization;
- consent revoke ↔ in-flight AI settlement;
- reminder send ↔ close/revoke;
- product task update ↔ reminder occurrence advancement.

These edges must be resolved from concrete adapter/callsite code before a global order is approved.

## 6. Transaction-boundary hazards

### G195-F01 — HIGH: no concrete shared transaction manager

`get_db()` opens and closes a connection but does not provide a shared application UoW or centrally own commit/rollback. Existing storage functions own their commits. The generation, product and reminder modules define Protocols only. ExternalOperation P0 defines caller-owned UoW methods but has no concrete persistent adapter in the inspected source.

**Consequence:** cross-context atomicity described in G170/G194 is not implemented by the current contracts alone.

### G195-F02 — HIGH: existing committing helpers cannot be nested inside a future shared UoW

Calling legacy storage functions from inside a new UoW may open another connection and commit independently. That would split one intended state transition across transactions.

**Required constraint:** any approved adapter integration must use connection-accepting low-level methods or a refactored single-connection repository surface. No nested `get_db()` and no inner commits inside a shared UoW.

### G195-F03 — HIGH: AI reconciliation order is inconsistent

The PostgreSQL request/confirmation lock inversion described in G180 remains an unresolved source-level risk in this inventory.

### G195-F04 — HIGH: close/revoke is not a common write fence

Legacy deletion/revocation and the independent profile, AI, product and reminder paths do not demonstrably acquire one common user/generation fence. A successful cleanup transaction therefore does not prove that another independent writer cannot recreate state afterward.

### G195-F05 — HIGH: provider invocation cannot be inside the DB transaction

Telegram and AI provider calls must remain outside database locks. The durable invocation marker must commit before the call; exact provider outcome and local state finalization must be committed afterward. A timeout after invocation marker is UNKNOWN unless trusted evidence proves no call began.

### G195-F06 — MEDIUM: reminder Protocol and live worker are different evidence layers

The reminder Protocol specifies lease-bound delivery authorization and UNKNOWN outcomes. The legacy worker's separate read/send/schedule calls do not prove that this contract is wired into runtime.

### G195-F07 — MEDIUM: lifecycle/product/reminder lock acquisition is unknown

Protocol signatures describe intended semantics, but without adapters the first lock and subsequent resource order cannot be measured or verified.

## 7. Required inventory closure before implementation

A machine-checkable lock-order matrix must be built from concrete transaction entry points and must include, for every path:

- function/callsite and operation purpose;
- database connection identity and transaction start/commit/rollback;
- first acquired lock and exact resource key;
- every subsequent row/table lock in order;
- implicit locks caused by unique constraints, foreign keys and upserts;
- advisory locks and their key derivation;
- whether a helper opens another connection or commits internally;
- CAS predicate, rowcount requirement and rollback behavior;
- SQLite equivalent and PostgreSQL equivalent;
- external call boundary and durable invocation marker;
- interaction with revoke/close and stale worker rejection.

The inventory must cover every overlap pair, not just each subsystem in isolation. Disjointness may be used only when enforced by keys/constraints and demonstrated from code.

## 8. Proposed work order (not implementation authorization)

1. Resolve the AI reconciliation lock inversion in a separately approved narrow source patch.
2. Enumerate concrete runtime callsites for consent, AI reservation/settlement, reminder delivery, product mutation, payment mutation and close/revoke.
3. Identify which callsites can touch the same user's state and which resources are co-acquired.
4. Define the UserAuthorizationFence transaction API and its relation to G34 generation close fence; do not merge their authorities.
5. Define one total lock order, or split incompatible transitions using durable outbox/handoff records.
6. Implement concrete adapters only after G34/O-113/D-01/D-02/D-04/D-05/D-09/D-10 dependencies and exact owner approvals are resolved.
7. Add SQLite parity, PostgreSQL independent-connection concurrency, rollback, crash and stale-worker tests.
8. Verify readiness through a genuinely read-only capability; readiness checks must not migrate or mutate schema.

## 9. Acceptance criteria

- G195-01: every concrete transaction entry point is represented in the resource matrix.
- G195-02: every overlapping resource pair has a documented acquisition order or an enforced disjointness proof.
- G195-03: AI prepare and reconcile use one canonical PostgreSQL row-lock order.
- G195-04: no legacy helper opens a second connection or commits independently inside a shared UoW.
- G195-05: UserAuthorizationFence and G34 close fence have explicit, non-overlapping responsibilities.
- G195-06: payment lock ordering remains stable and is compatible with ExternalOperation integration.
- G195-07: product writes and reminder authorization serialize against close/revoke.
- G195-08: provider/network I/O occurs only after durable invocation authorization and outside DB transactions.
- G195-09: SQLite and PostgreSQL have equivalent observable state transitions under concurrency/failure injection.
- G195-10: no cleanup begins before required deletion-ledger receipt verification.
- G195-11: stale workers cannot write or dispatch after a newer fence/CAS version.
- G195-12: read-only readiness checks perform no DDL, writes or lock-taking mutations.

## 10. Explicit non-actions and readiness

This generation is documentation-only:
- no source or test files changed;
- no schema/migration changed;
- no compile or tests run;
- no database/Neon branch inspected or modified;
- no Telegram or AI provider API called;
- no GitHub Actions run;
- no production, deployment, merge or PR workflow action performed.

The inventory does not establish a globally safe lock order, concrete adapter readiness, runtime race freedom or production readiness.

**Conclusion:** G194's shared per-user fence is a necessary design boundary, but the current repository contains several independent transaction families and interface-only repositories. G195 identifies the resources and missing edges that must be resolved before implementing that fence. The PostgreSQL AI reconciliation inversion remains a separately documented high-priority risk. Production/payment/AI readiness remains NOT ESTABLISHED.
