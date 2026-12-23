# G162 — Telegram Stars authoritative semantics and verification gates

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: external documentation review and design clarification only.

## 1. Purpose

This document records the current official Telegram documentation relevant to the G160 provider-history verifier and G159 payment workflow map. It distinguishes what the Bot API explicitly documents from what remains unspecified or belongs to the separate MTProto API.

Sources reviewed on 2026-12-23:
- Telegram Bot API: https://core.telegram.org/bots/api
- Telegram Star subscriptions (MTProto): https://core.telegram.org/api/subscriptions
- Telegram Payments API (MTProto): https://core.telegram.org/api/payments

The Bot API page currently reports Bot API 10.5 dated November 22, 2026. This is a documentation snapshot, not a runtime test of the bot's Telegram library or account.

No source, tests, schema, database, Telegram API calls, production, deployment, merge or PR workflow changes were made.

## 2. Bot API facts established by the official documentation

### 2.1 getStarTransactions

The Bot API documentation states:
- getStarTransactions returns the bot's Telegram Star transactions in chronological order;
- offset is the number of transactions to skip;
- limit accepts 1–100 and defaults to 100;
- the response contains a StarTransactions object with a transactions array.

Important limitations of the published contract:
- the Bot API description does not expose a total transaction count;
- it does not document a next_offset/cursor field for this method;
- it does not define snapshot consistency while new transactions are being added;
- it does not document a stable tie-break ordering for transactions with equal dates.

Therefore, the verifier must not claim a globally complete immutable history snapshot solely because one page was returned or because a fixed number of pages was scanned. It must record the exact requested offsets/limits, page sizes, errors and scan window. If the result is being used to prove absence of a refund, the policy must account for concurrent insertions and the absence of an explicit snapshot cursor.

### 2.2 StarTransaction

The Bot API documents these fields:
- id: unique transaction identifier; for refund transactions it coincides with the original transaction identifier; for successful incoming user payments it coincides with SuccessfulPayment.telegram_payment_charge_id;
- amount: integer amount of Telegram Stars transferred by the transaction;
- nanostar_amount: optional fractional component;
- date: transaction creation time;
- source: optional source of an incoming transaction;
- receiver: optional recipient of an outgoing transaction, with a user given as an example for a purchase refund.

The Bot API documentation does not explicitly define:
- a dedicated boolean refund field on StarTransaction;
- the sign convention for StarTransaction.amount specifically for refunds;
- a guaranteed one-to-one history-row representation for every refund;
- a complete refund status lifecycle in this object.

Consequences:
- matching StarTransaction.id to the original charge is necessary but not sufficient by itself to prove a refund;
- do not infer refund solely from amount sign;
- do not assume amount is positive or negative for a refund without an independently documented contract;
- use receiver/subject details as corroborating identity fields when present, not as the only evidence;
- if the history record cannot be distinguished conclusively from the original incoming payment, classify it as UNCLASSIFIABLE and do not retry.

### 2.3 RefundedPayment update

The Bot API documents a RefundedPayment object with:
- currency (currently always XTR);
- total_amount (total refunded price in the smallest currency units);
- invoice_payload;
- telegram_payment_charge_id;
- optional provider_payment_charge_id.

The documentation describes total_amount as the total refunded price and gives a positive numeric example. It does not specify a negative refund amount convention for this field.

A received refunded_payment service message is a direct provider-originated signal tied to telegram_payment_charge_id and should be retained as strong evidence after exact user, payload, currency and amount checks. Its absence from local updates is not proof that no refund happened, because update delivery and local persistence may fail independently.

### 2.4 refundStarPayment

The Bot API method:
- refunds a successful Telegram Stars payment;
- returns True on success;
- accepts user_id and telegram_payment_charge_id.

A successful True response is useful immediate provider confirmation, but a lost response remains uncertain. The durable ExternalOperation must already be RUNNING before invocation. On timeout or lost response, do not blindly repeat; reconcile using exact history and/or a later refunded_payment update.

### 2.5 editUserStarSubscription

The Bot API method:
- cancels or re-enables extension of a Telegram Stars subscription;
- accepts user_id, telegram_payment_charge_id and is_canceled;
- describes telegram_payment_charge_id as the Telegram payment identifier for the subscription;
- says the subscription must remain active until the end of the current period when cancellation is requested.

The Bot API method description does not explicitly say that this ID must be the first recurring charge, nor does it document an independent subscription ID parameter. Therefore, the Bot API contract alone does not close the initial-charge-vs-latest-charge question.

### 2.6 SuccessfulPayment

The Bot API documents:
- telegram_payment_charge_id as the Telegram payment identifier;
- is_recurring as indicating a recurring subscription payment;
- is_first_recurring as indicating the first payment for a subscription;
- subscription_expiration_date for recurring payments.

This supports preserving the exact first recurring payment identifier as a candidate chain anchor when the event explicitly says is_first_recurring. It does not, by itself, prove which historical charge identifier must be supplied to editUserStarSubscription in every later renewal scenario.

## 3. MTProto facts — do not silently transfer to Bot API

The separate MTProto documentation states:
- payments.botCancelStarsSubscription accepts user_id and charge_id;
- for bot subscriptions, charge_id is the provider_charge_id from the messageActionPaymentSentMe service message for the first subscription payment.
- MTProto getStarsTransactions uses offset strings and returns next_offset for pagination.
- MTProto StarTransaction has a dedicated refund flag in its constructor.

These are MTProto semantics. They are not automatically the Bot API contract:
- Bot API editUserStarSubscription is a different method with a differently described parameter.
- Bot API getStarTransactions uses integer offset/limit and its StarTransaction object does not expose the MTProto refund flag.
- Bot API pagination must not be implemented using MTProto next_offset assumptions.

The MTProto first-payment charge_id rule is useful as a research lead, not proof that Bot API editUserStarSubscription has exactly the same requirement.

## 4. Revised verifier policy for Bot API refund history

A refund verifier must use the following evidence hierarchy:

1. Exact refunded_payment update, if durably received and matched to the exact user, charge ID, payload, XTR currency and expected total_amount.
2. Successful refundStarPayment response durably recorded against the exact operation, if the response was received and its request identity is exact.
3. getStarTransactions history as corroborating provider evidence, requiring:
   - exact original transaction id;
   - direction and receiver consistent with refund to the exact user;
   - no conflicting transaction identity;
   - exact amount only if a verified field convention is available;
   - a scan policy that does not overstate completeness.

A history result with no matching refund row must not become CONFIRMED_NOT_APPLIED unless the verifier can establish an authoritative complete coverage interval despite offset pagination and concurrent transactions. If that cannot be established, result remains INCOMPLETE/UNCLASSIFIABLE and no retry is allowed.

Do not count the original incoming payment row as refund evidence merely because its id matches: the documented refund transaction ID coincides with the original transaction identifier.

## 5. Revised subscription cancellation policy

For Bot API editUserStarSubscription:
- keep the exact telegram_payment_charge_id associated with the subscription chain as the candidate provider reference;
- prefer the first recurring payment ID when is_first_recurring was explicitly recorded, but do not claim the Bot API docs alone prove it is mandatory;
- verify actual Bot API behavior for a subscription that has undergone one or more renewals before finalizing the canonical chain identity;
- do not substitute the latest renewal charge ID merely because it is the most recent local payment;
- a successful API response is not enough for local finalization if the target chain/user does not match;
- reconcile the desired state against the exact subscription and preserve paid access through the current expiry.

A separate MTProto implementation could rely on the explicit first-payment charge_id rule only if that exact MTProto method is actually used. This project currently maps the Bot API method, so the MTProto rule remains non-transferable.

## 6. G160/G159 document updates required before implementation

1. G160 refund evidence must distinguish Bot API StarTransaction from MTProto StarTransaction; no Bot API refund boolean exists in the documented object.
2. G160 must not use a fixed page-count scan as proof of absence. Bot API pagination uses integer offset/limit and documents no snapshot cursor or total count.
3. G160 must treat RefundedPayment.total_amount as the documented total-refunded-price field; the Bot API does not explicitly define a negative-value convention for it, and the sign of StarTransaction.amount remains unspecified for refund-specific interpretation.
4. G159 cancellation identity remains conditional on confirming the exact Bot API chain reference used by editUserStarSubscription.
5. The existing G159 refund workflow must not rely on transaction ID alone because a refund transaction's id coincides with the original transaction identifier.
6. A separate live API experiment or controlled test account validation may be useful, but it requires explicit user authorization and must not be run against production or real customer payments.

## 7. Proposed acceptance cases

- G162-01 A Bot API StarTransaction with matching id but no refund-specific evidence is not treated as sufficient refund confirmation.
- G162-02 A matching refunded_payment event is validated against exact charge, user, payload, XTR and amount.
- G162-03 A Bot API history page with fewer than 100 rows is not automatically treated as an immutable snapshot if concurrent transaction behavior remains unresolved.
- G162-04 Pagination errors prevent CONFIRMED_NOT_APPLIED.
- G162-05 StarTransaction.amount sign is not used as a refund classifier without verified semantics.
- G162-06 MTProto refund flag is never assumed to exist in Bot API response.
- G162-07 MTProto next_offset is never assumed for Bot API getStarTransactions.
- G162-08 MTProto first-charge cancellation rule is not silently assigned to Bot API editUserStarSubscription.
- G162-09 First recurring charge ID is retained when is_first_recurring is true.
- G162-10 Latest renewal charge ID is not substituted without provider contract evidence.
- G162-11 A lost refundStarPayment response remains UNKNOWN pending reconciliation.
- G162-12 Bot API cancellation confirmation preserves paid entitlement through subscription expiry.

No tests were authored or run in this generation.

## 8. Status and remaining gates

Established from current official documentation:
- Bot API refund charge identifier parameter: telegram_payment_charge_id.
- Bot API refunded_payment event carries the original Telegram payment identifier and total refunded amount.
- Bot API StarTransaction refund ID coincides with original transaction ID.
- Bot API history supports integer offset and limit 1–100.
- Bot API cancellation uses a Telegram payment identifier for the subscription.

Still not established by the Bot API documentation alone:
- refund-specific StarTransaction.amount sign convention;
- an unambiguous Bot API history-only proof of no refund under concurrent offset pagination;
- whether editUserStarSubscription requires the first recurring charge ID after multiple renewals;
- a durable provider invocation boundary for local workers.

Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, database, Telegram API, production, deployment, merge or PR workflow changes were made.
