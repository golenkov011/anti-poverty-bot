# G134 — evidence-bearing payment inbox finalization: minimal patch specification

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** PROPOSED SOURCE PATCH / OWNER APPROVAL REQUIRED  
**Priority:** G133-F01 / payment integrity  
**Source baseline:** commercial_storage.py b0a823cebfc5ed294a3828258175a1f857768c2e; commercial.py 09f496b1bf98b6ab05451ef1773a2513f8d98253; G54 JSON a3d3d098596e01ec71d072239bd4268b3213db2f.

## 1. Problem

Current `commercial_storage.mark_telegram_payment_event_processed(charge_id)` updates any event in `received` or `needs_review` to `processed` based on charge ID alone. It does not independently verify the exact payment ledger row, invoice intent, entitlement row or subscription chain.

The current `successful_payment` handler calls it after `activate_subscription()` returns True, but this invariant is held only by caller ordering. The persistence API itself can be called incorrectly and mark an unentitled payment processed.

G54 caller row G12-131 is therefore not closable until the storage boundary enforces the invariant.

## 2. Desired invariant

An event may transition to `processed` only if, within one payment-scoped DB transaction and under the existing per-user payment mutex, the exact charge is proven to have:
1. a matching Telegram payment event;
2. a matching paid payment ledger row;
3. a matching paid invoice intent;
4. an active subscription entitlement whose initial charge and latest payment charge match this payment's first/renewal role;
5. a matching active subscription chain with exact user, payload and last charge identity.

No generation_id is used. Payment remains its own bounded context.

The transition must be idempotent for an already processed event. Missing, mismatched, refunded, cancelled, ambiguous or incomplete evidence must not transition a received/review event to processed.

## 3. Minimal proposed patch surface

### File A — commercial_storage.py

Modify only:
- `mark_telegram_payment_event_processed(charge_id)`;
- optionally a private pure/helper query function in the same file, if it makes the transaction easier to review.

Proposed sequence:
1. Validate non-empty charge ID.
2. Read the event only to identify the user lock key.
3. Acquire `payment_user_locks` using the existing backend-specific lock pattern.
4. Re-read the event after lock.
5. If already processed, return True idempotently.
6. Require event status in received/needs_review; currency XTR; recurring flags valid; expiry present.
7. Read `payments` by exact charge ID and verify user, payload, currency, amount, status='paid', plan allowlist.
8. Read `payment_intents` by exact payload and verify user, plan, currency, amount, status='paid'.
9. Read `subscriptions` by exact user and verify status active, plan, `last_payment_charge_id=charge_id`, and:
   - first recurring: `telegram_charge_id=charge_id`;
   - renewal: `telegram_charge_id` is the original chain charge and `last_payment_charge_id=charge_id`.
10. Read `telegram_subscription_chains` by exact initial charge ID and verify user, payload, plan, currency, amount, `last_charge_id=charge_id`, state='active'. If supporting an explicitly documented legacy no-chain case, it must be narrowly specified and tested; do not silently treat missing chain as success.
11. Update the event to processed with a CAS predicate on exact charge ID and expected prior status.
12. Require rowcount=1; commit. On any mismatch return False or raise a typed integrity error; never mark processed.

Avoid comparing raw timestamps unless normalized through the same UTC representation. Verify that event expiry, subscription expiry and chain expiry are consistent where the domain contract requires it.

### File B — commercial.py

Modify only the `successful_payment` callsite if the revised storage API needs an evidence argument or changed return contract. Prefer not to duplicate payment checks in the handler; authoritative evidence validation belongs in storage.

If finalization returns False after entitlement activation:
- keep the existing safe user message/review behavior;
- do not reverse a confirmed entitlement automatically;
- ensure the inbox remains pending/review and admin reconciliation can close it after exact evidence exists.

No other payment handler should call the processed marker directly without the evidence-bearing contract. Re-scan all references before patching.

## 4. Important compatibility constraints

- `mark_payment_refunded` already marks related event rows processed after a confirmed refund. That is a different terminal outcome and must remain semantically explicit; do not accidentally require an active subscription for a refunded payment event that is being closed as refunded.
- Current `reconcile_payment_event_as_processed` independently validates exact event/payment/intent/subscription/chain state. Avoid duplicating divergent rules: extract one shared private evidence predicate/query if feasible, or align both functions through a small shared helper.
- A payment event can represent first recurring or renewal; both paths must be supported.
- Legacy chain rows may be absent in some pre-shadow-ledger states. The current activation function creates or repairs the chain during verified activation. Any compatibility exception must be supported by concrete legacy evidence and explicit acceptance tests, not inferred.
- Payment records must not acquire generation_id.
- No network I/O may occur inside this transaction.
- Preserve the payment lock order: payment mutex → exact event/payment/intent/subscription/chain rows.
- A DB failure after entitlement activation must leave a recoverable event and must never revoke valid access.

## 5. Acceptance tests (specification only)

| ID | Scenario | Expected result |
|---|---|---|
| P134-01 | Exact first payment, paid intent/payment, active subscription and matching chain | event becomes processed |
| P134-02 | Exact renewal, current subscription last_payment_charge_id and chain last_charge_id equal charge | event becomes processed |
| P134-03 | Event exists but payment row absent | remains received/review |
| P134-04 | Payment exists but status refund_pending/refunded | not processed by entitlement path |
| P134-05 | Wrong user, payload, currency, amount or plan in payment row | remains received/review |
| P134-06 | Intent absent, not paid or mismatched | remains received/review |
| P134-07 | Subscription absent/inactive/wrong plan/wrong initial charge/wrong latest charge | remains received/review |
| P134-08 | Chain absent or wrong user/payload/last charge/state | remains received/review unless separately approved legacy exception applies |
| P134-09 | Two concurrent finalization attempts | one transition; both observe deterministic terminal state |
| P134-10 | Repeated call after already processed | idempotent True; no additional mutation |
| P134-11 | DB failure before CAS/commit | event not falsely processed; entitlement preserved |
| P134-12 | Refund finalizer closes event for confirmed refund | remains supported as separate refund terminal path |
| P134-13 | SQLite/PostgreSQL parity | normalized final states match |
| P134-14 | Direct misuse call with charge ID but no entitlement | rejected; event remains pending/review |

Tests must be executed only after separate test permission in the approved isolated environment. No test has been run for this packet.

## 6. Review checklist before merge

- Confirm every reference to `mark_telegram_payment_event_processed` across the repository.
- Ensure no second API can bypass the evidence-bearing path.
- Verify transaction rollback/commit semantics in both backends.
- Verify the payment lock serializes activation, refund and event finalization.
- Verify `mark_payment_refunded` remains a distinct terminal path.
- Verify operator reconciliation can recover event rows after an entitlement commit followed by inbox-update failure.
- Reconcile G54 rows G12-131, G12-132, G12-133, G12-134 and G12-069; close only rows with complete source/test evidence.

## 7. Exact owner approval requested

No code has been changed. To implement this narrow correction, separate explicit approval is required for:

1. **commercial_storage.py** — modify `mark_telegram_payment_event_processed` and, if strictly necessary, add one private helper in the same file to verify payment/intent/subscription/chain evidence atomically.
2. **commercial.py** — modify only the `successful_payment` callsite if required by the revised contract; no unrelated handlers.
3. **Tests** — create/update the focused payment event finalization tests, but do not run them until a separate test-run approval is granted.
4. **No DDL or database changes** are included in this proposed patch.

The approval must explicitly authorize the source files and functions above. A general «Продолжай» does not grant source permission. GitHub Actions, live Telegram APIs, production, Neon/Infrlo, deployment, PR merge or PR workflow changes are not requested or implied.

## 8. Execution record

- Static source gap identified in G133.
- Minimal patch boundary specified.
- No source/test/schema/DB/production changes made.
- No tests, compile, Actions, Telegram API or deployment performed.

**Recommendation:** fix G133-F01 as the first approved payment source patch. It is narrow, directly testable and protects the integrity of the durable payment inbox without rewriting the existing billing flows.
