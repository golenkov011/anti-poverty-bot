# G423 — Telegram payment manual reconciliation operator runbook

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: bc1d4c82b86ea0de0d0de41e46544d93fe81484e
Scope: source-backed operator workflow for the existing Telegram Stars payment inbox, review promotion, exact-entitlement reconciliation and first-payment recovery. Documentation only.

## 1. Safety decision

When evidence is missing or contradictory, the event remains pending/manual review. Do not grant access by judgement, infer payment success from a notification, or convert an unresolved event to processed.

There are three different operations and they must not be conflated:

1. **Promote to review** — place an existing durable Telegram payment event into the review queue. This does not grant access, alter subscription expiry, or call Telegram.
2. **Reconcile as processed** — bookkeeping-only transition allowed only when the exact paid payment, paid intent, active subscription and unique matching subscription chain already exist. It does not create access.
3. **Recover a confirmed first recurring payment** — a separate two-step, admin-only operation that can restore the first recurring payment only after exact Telegram evidence and explicit second confirmation.

There is no general-purpose manual override that grants access for any unresolved event.

## 2. Operator workflow

### Step A — inspect without changing state

Run `/payment_events`.

This is a read-only inbox. For each event, inspect:
- exact Telegram charge ID;
- Telegram user ID;
- invoice payload;
- amount and currency;
- first recurring vs renewal classification;
- expiry supplied by Telegram;
- current inbox status and recorded reason.

If the event is already processed, do not repeat reconciliation. If already in review, do not repeatedly promote it.

Use the review and subscription views as read-only supporting evidence. Never copy a charge ID from an unrelated user or event.

### Step B — put uncertain events into review

Run `/payment_event_review CHARGE_ID` only for the exact event being reviewed.

Expected outcomes:
- `REVIEW_RECORDED`: event moved to the review journal;
- `ALREADY_IN_REVIEW`: it is already queued;
- `ALREADY_PROCESSED`: no new action;
- `ALREADY_REFUNDED`: do not reopen it as a payable event;
- `NOT_FOUND` / `NOT_REVIEWABLE`: stop and investigate.

The command is admin-only and the state transition is fenced. It does not activate a subscription, extend access, or call Telegram. If its result is uncertain because of an error, inspect the inbox before retrying.

### Step C — bookkeeping reconciliation only when entitlement already exists

Run `/payment_event_reconcile CHARGE_ID` only when there is a reason to believe the inbox event is stale but the payment was already fully and correctly settled.

The verifier requires:
- event belongs to the exact user and invoice payload;
- XTR currency and recurring metadata are structurally valid;
- payment row exists, is paid, and immutable owner/payload/currency/amount match;
- payment intent exists, is paid, and owner/plan/currency/amount match;
- any confirmed-payment review row does not contradict the event;
- subscription is active and plan matches;
- exactly one matching subscription chain exists and is active;
- initial and last charge IDs match the subscription;
- chain and subscription amount/currency/plan/expiry agree;
- event expiry is consistent with the chain;
- first-payment vs renewal identity is consistent;
- if the event is not the latest renewal, the latest payment is itself paid and belongs to the same exact chain, with a later valid expiry.

Outcomes:
- `PROCESSED`: event marked processed; existing access was proven; no new access was created;
- `ALREADY_PROCESSED`: idempotent no-op;
- `NOT_RECONCILABLE`: insufficient proof; event remains unchanged;
- `CONFLICT`: contradictory evidence; stop and leave for review;
- `FENCE_BLOCKED`: account protection blocked the operation; resolve the fence issue first;
- `NOT_FOUND`: no event found.

Never interpret `NOT_RECONCILABLE` as payment failure. It means only that the existing-entitlement proof was insufficient.

### Step D — separate recovery path for an orphaned first recurring payment

The current recovery flow is narrower than general manual review. It is designed for an exact first recurring payment, not arbitrary renewals or conflicts.

1. `/payment_recover CHARGE_ID` prepares a short-lived confirmation. It does not grant access.
2. The bot checks the local payment/intent evidence. If the payment row is missing, it additionally requires complete Telegram Stars history evidence for the exact charge ID, user, invoice payload and amount.
3. The operator independently verifies the original charge, user, amount, expiry and actual auto-renew state in Telegram.
4. Only then, within 10 minutes, the same authorized admin may run `/confirm_payment_recover CHARGE_ID enabled|disabled`, supplying the observed auto-renew state.
5. The second step rechecks evidence, claims a one-shot confirmation and applies the recovery transaction. Replays, expiry, a different admin or conflicting evidence must fail closed.

If the operator cannot independently verify the Telegram state, do not confirm. If the candidate is not an eligible first recurring payment, stop; do not adapt this command to a renewal manually.

## 3. Decision table

| Evidence condition | Required action | Access effect |
|---|---|---|
| Exact paid ledger + paid intent + active matching subscription and unique chain | Reconcile inbox bookkeeping if needed | No new access |
| Missing payment/intent/subscription/chain proof | Keep in review | No access grant |
| Contradictory owner, payload, amount, currency, plan, charge identity or expiry | Keep in review and investigate | No access grant |
| Already refunded | Do not promote as payable; inspect refund records | No reactivation |
| Exact orphaned first recurring payment, complete Telegram history proof, operator verification | Use two-step recovery | Recovery only after second confirmation |
| Renewal orphan or unsupported recovery shape | Stop; manual review remains pending | No automatic grant |
| Authorization Fence blocked | Resolve account restriction separately | No payment mutation |

## 4. Non-negotiable rules

- A Telegram update or inbox receipt is not by itself proof that local entitlement is valid.
- Missing evidence is not proof of failure; it is `NOT_VERIFIED`.
- Contradictory evidence is not something to repair by overwriting records.
- Absence from Telegram history is not proof that a refund did not happen.
- Never mark an event processed merely to clear the queue.
- Never create synthetic payment, intent, subscription, chain or ExternalOperation rows to make evidence appear complete.
- Never retry an operation with an uncertain external outcome until its exact state is reconciled.
- All administrative mutations remain behind the configured numeric `ADMIN_TELEGRAM_ID` and the existing fenced transaction service.
- Preserve immutable payment evidence and audit history.

## 5. Gaps and next engineering work

1. The review queue is a safe holding state, but it is not a full case-management workflow with evidence attachments, reviewer notes, resolution categories and second-person approval.
2. The current generic `payment_event_reconcile` is intentionally bookkeeping-only; it cannot grant access.
3. The current recovery workflow is for the first recurring payment. A safe, separately designed renewal-recovery workflow would be needed before attempting renewal reconstruction.
4. The manual review promotion records admin/request attribution through keyed digests, but the operator-facing review process should be audited for sufficient visibility without exposing raw sensitive references.
5. PostgreSQL support is absent for this path; the service fails closed unless the SQLite payment backend is active.
6. Required test gates remain unexecuted. Do not treat this runbook as runtime verification.

## 6. Verification boundary

This document was derived from the active-branch implementations in:
- `commercial.py` payment inbox, review, reconcile and recovery handlers;
- `admin_payment_event_review_service.py`;
- `payment_confirmation_service.py`;
- `payment_entitlement_evidence.py`.

Documentation only: no application source, tests, SQL, database, Neon, Telegram, production configuration, CI, PR, merge or deployment changed. No tests were run.
