# G283 — Cross-domain transaction composition owner-decision packet

## Purpose

G282 found that the current transaction manager composes payment + UserAuthorizationFence + ExternalOperation, while product/task, generation, reminder dispatch, and AI accounting remain separate transaction owners or legacy storage paths.

This packet asks the owner to choose the next architecture boundary before any source implementation. It does not authorize code, tests, schema, database, provider, production, or deployment changes.

## Baseline

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `2bea3a09a6984d1883c9f17d3bf7b22a3468abd7` (G282)
- Related approved decisions: O246-01..05, O203-01..06, G148 Option A, WP01-A/B1/C1.
- Related open gates: G34 O1..O5, O203-06 quota semantics, O-113 legal/retention decisions, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, schema reconciliation, and global lock-order proof.

## Owner decisions

### O282-01 — Who owns transaction/session lifecycle across domains?

**Option A — One shared transaction manager with purpose-specific compositions (recommended).**

One backend-neutral transaction manager remains the sole owner of session creation, begin, commit/rollback, and close. It exposes narrow purpose-specific UoWs, each built from only the capabilities needed for that operation. A reminder-dispatch UoW, for example, can expose the same underlying transaction to fence, occurrence, generation/task authorization, and ExternalOperation capabilities without exposing a broad universal repository surface.

Advantages:
- One unambiguous owner of one physical transaction and its lifecycle.
- Enables atomic cross-domain sequences without nested UoWs.
- Preserves purpose-bound capability restriction and the existing WP01 seam.
- Makes it possible to assert that no network call occurs inside the transaction.

Costs:
- The manager and capability composition registry must grow carefully.
- Each purpose needs an explicit capability matrix and tests.
- Existing repository convenience methods that open their own UoW must not be used from an already-open composed UoW.

**Option B — Separate domain managers sharing a lower-level session coordinator.**

Payment, reminders, products, generation, and AI each own a domain manager, while a shared lower-level coordinator supplies a common session/transaction lifecycle.

Advantages:
- Domain managers remain smaller and domain-oriented.
- Existing repository abstractions may require less conceptual change.

Costs:
- The shared transaction handle must be passed explicitly across domain managers.
- It is easier to accidentally open nested or separate transactions.
- Ownership of commit/rollback/close can become ambiguous unless only the lower-level coordinator is allowed to perform it.

**Decision requested:** choose A or B. If B, the lower-level coordinator must be the sole commit/rollback/close owner and domain managers must accept a caller-owned transaction handle; they may not open independent sessions in a composed operation.

### O282-02 — Canonical owner of the payment-scope lock

Current `transaction_uow.py` declares `lock_payment_scope(user_id)` on both `PaymentTransactionCapability` and `PaymentExternalOperationCapability`.

**Option A — PaymentTransactionCapability is the sole lock owner (recommended).**

The caller acquires the per-user authorization fence first, then invokes `payment.lock_payment_scope(user_id)`. ExternalOperation methods operate on the caller-owned transaction and do not independently acquire the payment lock. The duplicate lock method is removed from the payment ExternalOperation capability in a separately approved source change.

Advantages:
- One obvious domain-lock owner.
- Lock order is visible at the orchestration boundary.
- Avoids accidental duplicate/re-entrant lock acquisition.

Costs:
- Coordinator paths that currently acquire payment scope inside `_lock_scope()` need a caller-owned/lock-already-acquired seam or a narrowly defined lock token.

**Option B — PaymentExternalOperationCapability is the sole lock owner.**

This centralizes payment locking beside operation mutations but makes the Payment capability's role less clear and still requires orchestration to guarantee fence-first ordering.

**Option C — Both methods remain as aliases.**

This is acceptable only if the adapter contract formally guarantees identical lock identity, re-entrancy, ordering, and no second physical acquisition. It is not recommended because the current protocols do not express those guarantees.

**Decision requested:** choose A, B, or C.

### O282-03 — How is the per-user fence exposed across dispatch domains?

O246-01 approved one durable per-user UserAuthorizationFence, separate from G34 lifecycle. This decision concerns capability exposure, not creating more fence records.

**Option A — One shared AuthorizationFenceCapability included in each dispatch-capable UoW (recommended).**

Payment, reminder, AI, and any other dispatch-capable composition receive the same interface backed by the same durable per-user fence row. Domain-specific capability sets remain narrow. The fence is acquired before domain locks.

**Option B — Domain-specific fence wrappers over one shared underlying fence.**

Each domain receives a wrapper with only the methods it needs, but every wrapper must use the same row, version, blocked state, and lock. No domain-specific fence state is permitted.

**Option C — Separate fence state per domain.**

Not recommended and inconsistent with the approved single per-user fence direction; it risks allowing one dispatch domain while another has been revoked.

**Decision requested:** choose A or B. Option C should be rejected.

### O282-04 — Canonical lease/fencing authority for reminder delivery

O246-03 already approved one canonical lease/fencing authority for the provider effect. A reminder-domain claim may remain only if it is the same lease or a fixed acquisition order is proven.

**Option A — ExternalOperation lease is canonical (recommended).**

The reminder occurrence remains the durable schedule identity and stores/references the operation identity. The provider-effect lease token and fencing version come from ExternalOperation. Reminder queue state may track scheduling and delivery outcome but cannot independently authorize a Telegram send.

**Option B — Reminder lease is canonical and ExternalOperation mirrors it.**

This is acceptable only if one token/version is authoritative and both records are updated atomically; there must not be two independently advancing fencing authorities.

**Option C — Two independent leases with a fixed acquisition order.**

Only consider if a formal wait-for proof demonstrates no cycle and the same transaction atomically coordinates both leases. This is more complex and is not recommended.

**Decision requested:** choose A, B, or C, preserving O246-03.

### O282-05 — Contract for partial session-factory allocation failure

The current manager invokes the session factory before entering its own try/finally. If the factory allocates a resource and raises before returning a session, manager cleanup cannot run.

**Option A — Factory is responsible for exception-safe construction (recommended).**

The factory contract guarantees: either it returns one fully constructed session and transfers cleanup ownership to the manager, or it releases every partially allocated resource before raising. It must not leak a connection/session on failure.

**Option B — Factory returns a staged allocation handle before session initialization.**

The manager owns the handle and can close it if session construction fails. This makes cleanup ownership more explicit but changes the factory protocol and adds lifecycle complexity.

**Decision requested:** choose A or B.

## Recommended combined direction

Recommended architecture is **O282-01 A + O282-02 A + O282-03 A + O282-04 A + O282-05 A**:

1. One transaction/session lifecycle owner.
2. Narrow purpose-specific compositions; never one universal capability superset.
3. One shared per-user fence, acquired before domain locks.
4. Payment lock belongs to Payment capability; ExternalOperation does not acquire it independently.
5. ExternalOperation owns the provider-effect lease/fencing authority for reminder delivery.
6. Session factory cleans partial allocation before raising and transfers ownership only after successful return.
7. All provider/network calls happen after the transaction commits.

This recommendation is an architectural proposal for owner approval, not an implementation instruction.

## Non-negotiable invariants

Any selected option must preserve:

- One connection and one transaction for each composed atomic operation.
- No nested UoW and no hidden independent commit.
- No provider/Telegram/network I/O while a database transaction is open.
- Fence-first lock order and one globally documented lock hierarchy.
- O246 close/revoke precedence: fence transition and dispatch marker serialize on the same row; close/revoke first prevents a new marker, marker first remains potentially in flight and is reconciled without blind resend.
- ExternalOperation UNKNOWN/NEEDS_REVIEW is never automatically retried without authoritative evidence.
- Immutable generation context is checked exactly; no silent substitution of a new active generation.
- Purpose-specific capabilities do not leak unrelated mutation, queue-scan, or schema-readiness methods.
- No implementation proceeds while mandatory G34, quota, legal/retention, and schema gates remain unresolved.

## What approval does and does not authorize

Approving these options authorizes only the documented architecture direction. It does not authorize:
- edits to Python source or tests;
- test authoring or execution, compilation, linting, or runtime checks;
- SQL, schema, DDL, migrations, or database/Neon operations;
- GitHub Actions, CI, PR, merge, or branch changes beyond this documentation;
- Telegram/provider calls, billing, production configuration, deployment, or release.

Each implementation slice still requires a separate, exact permission packet and approval.
