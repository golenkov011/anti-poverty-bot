# G140 — Telegram Stars Refund-History API Contract Verification

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** public official API documentation cross-check against static source  
**Status:** documentation-only; no source/test/database/Telegram changes.

## 1. Official source checked

Telegram Bot API official documentation:
- `StarTransaction` fields and refund ID semantics: https://core.telegram.org/bots/api
- Relevant official documentation sections: `TransactionPartnerUser`, `StarTransaction`, and `getStarTransactions`.

The current Bot API documentation states:
- `StarTransaction.id` coincides with the original transaction identifier for refund transactions.
- `StarTransaction.amount` is present and represents the integer amount of Stars transferred by the transaction.
- `StarTransaction.receiver` is optional and is present for outgoing transactions.
- `TransactionPartnerUser.type` is `user`; it includes the user object and a `transaction_type` field. The documented transaction types include `invoice_payment`, `paid_media_payment`, `gift_purchase`, `premium_purchase`, and `business_account_transfer`.
- The Bot API StarTransaction schema does not expose a separate `currency` field; this is a Stars transaction history.
- The Bot API StarTransaction schema does not expose a separate boolean `refund` field. Refund identity is represented by the original transaction ID, together with the outgoing transaction details.
- `getStarTransactions` accepts offsets and limits from 1 to 100.

## 2. Comparison with current project code

Current `commercial.py::_telegram_refund_confirmed`:
- pages through `get_star_transactions(offset, limit=100)`;
- matches `transaction.id == charge_id`;
- checks `transaction.receiver.type == 'user'`;
- checks `transaction.receiver.user.id == user_id`;
- returns true on that match.

This correctly uses the documented original transaction ID and outgoing receiver identity. It does not compare the returned `transaction.amount` with the original paid amount. The project does not have a currency field on this outgoing Stars transaction object to compare, and the Bot API schema does not define a separate refund boolean for this object.

The current implementation's lack of a distinct transaction-type discriminator on the outgoing transaction should not be called a defect without confirming the actual Bot API semantics for a refund receiver's `transaction_type`. The documentation lists the field on TransactionPartnerUser, but does not state in the StarTransaction section that a refund-specific value is returned.

## 3. Refined finding

G139-F03 is narrowed:

- **Confirmed gap:** refund-history matching does not compare `StarTransaction.amount` with the original payment amount.
- **Not a supported requirement from the Bot API schema:** comparing a separate `currency` or `refund` field; those fields are not present on `StarTransaction`.
- **Still requiring semantic confirmation:** sign and exact amount representation for the outgoing refund transaction. Do not assume absolute-value equality until verified from a documented example or controlled test evidence.
- **Existing strong identifiers:** original transaction ID plus exact outgoing receiver user ID.

## 4. Recommended next step

Prepare a narrow, source-only specification for amount-aware refund reconciliation:
1. Make the original payment amount available to the reconciliation helper from the local payment ledger.
2. Confirm Telegram's returned amount sign/representation before selecting the comparison rule.
3. Reject an ID/receiver match if the amount is inconsistent or cannot be interpreted safely.
4. Add tests for exact amount, mismatch, missing amount, unexpected sign, duplicate history rows, and paginated lookup.
5. Keep the existing fail-closed behavior when the history is incomplete or API lookup fails.

No source change is authorized by this document. Do not run Telegram API calls, tests, compile, Actions, database operations, production changes, deployment, merge, or PR workflow changes.

## 5. Evidence status

Official API schema cross-check completed. No live transaction was inspected. Amount sign/representation and runtime library object mapping remain unverified. No runtime readiness claim is made.
