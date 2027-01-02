# G284 — Approved O282 architecture incorporation and implementation dependency map

## Status and scope

This document incorporates the owner's approval of O282-01 through O282-05 and translates the approved direction into a dependency-ordered implementation map.

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `495463026a2efe683be546ee7c64394503214f23` (G283)
- Date: 2026-12-24
- Owner status: O282-01..O282-05 approved in the recommended wording.

This is documentation and static planning only. No source, tests, schema, migrations, database, Neon, GitHub Actions, Telegram/provider calls, deployment, merge, or PR workflow changes are authorized or performed.

## 1. Approved decisions — normative architecture

| Decision | Approved direction | Required consequence |
|---|---|---|
| O282-01 | One shared TransactionManager owns session/transaction lifecycle; purpose-specific narrow compositions | No domain manager may independently begin/commit/rollback/close a transaction participating in a composed operation |
| O282-02 | PaymentTransactionCapability is sole owner of payment-scope lock | ExternalOperation payment capability must not independently acquire payment-scope lock |
| O282-03 | One shared AuthorizationFenceCapability in each dispatch-capable UoW | Every dispatch-capable composition uses the same durable per-user fence row/version/block state |
| O282-04 | ExternalOperation lease/fencing is canonical for reminder provider effect | Reminder occurrence may track schedule identity/state but cannot independently authorize the Telegram effect |
| O282-05 | Session factory cleans partial allocation before raising; successful return transfers cleanup ownership to manager | Factory is exception-safe; manager owns cleanup only after session return |

These approvals are architectural only. They do not authorize any code or test changes.

## 2. Target composition model

The TransactionManager is the only transaction lifecycle owner. Each operation purpose receives a narrow capability set backed by the same session and transaction.

### 2.1 Candidate capability compositions

| Purpose / workflow | Required capability composition | Network boundary |
|---|---|---|
| Payment prepare/claim/finalize/reconcile | UserAuthorizationFence + PaymentTransaction + PaymentExternalOperation (without a second payment lock) | Provider/Telegram calls outside the transaction |
| Reminder dispatch authorization | UserAuthorizationFence + ReminderOccurrence + Product/Task read/authorization + ExternalOperation | Telegram send only after marker transaction commits |
| AI request authorization/reservation | UserAuthorizationFence + AI consent/quota/accounting + ExternalOperation where a provider effect is tracked | AI provider call only after authorization/reservation transaction commits |
| Product/task mutation | Product/Generation capabilities; include fence only where the action is an authorization-sensitive external dispatch or the approved lifecycle contract requires it | No provider I/O in transaction |
| Generation lifecycle | Generation capability under shared TransactionManager lifecycle; add fence only for operations whose semantics require authorization serialization | No provider I/O in transaction |
| Readiness | Read-only readiness capability only | No writes and no provider I/O |

This table defines target compositions, not existing implemented capabilities. In particular, reminder and AI compositions do not yet exist as proven runtime wiring.

### 2.2 Shared transaction ownership rules

1. A composed operation opens exactly one session and one transaction through TransactionManager.
2. All participating capabilities receive handles to that same transaction.
3. No participating repository convenience method may silently open a second UoW.
4. Only TransactionManager performs commit, rollback, and final close after a session is successfully returned by the factory.
5. The factory must clean all partially allocated resources before raising; no resource ownership transfers on failed construction.
6. Purpose validators reject extra capabilities and reject a capability set that omits a required capability.
7. No transaction remains open during Telegram, AI provider, payment provider, or other network I/O.

## 3. Lock and fencing model

### 3.1 Normative acquisition sequence

For a dispatch-capable operation, the orchestration layer must follow the approved fence-first rule:

1. Acquire/lock the single per-user AuthorizationFence row.
2. Read and validate its monotonic version and blocked/revoked state.
3. Acquire the workflow/domain locks in one globally documented order.
4. Validate consent, entitlement, task/generation revision, reminder occurrence identity, and lease validity as applicable.
5. Create or transition the ExternalOperation record and persist the invocation marker/fencing token in the same transaction.
6. Commit the transaction.
7. Only then call the provider/Telegram.
8. Persist the outcome through a new purpose-specific transaction; ambiguous outcomes remain UNKNOWN/NEEDS_REVIEW and are not blindly retried.

This sequence must be reconciled with G34 lifecycle semantics and O203 lock-order constraints before implementation. The exact complete lock order is not yet proven.

### 3.2 Payment lock ownership

PaymentTransactionCapability owns `lock_payment_scope(user_id)`. ExternalOperation methods used by payment workflows must accept the caller-owned UoW/transaction and must not acquire the payment lock independently.

A future implementation must audit all coordinator call sites that currently use internal scope locking and introduce a caller-owned seam where needed. No lock method is removed or changed in this document.

### 3.3 Reminder lease ownership

ExternalOperation owns the canonical provider-effect lease/fencing token. ReminderOccurrence remains the durable schedule occurrence identity and may retain scheduling metadata, but it must not be a second independently advancing provider-effect lease authority.

The reminder occurrence, current fence snapshot, relevant task/generation authorization, and ExternalOperation invocation marker must be coordinated atomically before Telegram I/O.

## 4. Dependency-ordered work packages

### WP01-D — Composition contract design (documentation first)

Purpose: specify the exact backend-neutral interfaces and purpose capability matrix for the approved architecture.

Required outputs:
- one canonical transaction/session lifecycle contract;
- exact capability membership per purpose;
- one shared fence interface and ownership semantics;
- caller-owned ExternalOperation operations for each composed workflow;
- canonical payment-lock ownership;
- factory exception-safety and ownership-transfer contract;
- prohibited nested-UoW patterns and network boundary rules.

Preconditions:
- reconcile G34 O1..O5;
- resolve O203-06 quota semantics for AI-related compositions;
- resolve legal/retention constraints that affect durable authorization, consent, audit, and recovery;
- complete schema and repository ownership reconciliation;
- provide a globally ordered lock/resource proof or explicitly bounded per-purpose lock proofs.

No source changes are part of WP01-D documentation.

### WP01-E — Reminder dispatch seam design

Purpose: translate O246-01..05 and approved O282-03/O282-04 into a precise caller-owned atomic UoW contract.

Must specify:
- same transaction contains fence lock/check, occurrence validation, lease validation, task/generation and consent/entitlement checks, and ExternalOperation marker;
- ExternalOperation lease/fencing is canonical;
- close/revoke precedence and marker semantics;
- post-commit Telegram boundary;
- UNKNOWN/NEEDS_REVIEW recovery and no blind resend;
- durable occurrence revision/idempotency and stale worker handling.

Preconditions: WP01-D contract; G34 lifecycle decisions; reminder timezone/interval semantics and retention gates reconciled.

### WP01-F — AI dispatch/accounting seam design

Purpose: translate approved fence semantics and O203 decisions into a bounded AI request transaction.

Must specify:
- fence and consent/revoke serialization;
- quota reservation and global/user budget lock order;
- provider invocation marker before the AI call;
- cost ceiling and settlement/reconciliation behavior;
- UNKNOWN outcome handling and user-visible response delivery;
- deletion and revocation interactions;
- no AI provider call while a DB transaction is open.

Preconditions: O203-06 quota semantics resolved; AI cost/retention policy approved; G34 and legal/retention gates resolved.

### WP01-G — Payment composition reconciliation

Purpose: reconcile the approved single payment-lock owner with ExternalOperationCoordinator caller-owned operations.

Must specify:
- all payment lock call sites and their lock acquisition order;
- one canonical lock acquisition per composed operation;
- no independent payment lock in ExternalOperation capability;
- exact recovery and refund operation identity;
- provider evidence and amount/recipient matching.

Preconditions: provider refund/renewal semantics verified; G34 lifecycle and retention decisions resolved.

### WP01-H — Concrete adapter and schema implementation planning

Purpose: map approved contracts to concrete SQLite and PostgreSQL/Neon adapters without prematurely editing either.

Must specify:
- schema ownership and migration order;
- constraints/indexes and idempotency keys;
- transaction isolation/locking differences;
- exact SQL lock and CAS semantics;
- rollback and failure behavior;
- parity/concurrency evidence required for each supported backend.

Preconditions: WP01-D through WP01-G contract decisions; schema reconciliation; separate explicit approval for schema/source implementation.

## 5. Blocking decisions and evidence gates

The following remain open and block concrete implementation where applicable:

1. G34 O1..O5: lifecycle vocabulary/transitions, retry evidence, immutable procedure graphs, separate notification worker, and ambiguous legacy APPLIED quarantine.
2. O203-06: AI quota semantics and accounting/lock boundaries.
3. O-113-01..10 and related D decisions: consent, data retention, audit, deletion, and privacy/legal boundaries.
4. Provider semantics: refund amount/sign/representation and recurring chain identity assumptions.
5. Global lock order: the manager does not enforce order; all participating call sites and resource edges must be reconciled.
6. Schema/repository ownership: current legacy storage and new protocols must be mapped before SQL adapter implementation.
7. Runtime composition: current production entry points still use legacy storage paths; new protocol declarations are not proof of runtime wiring.
8. Backend evidence: SQLite and PostgreSQL/Neon behavior require their own approved tests and concurrency evidence; static review is insufficient.

No gate is considered resolved merely because this document lists it.

## 6. Permission boundary

The O282 approval does not grant permission for:
- source-code edits or deletions;
- test authoring, test execution, compile, lint, or runtime checks;
- SQL/DDL/schema/migration work;
- Neon or any database operation;
- GitHub Actions, CI, branch/PR workflow changes, merge, or deployment;
- Telegram/provider calls, payment actions, billing, production configuration, or release.

Each future implementation slice requires its own exact permission packet and explicit approval. Documentation/static review may continue within the existing project permissions.

## 7. Recommended immediate next step

Continue with a documentation-only WP01-D contract draft, first reconciling the exact current lock call sites and ExternalOperationCoordinator call patterns. Do not design concrete SQL or edit source until the G34, quota, legal/retention, schema, and lock-order gates have been addressed.
