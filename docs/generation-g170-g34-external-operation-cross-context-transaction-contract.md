# G170 — candidate G34 ↔ ExternalOperation cross-context transaction contract

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: architecture-only proposal derived from G34, G158 and G169; requires owner review and separate implementation approval.

## 1. Purpose

G170 defines a candidate boundary for the account_delete.v1 Telegram cancellation step when the lifecycle procedure uses the generic ExternalOperation mechanism approved in G148.

It addresses four concrete risks found in G169:
- duplicate Telegram dispatch if both lifecycle and payment workers own the provider call;
- lifecycle progress without exact provider-operation evidence;
- mismatched transaction/lock ordering between generation lifecycle and payment storage;
- accidental mixing of G34 aggregate state with ExternalOperation provider-effect state.

G170 does not approve G34, choose D-01..D-10/O-113, authorize source/schema/test changes, or create a runtime integration.

## 2. Two state machines, two authorities

### G34 lifecycle aggregate and step

G34 owns:
- account-delete operation identity and immutable procedure version;
- generation CLOSING fence;
- ordered lifecycle step records and dependencies;
- deletion-ledger append/receipt;
- bounded cleanup checkpoints and postconditions;
- final generation CLOSED/COMPLETED state;
- lifecycle notification intent.

### ExternalOperation PAYMENT effect

ExternalOperation owns:
- canonical provider-effect identity for disabling auto-renew;
- payment-specific immutable fingerprint and HMAC alias;
- claim lease, fencing version and durable invocation-attempt state;
- Telegram provider request/response evidence;
- UNKNOWN/NEEDS_REVIEW/reconciliation state;
- exact local subscription/chain synchronization result and payment-side audit.

Neither aggregate state machine replaces the other:
- ExternalOperation SUCCEEDED means the exact provider effect is confirmed and local payment state has been synchronized.
- It does not mean the account deletion procedure is complete.
- G34 step SUCCEEDED means its declared external dependency is satisfied; it does not itself prove the provider request was made exactly once.

## 3. Correlation without identity contamination

Candidate linkage:
- G34 step stores an opaque `external_operation_id` reference and a bounded expected operation type.
- ExternalOperation remains domain PAYMENT, with its approved PAYMENT identity tuple.
- Do not set ExternalOperation generation_id to the G34 generation. P0 PAYMENT envelope invariant forbids generation_id.
- Do not add generation_id to the PAYMENT fingerprint or canonical identity.
- Do not put raw Telegram charge IDs in the lifecycle step or generic lifecycle audit.
- If a reverse lookup is required, use a dedicated relation/reference with approved retention, not a second payment journal.

The lifecycle step's reference is correlation, not authority to dispatch. Only the ExternalOperation gateway may cross the Telegram provider boundary.

For the same subscription chain, user cancellation, admin cancellation and account-delete cancellation must resolve to the same canonical ExternalOperation identity. Actor authorization and lifecycle operation ID are not part of provider-effect identity. The lifecycle step may reference the existing operation if the effect is already disabled and exactly reconciled.

## 4. Candidate transactional phases

Every phase below is a local DB transaction. All Telegram/network calls occur between transactions, never inside one.

### Phase A — prepare account deletion and cancellation intent

Candidate transaction:
1. validate user/account request and exact generation;
2. acquire the documented cross-context lock order (see section 5);
3. create G34 account_delete operation and commit generation ACTIVE→CLOSING fence;
4. create/claim the lifecycle cancellation step under the immutable procedure version;
5. prepare-or-get the canonical ExternalOperation cancellation identity;
6. store the opaque ExternalOperation reference on the lifecycle step;
7. append both context audit events atomically where they share the same UoW;
8. commit.

No Telegram call occurs in Phase A. A crash after commit is recoverable from the two durable records.

If a matching ExternalOperation already exists:
- verify exact user/provider/operation identity and immutable fingerprint;
- never create a second provider-effect identity for a different actor;
- reuse only if its current state and evidence permit the lifecycle dependency to proceed;
- UNKNOWN/NEEDS_REVIEW blocks dispatch and lifecycle advancement.

### Phase B — claim and persist invocation boundary

Candidate transaction:
1. acquire payment lock and exact payment/chain rows in deterministic order;
2. validate ExternalOperation status, lease token and fence;
3. validate exact linked lifecycle operation/step is still current and authorized;
4. create durable invocation attempt and transition CLAIMED→RUNNING/INVOCATION_STARTED;
5. append payment-side operation audit and update lifecycle step to external-in-flight/awaiting-result (exact G34 step vocabulary must be approved);
6. commit.

Only after commit may the gateway invoke editUserStarSubscription.

If process crashes after Phase B commit, outcome is UNKNOWN. Do not retry merely because no response was persisted.

### Phase C — provider result and exact local finalization

After network response/evidence is available, a new local transaction:
1. acquire locks in the same global order;
2. re-read exact lifecycle operation/step and ExternalOperation token/fence;
3. verify provider evidence through the trusted verifier;
4. synchronize exact subscription and chain auto_renew state;
5. transition ExternalOperation to SUCCEEDED (or UNKNOWN/NEEDS_REVIEW);
6. append payment-side audit;
7. if success is confirmed, mark the G34 external step SUCCEEDED and append lifecycle step/aggregate audit in the same transaction;
8. commit.

If any exact rowcount, fence, evidence or audit check fails, roll back all local finalization changes. Provider effect may already have occurred; preserve a recoverable UNKNOWN/NEEDS_REVIEW state and do not blindly invoke again.

### Phase D — continue lifecycle

Only after the cancellation step is SUCCEEDED or has an explicitly approved verified skip outcome may G34 proceed to:
- append deletion event;
- verify exact ledger receipt;
- perform bounded cleanup;
- verify postconditions;
- finalize generation closed.

ExternalOperation cannot trigger these steps by itself. A separate lifecycle worker owns progression.

## 5. Lock-order conflict identified

G158 mandates for PAYMENT writes:
1. payment_user_locks row;
2. exact payment/intent/subscription rows;
3. ExternalOperation row;
4. aliases;
5. audit/outbox.

G34 requires generation close fence and lifecycle operation/step transitions, but the inspected G34 proposal does not define a global lock order when an account-delete step also touches payment rows.

If one code path locks generation first then payment, while another locks payment first then generation, PostgreSQL can deadlock. SQLite BEGIN IMMEDIATE may serialize more broadly but does not remove the need for one documented order.

### Candidate global order for cross-context account-delete transactions

Subject to G34 owner review and implementation-level verification:
1. payment_user_locks row for the exact user (when the transaction touches payment state);
2. lifecycle subject/generation fence row;
3. exact payment intent/payment/subscription/chain rows in deterministic table order;
4. ExternalOperation row;
5. identity aliases in deterministic sorted order;
6. lifecycle operation/step rows;
7. append-only audit and notification/deletion-ledger outbox intents as final writes;
8. commit.

Transactions that do not touch payment state may start at the lifecycle fence. No transaction may acquire a payment lock after it has already acquired a lifecycle fence if it will then touch payment state.

This candidate order must be validated against all existing lifecycle/product lock paths before it is accepted. If it cannot be made globally consistent, redesign the cross-context transaction boundary before implementation rather than suppressing deadlocks with retries.

## 6. Failure and recovery matrix

| Failure point | ExternalOperation | G34 lifecycle | Safe recovery |
|---|---|---|---|
| Before Phase A commit | No durable operation | No close fence | User may retry request |
| After Phase A commit, before claim | PREPARED/CLAIMED_NOT_DISPATCHED | CLOSING; step pending | Resume from durable records |
| After Phase B commit, before network call | RUNNING marker exists | Step in-flight | UNKNOWN; no automatic retry, proof issuer may not assume call was never started after marker |
| Provider timeout/connection loss | UNKNOWN | external step unresolved | Trusted reconciliation only |
| Provider confirms, Phase C DB fails | RUNNING/UNKNOWN depending persisted response | step unresolved | Reconcile durable response/provider state; no repeat |
| Phase C commits | SUCCEEDED | external step SUCCEEDED | Lifecycle may advance to deletion ledger |
| Deletion-ledger append/receipt fails | SUCCEEDED | ledger_pending/needs_review | Reconcile exact ledger event; do not repeat Telegram cancellation |
| Cleanup partially fails | SUCCEEDED | cleanup_pending/needs_review | Resume bounded cleanup checkpoints only |
| Final user notification times out | SUCCEEDED | lifecycle COMPLETED with delivery unknown | Notification worker recovery only; never rerun cancellation/cleanup |

A durable response received from Telegram must not be confused with a fully finalized local payment state. Conversely, a local success flag without exact provider evidence is not sufficient.

## 7. Privacy revoke distinction

The current /revoke_privacy path does not cancel subscriptions and explicitly retains payment/subscription records. G170 does not add a cancellation step to privacy_revoke.v1.

Any change to this behavior requires:
- a separate product/legal decision;
- updated user-facing disclosure;
- G34 procedure revision;
- O-113/D-04/D-10 policy alignment;
- separate source/schema approval.

## 8. Required design acceptance before implementation

- G170-A01 G34 and ExternalOperation aggregate/step responsibilities are non-overlapping and explicit.
- G170-A02 One lifecycle step references one exact ExternalOperation; no duplicate provider-effect identities by actor.
- G170-A03 PAYMENT operation remains generation_id=NULL.
- G170-A04 Raw Telegram identifiers do not enter lifecycle/generic audit fields.
- G170-A05 Only ExternalOperation gateway can dispatch Telegram cancellation.
- G170-A06 Prepare/claim/invocation marker/response/finalization phases are durable and recoverable.
- G170-A07 No network I/O occurs inside UoW.
- G170-A08 Shared local finalization is atomic for subscription/chain, ExternalOperation status/audit and lifecycle step outcome.
- G170-A09 One global lock order is proven deadlock-safe across all relevant paths.
- G170-A10 UNKNOWN blocks G34 ledger/cleanup progression until reconciled.
- G170-A11 Inbound subscription updates cannot forge outbound invocation evidence.
- G170-A12 G34 notification worker cannot rerun payment/lifecycle side effects.
- G170-A13 SQLite/PostgreSQL parity and crash/failure injection pass.
- G170-A14 Retention/deletion rules for both contexts are approved and compatible.

No tests were authored or run for G170.

## 9. Decisions and permissions still required

Before implementation:
- approve or amend G34-O1..O5;
- resolve D-01, D-02, D-04, D-09, D-10 and O-113 as mapped by G168;
- resolve Telegram Bot API chain-reference semantics;
- approve the candidate cross-context correlation and global lock-order contract;
- separately approve exact source files, schema/migration scope and tests.

The G170 proposal does not authorize any source, test, schema, migration, DB, Telegram, GitHub Actions, compile, production, deployment, merge or PR workflow action.

## 10. Current state

G169 confirms that current revoke/account-delete flows do not implement G34 lifecycle orchestration. G170 defines a candidate integration boundary only. No runtime behavior changed. Production/payment readiness remains NOT ESTABLISHED.
