# G228 — G34 close, privacy revoke and payment handoff: exact current-source gap audit

**Status:** read-only static source audit  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Scope:** current `bot.py` account-delete/revoke handlers and `commercial_storage.py` deletion/payment writers. No runtime or concurrency claim.

## 1. Exact source baseline

| File | Blob SHA |
|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |

Relevant source locations below are from these exact fetched blobs.

## 2. Current account deletion sequence

### 2.1 Handler: `bot.py::confirm_delete_me` (around lines 706–735)

Current flow:
1. User sends explicit confirmation `УДАЛИТЬ`.
2. Handler calls `get_subscription_for_cancellation(user_id)`.
3. If an active subscription is returned, handler calls Telegram `edit_user_star_subscription(..., is_canceled=True)`.
4. If Telegram does not confirm, handler raises and stops.
5. It calls `mark_subscription_cancelled(user_id, exact telegram_charge_id)`.
6. If local synchronization returns false, handler raises and stops.
7. It then calls `delete_account_data(user_id)`.
8. Only after all steps does it send the success message.

Positive controls:
- User confirmation is explicit.
- Telegram is called before local account-data deletion.
- Local cancellation is tied to exact Telegram charge ID.
- Failure response does not claim deletion succeeded.
- The user is warned that Telegram auto-renew may already have been disabled even if local deletion failed.

### 2.2 Storage: `mark_subscription_cancelled` (around lines 3484–3530)

The function:
- acquires `payment_user_locks` and uses PostgreSQL `FOR UPDATE`;
- updates the active subscription only for exact `user_id + telegram_charge_id`;
- if the shadow chain exists, updates the exact chain in the same local transaction;
- rolls back on rowcount mismatch and commits once on success.

This is a payment-scoped transaction, but it does not include the later account-data deletion transaction or a G34 lifecycle step receipt.

### 2.3 Storage: `delete_account_data` (around lines 3440–3482)

The function:
- opens its own `get_db()` connection;
- deletes reconciliation confirmations and a list of user-owned product/AI/consent/intent/recovery/snapshot/progress/profile rows;
- updates all subscription rows for the user to `status='cancelled', auto_renew=0`;
- retains payment ledger rows;
- commits independently.

It does **not** acquire `payment_user_locks`, does not accept a caller-owned connection/UoW, and does not check a lifecycle generation/close fence. Therefore the exact subscription cancellation and subsequent account cleanup are two separate transactions.

## 3. Current privacy revoke sequence

### 3.1 Handler: `bot.py::confirm_privacy_revoke` (around lines 552–580)

The handler requires explicit `ОТКАЗ` confirmation and calls `revoke_privacy_consent(user_id)`. Its user-facing notice correctly states that payment history/events/reconciliation and subscription remain, and that privacy revoke does not cancel the subscription.

### 3.2 Storage: `revoke_privacy_consent` (around lines 3400–3440)

The function:
- opens its own transaction;
- deletes operator AI reconciliation confirmations for the user's requests;
- deletes privacy acceptance, financial profile, diagnostic progress/snapshots, plans/tasks/reminders, AI consent/usage/requests, expense breakdown, payment intents and payment recovery confirmations;
- commits once.

It intentionally does not delete the payment ledger or subscription and does not cancel auto-renew. It also has no shared authorization fence with AI dispatch or delivery, and no G34 close generation.

Important consequence: payment inbox events and payment records are retained, but pending payment intents and payment recovery confirmations are deleted. This distinction must be preserved in the future data/retention contract; privacy revoke is not account deletion.

## 4. Current payment synchronization boundary

The following operations use the payment user lock in the inspected source:
- checkout claim;
- subscription activation and renewal paths;
- `mark_subscription_cancelled`;
- `sync_subscription_auto_renew`;
- orphan payment ledger creation;
- payment inbox finalization.

By contrast, `delete_account_data` updates subscription rows without acquiring that lock. This is a source-confirmed missing serialization boundary, not a proven live race. The exact two-session PostgreSQL interleaving still requires test evidence.

## 5. G34 / ExternalOperation gap

Current runtime does not show:
- a durable lifecycle close fence before external cancellation;
- a G34 procedure/step record for account deletion;
- a deletion-ledger receipt before destructive cleanup;
- an ExternalOperation ID linked to the Telegram cancellation step;
- a durable invocation marker before Telegram call;
- a durable UNKNOWN/reconciliation state if Telegram cancellation succeeds but local sync fails;
- a single transaction that composes exact payment cancellation evidence, ExternalOperation finalization and lifecycle-step advancement;
- cleanup checkpoints and postcondition verification before CLOSED.

Existing handler sequencing is a useful legacy path but is not equivalent to the approved G34 + ExternalOperation architecture.

## 6. Failure windows

| Window | Current behavior visible in source | Required target behavior |
|---|---|---|
| Telegram rejects cancellation | Handler stops before local delete | Preserve state; surface rejection |
| Telegram accepts cancellation; local sync fails | Handler stops; tells user auto-renew may already be off; no durable ExternalOperation receipt is visible in this path | Durable UNKNOWN/needs-review operation; reconcile exact Telegram history; never blindly repeat |
| Local cancellation commits; process stops before delete | Subscription auto-renew is locally disabled; user data remains | G34 step checkpoint allows safe resume without repeating Telegram effect |
| Payment/renewal races with close | Cancellation path uses payment lock, later delete does not | One shared authorization/close precedence and payment mutex protocol |
| Delete transaction fails | Its local transaction should roll back; previous Telegram/local cancellation may already have committed | Durable close workflow records partial progress and resumes safely |
| Revoke races with AI provider dispatch/delivery | Revoke deletes AI rows but has no common fence with /ask | Authorization fence; preserve potentially billable evidence; suppress delivery after revoke |
| Revoke occurs during active subscription | Payment/subscription retained, auto-renew unchanged | Preserve this distinct semantic; do not silently cancel subscription |

## 7. Required target transaction choreography

This is a design requirement, not an approved source patch:

1. Acquire the per-user authorization/close fence and establish the close generation.
2. Persist G34 account-delete procedure and the Telegram cancellation step.
3. Prepare the canonical ExternalOperation using the approved PAYMENT identity/fingerprint rules.
4. Commit the durable invocation marker before calling Telegram.
5. Call Telegram outside the DB transaction.
6. On definitive provider evidence, atomically persist exact local auto-renew/chain synchronization, ExternalOperation terminal evidence and G34 step result using one composed UoW.
7. On timeout/uncertain result, persist UNKNOWN/needs-review and block dependent cleanup.
8. Only after all external operations are confirmed and the required deletion-ledger receipt exists, execute bounded cleanup with checkpoints.
9. Verify postconditions and finalize CLOSED; notification delivery remains a separate worker.

The global lock order and exact interaction between the authorization fence, lifecycle row and payment mutex must be proven before implementation.

## 8. Acceptance tests required

- G228-A01: account deletion with no subscription.
- G228-A02: exact active subscription cancellation succeeds and local payment/chain rows match.
- G228-A03: Telegram definitive rejection leaves all local user data intact.
- G228-A04: Telegram timeout after possible provider acceptance produces UNKNOWN; no blind second call.
- G228-A05: provider confirms cancellation but local DB commit fails; durable reconciliation resumes without repeating the provider effect.
- G228-A06: process crash after cancellation commit but before cleanup resumes from G34 checkpoint.
- G228-A07: payment activation vs close fence in two independent PostgreSQL sessions; one linearization outcome only.
- G228-A08: delayed successful_payment after close is retained as payment evidence/review and does not silently reopen entitlement.
- G228-A09: delete cleanup cannot start before deletion-ledger receipt.
- G228-A10: cleanup batch failure rolls back/checkpoints safely and does not falsely mark CLOSED.
- G228-A11: privacy revoke preserves subscription and payment ledger while deleting only its approved user-data set.
- G228-A12: privacy revoke racing with AI reservation before invocation marker prevents provider dispatch.
- G228-A13: privacy/AI revoke after invocation marker preserves minimum billable evidence but prevents later answer delivery.
- G228-A14: SQLite/PostgreSQL parity for all state transitions and recovery.
- G228-A15: all transitions are idempotent and fenced against stale workers.

## 9. Blockers and permissions

Still open:
- G34-O1..O5 and D-01/D-02/D-04/D-05/D-08/D-09/D-10;
- O-113-01..10 legal/retention decisions;
- payment provider evidence semantics and trusted verifier;
- concrete ExternalOperation adapter, TransactionManager and composed Payment UoW;
- proven global lock order and D-08 disposable PostgreSQL target.

No new source, tests, schema, migration, DB, compile, Actions, Telegram/provider API, production or deployment permission is granted by this audit. A focused implementation/test packet must be separately approved.

## 10. Conclusion

**The current account-delete and privacy-revoke handlers have useful safeguards, but they do not implement the complete G34 close saga or a shared user authorization fence.** Account deletion's Telegram cancellation, local payment synchronization and product-data cleanup are separate steps/transactions; cleanup itself does not acquire the payment mutex. Privacy revoke is intentionally different and must remain so.

This is a static finding only. No live race or production failure is claimed.
