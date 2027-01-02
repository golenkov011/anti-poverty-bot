# G286 — WP01-D capability ownership and purpose lock-order matrix

## 0. Status, baseline, and scope

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `1740ba77fb6e675bdfae0e2902af448d02003994` (G285)
- Date: 2026-12-24
- Scope: documentation-only architecture reconciliation and static contract matrix.
- No source code, tests, schemas, migrations, database/Neon, GitHub Actions, Telegram/provider calls, deployment, merge, or PR workflow changes.

G286 follows the owner's approval of O282-01..O282-05 and O246-01..O246-05, plus the previously approved O203 decisions. It does not treat the unresolved G34 owner decisions or O203-06 quota semantics as approved.

This document distinguishes:
- **Current evidence** — what the branch's interfaces and implementations presently expose.
- **Target contract** — the architecture required by approved decisions.
- **Candidate lock sequence** — a design proposal for review, not a proven safe global order and not authorization to implement.

## 1. Decisions and constraints that govern this matrix

### 1.1 Approved and normative

- **O282-01:** one shared TransactionManager owns session/transaction lifecycle; each workflow receives a narrow purpose-specific capability composition.
- **O282-02:** PaymentTransactionCapability is the sole owner of payment-scope lock; ExternalOperation payment capability must not independently acquire it.
- **O282-03:** each dispatch-capable UoW uses one shared AuthorizationFenceCapability.
- **O282-04:** ExternalOperation lease/fencing is canonical for the reminder provider effect; ReminderOccurrence retains schedule identity/revision, not an independent provider-effect lease authority.
- **O282-05:** session factory cleans partial allocation before raising; successful session return transfers cleanup ownership to TransactionManager.
- **O246-01:** durable per-user UserAuthorizationFence with monotonic version/block state, distinct from G34 lifecycle.
- **O246-02/O246-03:** ExternalOperation owns the provider effect; reminder occurrence identifies the schedule occurrence; no independent competing lease authority.
- **O246-04:** fence/version, consent, entitlement, opt-in, task state/revision, occurrence lease validation and ExternalOperation invocation marker are coordinated atomically before provider I/O.
- **O246-05:** close/revoke versus dispatch-marker ordering is resolved by commit order; after marker, preserve/reconcile potentially in-flight operation; no blind retry.
- **O203-01..O203-05:** retain the approved fence placement, close/payment precedence, AI revoke-after-invocation-marker semantics, reminder authorization boundary, and provisional lock-order constraints. See their owner-approved source packet for exact wording.
- **G148/O150:** one generic ExternalOperation system; canonical identity/fingerprint/evidence/lease/recovery contracts apply; UNKNOWN is not automatically claimed or retried.

### 1.2 Unresolved and not to be silently inferred

- **G34 O1..O5:** lifecycle state vocabulary/transitions; safe step retry evidence; immutable versioned procedure graphs; separate notification worker; quarantine ambiguous legacy APPLIED operations.
- **O203-06:** quota semantics remain unresolved.
- Legal/retention decisions O-113-01..10 remain open.
- Payment provider refund/recurring semantics and trusted evidence assumptions remain subject to verification.
- Exact schema ownership and adapter behavior are not established by Protocol declarations.
- No global lock order has been proven by a two-session wait-for/concurrency analysis.

These unresolved matters are gates, not implementation details to guess.

## 2. Canonical ownership matrix

| Capability / resource | Sole logical owner in target design | Other participants may do | Prohibited ownership duplication |
|---|---|---|---|
| Session, connection, begin/commit/rollback/close | TransactionManager (after successful factory return) | Capabilities use the same transaction-bound session | Repository convenience UoWs opening a second session inside a composed operation |
| Partial session allocation cleanup | Session factory | Report construction failure | Manager closing a session it was never successfully returned |
| Per-user authorization fence and monotonic version | AuthorizationFenceCapability backed by UserAuthorizationFence | Dispatch UoWs read/check/update it within their transaction | Separate fence copies or independent fence lock managers |
| Payment-scope lock | PaymentTransactionCapability | Payment ExternalOperation methods persist using the already-locked transaction | PaymentExternalOperationCapability or coordinator acquiring it a second time |
| External provider-effect identity/status/lease/fencing/audit | ExternalOperation capability/repository under caller-owned UoW | Domain workflows request transitions and supply typed evidence | Reminder/payment/AI-specific competing provider-effect journals or lease authorities |
| Reminder schedule occurrence identity/revision | ReminderOccurrence / reminder queue capability | Track due time, schedule revision, cancellation and occurrence outcome | Reminder lease independently authorizing Telegram send |
| Product/generation owner context | Product/Generation capability for the exact immutable user/generation context | ExternalOperation validates context supplied by caller | Treating separate Protocols as proof they share one row lock/transaction |
| Task lifecycle and task revision | Task/lifecycle capability, subject to G34 resolution | Dispatch composition validates exact task/revision | Coordinator inventing or owning task state transitions |
| AI consent, quota, user/global budget, usage settlement | AI accounting capability, subject to O203-06 | AI workflow requests a bounded reservation/settlement | Multiple independent quota/budget locks with undocumented order |
| Readiness projection | ReadinessQueryCapability | Read-only queries | Any mutation capability or provider I/O |

The table names target ownership. It does not claim that every target capability already exists or is wired.

## 3. Purpose-specific capability and transaction matrix

| Purpose | Required capabilities in target composition | Lock/serialization requirements | External network boundary |
|---|---|---|---|
| Payment prepare/claim/finalize/reconcile | AuthorizationFence + PaymentTransaction + PaymentExternalOperation + required audit/evidence persistence | Fence first; PaymentTransactionCapability acquires payment scope once; ExternalOperation persists under the same transaction without another payment lock | Provider call outside transaction; marker/claim committed before invocation; outcome persisted in a later transaction |
| Reminder dispatch authorization | AuthorizationFence + ReminderOccurrence + task/product/generation authorization + ExternalOperation | Fence first; exact generation/task and occurrence revisions validated; canonical ExternalOperation lease/fencing controls provider effect | Commit marker before Telegram; result persisted later; uncertain outcome becomes UNKNOWN/NEEDS_REVIEW |
| AI request reservation/invocation | AuthorizationFence + AI consent/entitlement/quota/budget + ExternalOperation if invocation is represented as provider effect | Fence first; quota and global budget order must be settled after O203-06 and wait-for analysis | Commit reservation/marker before AI provider; settle/reconcile later; no provider call in open transaction |
| Product/task mutation without external dispatch | Product/Task + Generation where required by owner identity/lifecycle | Exact immutable owner context; serialize generation/task revision writers; fence only if lifecycle/authorization contract requires it | No provider I/O |
| Generation lifecycle | Generation capability under shared TransactionManager; fence only when operation is dispatch-capable or approved lifecycle semantics require it | Generation state CAS/row lock; interaction with task and fence depends on G34 decisions | No provider I/O |
| Readiness | ReadinessQueryCapability only | Read-only transaction; no write lock or mutation capability | No provider I/O |

A purpose-specific UoW must be backed by exactly one physical session and one database transaction. Passing multiple Protocol objects does not establish this; the concrete adapter must prove it.

## 4. Candidate per-purpose acquisition sequences

The sequences below are **candidate design orders** for subsequent proof. They are intentionally not labeled globally safe. A concrete adapter must map each logical lock to actual SQL/SQLite operations and prove that every competing path follows a compatible order.

### 4.1 Payment workflow

Candidate sequence:

1. TransactionManager opens one payment-purpose transaction.
2. AuthorizationFenceCapability locks the user's fence row and validates version/block state.
3. PaymentTransactionCapability locks the user's payment scope exactly once.
4. Payment workflow validates payment/subscription state and provider-operation identity.
5. ExternalOperation capability reads/creates/transitions the operation row, lease/fencing state and audit in the same transaction; it does not reacquire payment scope.
6. Commit.
7. Invoke provider outside transaction if this step requires an external effect.
8. Persist typed outcome/reconciliation evidence in a new transaction with the same applicable fence/payment ordering.

Proof requirements:
- all payment writers and account-close/payment-precedence paths use the same payment lock owner;
- no path takes payment scope and then tries to acquire AuthorizationFence;
- external-operation identity uniqueness and row CAS are atomic;
- failed/ambiguous provider calls preserve UNKNOWN semantics and are never blindly repeated.

### 4.2 Reminder dispatch

Candidate sequence:

1. TransactionManager opens one reminder-dispatch transaction.
2. Lock/check AuthorizationFence and capture the monotonic fence version.
3. Validate the exact generation/product context and task state/revision under the agreed lifecycle contract.
4. Lock/validate the exact ReminderOccurrence identity and schedule revision; stale/cancelled/replaced occurrences fail closed.
5. Acquire/validate the canonical ExternalOperation lease/fencing state and persist the invocation marker in the same transaction.
6. Commit.
7. Call Telegram.
8. Persist success or uncertainty in a new transaction using canonical ExternalOperation identity/fencing; update occurrence projection consistently.

Important boundary:
- ReminderOccurrence may have scheduling/claim metadata, but it cannot independently grant authority to call Telegram.
- If a legacy reminder claim/lease remains during transition, it must be proven to be a subordinate scheduling reservation or removed from provider-effect authorization. It must not be a second lease/fencing authority.
- The exact ordering between task row, occurrence row and ExternalOperation row remains a candidate until all writer paths and indexes/CAS behavior are mapped.

### 4.3 AI request

Candidate sequence, pending O203-06:

1. TransactionManager opens one AI-purpose transaction.
2. Lock/check AuthorizationFence; validate current consent/revoke version.
3. Validate entitlement and AI feature permission.
4. Reserve per-user quota and global budget in a deterministic order selected only after O203-06 is resolved.
5. Persist request/invocation identity and provider marker/lease as required by the approved ExternalOperation model.
6. Commit.
7. Call AI provider outside transaction.
8. In a later transaction, settle actual usage/cost and persist response-delivery state; uncertain provider outcomes remain reconcilable.

Do not finalize the order between per-user quota and global budget in this document. The earlier static wait-for analysis identified possible AI settlement/revoke/delete-account inversions. Choosing an order before resolving those competing paths would create false certainty.

### 4.4 Product/task mutation

For a mutation that does not cause an external dispatch:

1. Open a purpose-specific transaction through TransactionManager.
2. Lock/validate the exact generation and product/task owner context in a documented order.
3. Apply row-version/CAS transition and related records atomically.
4. Commit.

If the mutation also authorizes an external effect, it is no longer this purpose: use the dispatch-capable composition and acquire AuthorizationFence first.

### 4.5 Generation lifecycle

1. Open one generation-purpose transaction.
2. Apply the G34-approved lifecycle transition using exact user/generation identity and expected row version.
3. Coordinate task/product state only in the same transaction if the lifecycle contract requires atomicity.
4. Commit.

Whether the fence participates in a given lifecycle transition is determined by the approved authorization/dispatch semantics, not by mechanically adding it to every generation operation. G34 O1..O5 remain unresolved, so this is not ready for implementation.

### 4.6 Readiness

1. Open a read-only readiness transaction.
2. Expose only ReadinessQueryCapability.
3. Perform no writes, lock acquisition for mutation, or network I/O.
4. Commit/close through TransactionManager.

## 5. Cross-purpose lock conflict matrix

| Pair of workflows | Potential shared resources | Required proof |
|---|---|---|
| Payment ↔ account close/revoke | AuthorizationFence, payment scope, subscription/user state, ExternalOperation | One precedence rule; no reverse acquisition; close cannot bypass a committed marker |
| Reminder ↔ account close/revoke | AuthorizationFence, generation/task, occurrence, ExternalOperation | Fence-first atomic marker; close/revoke commit order decides whether dispatch may begin |
| AI ↔ account close/revoke | AuthorizationFence, consent, quota/budget, AI request/ExternalOperation | Invocation-marker versus revoke ordering; settlement/revoke/delete cannot form a cycle |
| AI ↔ reminder | AuthorizationFence; potentially task/product/user rows and shared budgets if configured | Shared fence acquired first; no cross-domain lock inversion; unrelated budgets must not be coupled |
| Product/task ↔ generation lifecycle | Generation row, task/product rows, owner context | One order for all writers; exact revision/CAS behavior |
| Payment ↔ reminder/AI | AuthorizationFence and user-level lifecycle/consent rows; payment scope only in payment | Fence is common first lock; non-payment workflows must not acquire payment scope |
| Any writer ↔ readiness | Read-only projection rows | Readiness must not escalate to write locks or mutate state |

This matrix lists plausible conflicts, not proof that each pair currently shares a concrete SQL lock. Concrete schema/adapter mapping is a separate required artifact.

## 6. Lock-order invariants required before implementation

1. **Fence-first for dispatch:** every dispatch-capable transaction locks/checks the same per-user fence before any domain-specific lock.
2. **Single payment-lock owner:** only PaymentTransactionCapability acquires payment scope.
3. **One transaction owner:** only TransactionManager owns begin/commit/rollback/close after factory success.
4. **No nested UoW:** composed workflows use caller-owned methods; standalone wrappers are prohibited inside a manager-owned transaction.
5. **No network in transaction:** Telegram, payment provider, and AI provider calls happen only after the invocation marker transaction commits.
6. **Canonical provider lease:** ExternalOperation is the sole provider-effect lease/fencing authority.
7. **Exact owner context:** generation/task/product operations use immutable user/generation/revision context and reject stale/mismatched values.
8. **Stable row order:** all writers that lock the same pair of resource classes follow the same order, or the design supplies a proof that the paths cannot overlap.
9. **CAS/unique constraints:** correctness cannot depend on Python-level prechecks alone; DB constraints and atomic compare-and-set behavior are required.
10. **Unknown outcome safety:** expired RUNNING becomes UNKNOWN; UNKNOWN is not automatically claimed; no blind resend/refund/rebill.
11. **Close/revoke precedence:** a committed close/revoke before marker blocks new dispatch; a committed marker before close/revoke is treated as potentially in flight and reconciled.
12. **No hidden commits:** repository methods used within a composition do not commit independently.

## 7. Current implementation gaps mapped to approved direction

| Gap from G285 | Target correction | Package |
|---|---|---|
| Payment lock declared on both payment and ExternalOperation capabilities | Remove duplicate lock ownership from ExternalOperation payment surface; coordinator becomes lock-neutral for caller-owned composition | WP01-D contract, then WP01-G implementation packet |
| Coordinator `_lock_scope()` acquires payment/product locks inside `*_in` methods | Split authorization/lock orchestration from pure caller-owned operation state transitions | WP01-D contract |
| Standalone coordinator methods open repository UoW | Retain only for explicitly standalone paths; forbid their use under manager composition | WP01-D |
| Manager supports only payment/readiness compositions | Add purpose-specific manager contracts for reminder, AI, product/task, generation only after prerequisites | WP01-E/F/H |
| Reminder occurrence has independent lease methods | Retain occurrence schedule identity/revision; make ExternalOperation lease/fencing canonical for provider effect | WP01-E |
| Product and Generation protocols are separate | Reconcile owner identity, lock semantics, same-session adapters and order | WP01-H |
| AI quota/budget lock order unresolved | Do not implement AI composition until O203-06 and wait-for graph are resolved | WP01-F |
| G34 lifecycle transitions unresolved | No lifecycle adapter/state-machine implementation until owner decisions | G34 gate |
| No proven cross-adapter concurrency behavior | Add SQLite/Postgres parity and two-session contention/deadlock tests after separate approval | WP01-H verification |

## 8. Required proof package before source changes

A future implementation permission packet must contain:

- exact source files/functions and current blob SHAs;
- a call-site inventory for every lock acquisition and every transaction-opening helper;
- capability composition diagram for each purpose;
- concrete mapping from each logical lock to SQL row/table/unique index or SQLite writer transaction;
- one lock-order graph with every competing writer path;
- cycle analysis and explicit unresolved edges;
- close/revoke/dispatch race timelines;
- external operation identity/lease/CAS and recovery behavior;
- reminder occurrence revision and canonical lease mapping;
- AI quota/budget semantics and cost ceilings;
- adapter session ownership and factory failure-cleanup proof;
- tests required for same-session composition, nested-UoW rejection, lock order, two-session races, UNKNOWN recovery, SQLite/Postgres parity;
- separate owner permission for each source/test/schema/DB/runtime action.

## 9. Exit criteria for WP01-D

WP01-D is not implementation-ready until all of the following are true:

- [ ] Payment lock has one owner in the interface contract.
- [ ] Coordinator caller-owned methods are lock-neutral and do not open nested UoWs.
- [ ] Purpose capability matrix is complete and consistent with O282.
- [ ] Reminder occurrence/provider lease ownership is unambiguous.
- [ ] AI quota/budget order is settled after O203-06.
- [ ] G34 lifecycle decisions are resolved for affected flows.
- [ ] All conflicting lock acquisition paths are inventoried.
- [ ] Global order or per-purpose conflict-freedom proof is documented.
- [ ] SQLite/Postgres adapter mappings and concurrency verification plan are approved.
- [ ] Legal/retention and provider-semantic prerequisites are resolved for the workflows being implemented.

Until these conditions are met, the proposed sequences are architecture candidates, not a claim of deadlock freedom or production readiness.

## 10. Recommended next action

Continue documentation-only work with a focused wait-for graph and lock-order proof-obligation register for the exact competing paths already identified (payment, account close/revoke, reminder dispatch, AI reserve/settle, task/generation lifecycle). Do not edit Python interfaces or coordinator code until a separate, exact owner permission packet is approved. G34, O203-06, legal/retention, schema ownership, provider semantics, and real adapter/concurrency gates remain independent.
