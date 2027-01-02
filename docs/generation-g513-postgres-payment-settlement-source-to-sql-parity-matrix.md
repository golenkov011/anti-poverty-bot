# G513 — PostgreSQL payment-settlement source-to-SQL parity matrix

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Inputs: G426, G427, G506, G507, G510, G511; current SQLite payment capability and evidence verifier.  
Scope: source inspection and implementation planning only. No application source, tests, SQL, database, Actions, runtime, merge or deployment changed.

## 1. Purpose and verdict

This matrix decomposes the existing SQLite payment settlement contract into independently reviewable PostgreSQL implementation slices. It is not a schema approval, implementation authorization, or claim of PostgreSQL parity.

**Current verdict: PostgreSQL payment settlement remains NOT READY.** The current PostgreSQL adapters cover only receipt, reservation/checkout, ExternalOperation primitives and review-only event transition. The complete settlement state machine and full protocol composition are absent.

The SQLite implementation is the behavioral source of truth. Do not simplify its distinctions between review-only, broad review/reconciliation, existing-entitlement verification, first activation, renewal and refunded late events.

## 2. Source methods inspected

- `SQLitePaymentSettlementCapability._consume_refunded_payment_event`
- `SQLitePaymentSettlementCapability._review`
- `record_confirmed_payment_review`
- `record_admin_payment_event_review`
- `mark_payment_event_processed_from_existing_entitlement`
- `create_premium_plan`
- `settle_confirmed_payment`
- `verify_existing_paid_entitlement` in `payment_entitlement_evidence.py`
- Backend-neutral contracts in `transaction_uow.py`
- Existing narrow PostgreSQL adapters and their G427/G506/G507 reports.

## 3. Protocol method parity matrix

| Protocol operation | SQLite behavior and writes | Existing PostgreSQL coverage | Required PostgreSQL slice |
|---|---|---|---|
| `settle_confirmed_payment` | Validates durable event, consumes exact refunded late event, handles processed/review states, matches intent and recurring consent, checks duplicate charge against exact current/earlier chain, validates first payment or renewal, writes payment, intent, subscription, chain and inbox state atomically | None; G427 is receipt-only, G506 is intent reservation only, G507 is review-only | Full settlement state machine in dependency-ordered slices |
| `record_confirmed_payment_review` | Loads exact event; delegates to broad `_review`; may write a chain with unknown auto-renew/review-required state, paid payment evidence (including unmatched XTR), update first intent to paid when eligible, insert/update review, and transition inbox | G507 deliberately does not implement this | Separate broad-review adapter; never substitute G507 |
| `record_admin_payment_event_review` | Review-only; verifies event/payment ownership and refund/processed state, immutable review identity, inserts review and CASes inbox to needs_review; no entitlement writes | G507 implements narrow operation | Remaining schema, builder and PG17 acceptance gates |
| `mark_payment_event_processed_from_existing_entitlement` | Compares event/review immutable identity; calls exact evidence verifier; resolves review and CASes inbox to processed only after verified active paid entitlement/chain | None | Separate read-proof + transactional resolution slice |
| `create_premium_plan` | Requires current privacy acceptance, exact paid premium charge, active non-expired premium subscription and latest charge match; idempotent plan key; archives old tasks, increments task/reminder revisions, inserts new tasks/reminders and plan history | None; G506 explicitly defers it | Only after full USER_DATA schema/adapters and G510 revisions are available |

## 4. Cross-cutting transaction contract

Every mutating PostgreSQL implementation must:

1. use the active caller-owned UoW connection and transaction;
2. acquire the exact user's Authorization Fence before the persistent payment-user lock, following the established lock order;
3. verify both lock owners are the same positive integer user ID;
4. perform every dependent read and write on that same transaction;
5. bind all SQL parameters; do not interpolate external values;
6. check exact affected-row counts for every required insert/update/CAS;
7. roll back all payment, entitlement, chain, review and inbox mutations together on any invariant failure;
8. never make Telegram/provider/network calls inside the database capability;
9. never create or own a connection, commit, rollback or close the caller's connection;
10. keep partial capabilities unavailable from the runtime builder.

A timeout or uncertain commit outcome is not proof of failure. Recovery must use durable evidence and ExternalOperation fencing; it must not blindly repeat an entitlement write.

## 5. Detailed behavioral contracts

### 5.1 Refunded late event

Source `_consume_refunded_payment_event` checks whether a local payment exists with status refunded. It compares payload, user, currency and amount.

- Exact match: consume the late inbox event as processed, clear failure reason and set processed timestamp; do not create or restore entitlement.
- Mismatch: transition the event to needs_review with the supplied reason.
- No refunded payment: return control to the normal path.

Do not convert this into a generic duplicate success. Keep the refunded branch ahead of normal intent/activation logic. Preserve the source comparison fields exactly unless a separately approved source-contract change is made.

### 5.2 Broad review versus review-only

Broad `_review` is not a status-only transition. When no review exists, it may:
- inspect the invoice intent and exact event identity;
- create a subscription-chain evidence row for a first recurring event with state review_required and auto_renew unknown;
- create a paid payment row when the intent matches, carrying recurring-consent evidence only when valid;
- mark a first recurring intent paid only when its status is pending/expired/checkout;
- create an unmatched paid ledger row for unmatched XTR events;
- insert a needs_review record and transition the event.

When a review already exists, immutable identity must match. A mismatch keeps the event in review with a conflict reason; a match updates the review reason/status and clears resolved_at.

G507's `record_admin_payment_event_review` is intentionally narrower: it must never create payment, subscription or chain evidence. Keep these APIs and transaction purposes separate.

### 5.3 Existing-entitlement proof

`verify_existing_paid_entitlement` is read-only and requires:
- event in received/needs_review, XTR, recurring true, first-recurring 0/1 and non-null expiry;
- payment exact user/payload/currency/amount and paid status;
- intent exact user/plan/currency/amount and paid status;
- optional review immutable identity match and required review status;
- active subscription with matching plan, initial charge and latest charge;
- exactly one matching active chain with exact initial/latest charge, plan/currency/amount and expiry;
- event expiry consistent with the chain and first-vs-renewal identity;
- for an earlier charge, a later paid payment in the same chain with later creation time and later chain expiry.

Missing proof is NOT_VERIFIED; contradictory identity/multiple chains is CONFLICT. Neither result authorizes marking the inbox event processed.

The verifier must remain read-only and use the caller's connection. Its exact source semantics must be ported before reconciliation is enabled.

### 5.4 First recurring activation

Requires:
- event exact user/charge and not already processed;
- no exact refunded late-event consumption;
- XTR, recurring true, first-recurring exactly 1, non-null expiry;
- matching intent payload/user/currency/amount and allowed plan;
- valid recurring-consent evidence at settlement time;
- intent status pending/expired/checkout;
- no conflicting active subscription where auto_renew is enabled or expiry is still in the future.

Atomic writes:
1. insert immutable paid payment row with consent provenance copied from the intent;
2. CAS intent to paid from allowed states, exactly one row;
3. create/update the user's active subscription and set initial and latest charge to this charge;
4. create the unique active subscription chain with enabled auto-renew;
5. CAS event to processed and clear failure reason.

Any partial result is a transaction failure. Existing active access causes review, not replacement.

### 5.5 Renewal

Requires:
- event exact user/charge and first-recurring exactly 0;
- intent remains paid from the first invoice and recurring consent is valid on the original payment;
- active subscription exists with initial and latest charge IDs;
- latest payment exactly matches user/payload/plan/currency/amount and is paid;
- the new expiry strictly advances current expiry;
- no more than one candidate chain exists;
- subscription and chain agree on expiry and auto-renew state;
- original chain identity and state are exact; a conflicting/cancelled/ambiguous chain must be reviewed.

Atomic writes:
1. insert the new immutable paid payment using consent provenance from the original paid payment;
2. update the existing subscription's expiry/latest charge under exact owner, initial charge and active-state predicates;
3. update the exact existing chain, or create it only under the source's allowed legacy/no-chain case;
4. CAS the event to processed.

A renewal advances the same chain. It does not create a new initial charge or silently reactivate an ambiguous chain.

### 5.6 Duplicate charge already in payments

A duplicate charge is not automatically ALREADY_PROCESSED. The source compares immutable payment identity, then verifies:
- exactly one active chain;
- chain initial charge equals subscription initial charge;
- chain latest charge equals subscription latest charge;
- plan/currency/amount/expiry agree;
- first recurring identity matches initial charge;
- current event expiry matches the latest charge, or an earlier event is proven to be an earlier paid charge in the same chain by creation ordering.

If exact current or earlier-chain evidence is not proven, route to broad review. Never mark processed solely because a payment row exists.

### 5.7 Premium plan

Requires current unblocked fence, exact privacy version, exact paid premium payment, active non-expired premium subscription, and the same charge as subscription latest payment.

Plan identity is deterministic from user ID and charge ID. Exact retry with the same task content returns no new tasks; reuse of the key with different content conflicts. A previous plan snapshot is stored. Old open/done tasks are archived and task revisions increment; enabled reminders are disabled and their schedule revisions increment. New task/reminder rows start at revision 1. A single action_plan_revisions row is written in the same transaction.

G510 supplies the missing logical PostgreSQL mapping for three revision columns. It does not supply the physical schema or the rest of the USER_DATA adapters. Premium-plan creation remains blocked.

## 6. PostgreSQL type mapping hazards to preserve

- G426 proposes native BOOLEAN for `telegram_payment_events.is_recurring` and nullable `is_first_recurring`.
- G426 keeps `confirmed_payment_reviews` flags as INTEGER/nullable INTEGER.
- G426 records `subscriptions.auto_renew` as an integer flag and `telegram_subscription_chains.auto_renew` as a TEXT tri-state.
- G510 maps task/reminder revision counters as BIGINT NOT NULL DEFAULT 1.
- Payment intent and payment timestamps use their source-compatible UTC ISO serialization; do not reuse ExternalOperation's fixed-microsecond serializer without explicit contract approval.
- Never rely on implicit bool/int conversion or driver coercion.

## 7. Required schema and test gates

Before a complete adapter is exposed:
- approve one coherent physical PostgreSQL schema artifact covering G372 USER_DATA, G426 payment/subscription/inbox tables and G510 revision fields;
- keep migration authoring, review, execution and live database access as separate approvals;
- write fake-driver tests for each protocol operation, every state branch, exact CAS row counts, immutable conflicts, rollback and transaction ownership;
- run PG17 integration tests for concurrent first purchase, duplicate delivery, renewal race, cancelled/refunded late event, existing-entitlement reconciliation, review conflict, rollback and uncertain commit recovery;
- verify exact bool/int/null mapping, timestamp compatibility and BIGINT boundary behavior;
- verify the purpose-bound builder exposes a complete protocol only when every required capability is present.

Tests described above are required future work. No tests were run by this document.

## 8. Dependency order

1. Finish/approve the coherent PostgreSQL physical schema mapping and DDL artifact as a separate gated work item.
2. Implement a shared read-only event/intent/payment/chain evidence loader only if it preserves the caller-owned transaction and does not duplicate canonical verification logic.
3. Port the refunded-event consumption and broad review paths as separate operations with tests.
4. Port existing-entitlement evidence verification and reconciliation.
5. Implement first recurring activation.
6. Implement renewal chain advancement.
7. Add exact duplicate/late-event reconciliation tests and prove transaction rollback.
8. Complete USER_DATA adapters and premium-plan creation only after schema and revision gates.
9. Add the complete purpose-bound builder last.
10. Run isolated PG17 integration and full protocol tests after explicit test-target approval.

## 9. Non-actions

No application code or test file changed. No SQL/DDL/migration or schema manifest changed. No database/Neon/SQLite/Infrlo access occurred. No payment/provider/Telegram calls were made. No Actions run, runtime wiring, environment change, merge or deployment occurred.

## 10. Final status

The matrix provides the source-level contract and dependency order for the next implementation work. PostgreSQL payment settlement, subscription activation and premium-plan creation remain unavailable and must stay fail-closed. No commercial launch gate in G491/G512 is waived by this engineering document.
