# G147 — Refund Concurrency and Reconciliation Current-State Audit

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** read-only static source audit and prior finding reconciliation  
**Status:** G139-F01/F02 remain open; G140 amount-evidence gap remains open; no new source change authorized or performed.

## 1. Scope and source snapshot

Reviewed current branch:
- `commercial.py` — `_find_telegram_invoice_payment_for_refund`, `_telegram_refund_confirmed`, `admin_refund`.
- `commercial_storage.py` — `mark_payment_refund_pending`, `mark_payment_refunded`, subscription update and chain review side effects.

Source blob SHAs:
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `commercial_storage.py`: `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`

Prior design/evidence documents re-read:
- G139 `16f6fb82f828ddb178b073e7da3f048cd32887ae`
- G140 `590379751a64fc967f93d5f0ce0996de4b8349fd`
- G141 `92a67d8402bc894d623934d5d01d61511b7fb6fb`

No tests, compilation, Telegram API calls, database access, Actions, deployment, merge or production changes were performed.

## 2. Current refund state transition

The storage function `mark_payment_refund_pending(charge_id)`:
1. Reads payment owner/status.
2. Acquires the per-user payment lock.
3. Re-reads the payment status.
4. Transitions `paid` to `refund_pending` conditionally.
5. Returns success for a payment already in `refund_pending`.

This provides a durable reservation before the refund API call and serializes the local transition. It does **not** create an exclusive external-operation lease or distinguish the handler that first reserved the refund from a concurrent retry handler.

## 3. G147-F01 — Concurrent handlers can both reach Telegram refund call

**Severity: MEDIUM — concurrency / ambiguous external side effect**  
**Status: confirmed by static control-flow review; no duplicate refund observed.**

Two handlers can both enter `/refund`:
- both can read the payment before either completes;
- both may observe `paid` or later `refund_pending`;
- local storage serializes the state transition, but returns success for the already-pending state;
- each handler then independently checks Telegram history;
- if both history reads occur before the outgoing refund is visible, both can proceed to `refund_star_payment`.

Telegram is expected to reject a second refund of the same original charge. Therefore this review does not claim that two refunds can actually be paid out. The confirmed weakness is that the application does not grant exclusive ownership of the external refund attempt, creating duplicate API calls and ambiguous concurrent recovery paths.

**Required design:** a durable operation claim/lease with exact charge identity, owner token, fencing/CAS and conservative UNKNOWN recovery. Do not hold a database transaction open during network I/O. The existing ExternalOperation pure Protocol/model is not yet evidence of a concrete persistent SQLite/PostgreSQL adapter or runtime wiring.

## 4. G147-F02 — Auto-renew cancellation is a separate side effect before refund reservation

**Severity: MEDIUM — saga / recoverability**  
**Status: confirmed sequence; no live failure observed.**

For a current subscription charge with auto-renew enabled, the handler:
1. calls Telegram to cancel auto-renew;
2. synchronizes local subscription state;
3. only then reserves `refund_pending`;
4. finally attempts the refund.

If step 3 fails after steps 1–2 succeed, auto-renew is already disabled but the refund has not started. The local code tells the operator not to repeat before reconciliation, but no durable parent operation represents the complete partially completed workflow.

**Required design:** treat auto-renew cancellation and refund as two distinct durable external operations in one recoverable saga. A confirmed cancellation must not be automatically reversed. The user/operator state must distinguish “auto-renew disabled; refund not yet initiated” from “refund outcome unknown”.

This remains the G139-F02 design risk. No code change is included.

## 5. G147-F03 — Refund history match still lacks amount comparison

**Severity: LOW / MEDIUM — evidence strength**  
**Status: confirmed omission; exact comparison semantics remain unverified.**

Current `_telegram_refund_confirmed` matches:
- Telegram transaction ID to the original charge ID;
- outgoing receiver type `user`;
- receiver user ID to the expected payer.

G140 checked the official Bot API object contract:
- refund transaction ID coincides with the original transaction identifier;
- `StarTransaction.amount` is available;
- outgoing receiver is available;
- no separate currency field or refund boolean is present on `StarTransaction`.

The current helper does not compare the returned amount with the original local payment amount. The exact sign/representation of a refund amount must be verified before choosing equality vs absolute-value logic. Do not guess this rule. A mismatch or missing amount should fail closed once the comparison contract is established.

**Required design:** pass the exact original paid amount into the matcher, verify documented refund amount representation, then add exact/mismatch/missing/unexpected-sign tests. No live Telegram transaction has been inspected.

## 6. Positive controls preserved

- Refund reservation precedes the Telegram refund request.
- A `refund_pending` retry checks Telegram transaction history before sending another request.
- If Telegram history cannot be fully checked, the handler does not intentionally send another refund.
- A Telegram-confirmed refund is finalized locally only from `refund_pending`.
- Finalization uses the per-user lock and resolves only the exact charge's review/inbox rows.
- A refund only cancels entitlement when the refunded charge equals `subscriptions.last_payment_charge_id`; an older refund does not cancel a later paid entitlement.
- Refund finalization flags the associated subscription chain `review_required`; it does not infer that Telegram auto-renewal is disabled.
- Orphan payment refund handling first matches the exact incoming Telegram invoice transaction and records a refund-only ledger entry; it does not grant entitlement.

## 7. Additional test matrix required before release

1. Two simultaneous refund handlers for one charge: only one external operation lease can be claimed.
2. A stale lease owner cannot finalize after a newer fencing version is issued.
3. Crash before Telegram request: no blind retry; stale in-flight operation becomes UNKNOWN unless there is positive evidence the call was never made.
4. Telegram refund succeeds, process crashes before local finalization: history reconciliation finalizes locally without a second refund call.
5. Telegram timeout/disconnect: no refund retry while outcome is unknown.
6. Definitive Telegram rejection: only the specifically approved retry state may be used.
7. Auto-renew cancellation succeeds, refund reservation fails: durable partial state is visible and recoverable; no refund request is sent.
8. Refund succeeds but local finalization fails: local finalization can be retried without another Telegram refund.
9. Exact amount match, amount mismatch, missing amount, unexpected sign, duplicate history row, pagination and history API failure.
10. Refunding an older charge preserves a later entitlement.
11. SQLite/PostgreSQL parity for operation claim, lease expiry, fencing, transaction rollback and finalization.
12. Two different operators/handlers cannot race the same refund or cancellation operation.

These are proposed acceptance cases only. No tests were added or run.

## 8. Authorization boundary and next decision

G147 is documentation only. It does not authorize:
- source changes to `commercial.py` or `commercial_storage.py`;
- new tables, DDL, migrations or database access;
- implementation/wiring of ExternalOperation adapters;
- tests, compile, Actions, Telegram API, Neon, production, deployment, merge or PR workflow changes.

The next implementation package should be a narrowly scoped, owner-approved decision covering:
1. whether to use the general ExternalOperation persistence adapter or a temporary dedicated refund-operation table;
2. unique operation identity per original charge and operation type;
3. lease duration, expiry, fencing and UNKNOWN reconciliation policy;
4. durable representation of the optional auto-renew cancellation stage;
5. exact amount comparison semantics supported by Telegram's API;
6. minimum audit fields and retention/deletion interaction.

No retention period is proposed. G34 and pending owner/legal retention decisions remain separate gates.

## 9. Release status

G147 static review complete. G139-F01/F02 and the G140 amount-comparison gap remain open. No runtime, concurrency, crash-recovery, API or database evidence was produced. Refund handling is not certified production-ready by this audit.
