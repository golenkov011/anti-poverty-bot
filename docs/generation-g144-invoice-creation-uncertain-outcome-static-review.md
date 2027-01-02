# G144 — Invoice Creation Uncertain Outcome: Static Review

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Parent:** G143 — invoice delivery uncertainty and first-payment recovery  
**Review type:** read-only static analysis  
**Status:** finding documented; no source or test changes authorized or performed.

## 1. Scope and source snapshot

Reviewed the current branch versions of:

- `commercial.py` — `_buy` (blob `92af7538e03a0261b732764fa1d63f2be44bb0f5`)
- `commercial_storage.py` — `_first_payment_recovery_mode` and `recover_confirmed_first_payment` (blob `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`)
- `tests/test_payment_event_finalization.py` — G143 focused tests (blob `63292129c0b777f14f02fbc86af56bc7d4a25836`)

No runtime execution, compilation, Telegram API call, database access, Actions run, deployment, merge or production change was performed.

## 2. Confirmed G143 improvement

G143 correctly separates two failure boundaries:

1. invoice-link creation call;
2. delivery of the returned URL to the user.

A failure during message delivery no longer marks the intent failed. The pending intent is preserved, a second invoice is not generated automatically, and the user is warned not to pay again. The recovery path now has a narrowly constrained mode for an exact paid payment paired with a failed intent.

These controls address the previously documented delivery-after-creation failure path.

## 3. New finding G144-F01

**Severity:** HIGH  
**Area:** payment integrity / invoice creation  
**Status:** static finding; occurrence not established.

### Evidence

In `commercial.py::_buy`, the invoice creation call is wrapped in a broad `except Exception`. Every exception from `message.bot.create_invoice_link(...)` enters the same handler, which calls `mark_payment_intent_failed(payload)`.

The implementation therefore treats all exceptions as proof that invoice creation did not happen.

### Why this is not a safe assumption

A remote API request can have an uncertain outcome. For example, Telegram may process the request and create the invoice link, while the client experiences a timeout or connection loss before receiving the response. In that case:

- Telegram may have created a payable invoice;
- the application may not have received the URL;
- the broad exception handler may mark the local intent `failed`;
- a later payment may be rejected by the ordinary activation path;
- the G143 failed-intent recovery path requires an exact recorded paid payment/event/review and administrative recovery, so it may not be immediately available if the payment event is not yet recorded.

This is a plausible distributed-systems failure mode, not evidence that it has occurred in production.

### Distinction required

The application must distinguish:

- **Definitive rejection:** a response that establishes the invoice request was rejected and no invoice was created.
- **Uncertain outcome:** timeout, connection reset, transport failure, or another error for which the remote result cannot be established.
- **Successful creation:** Telegram returned the invoice URL.

The current broad exception handler does not make this distinction.

## 4. Recommended minimal correction — approval required

Before marking an intent failed, classify the exception using the actual aiogram/Telegram error types available in the pinned dependency version.

- Only a positively identified definitive API rejection may close the intent as failed.
- Transport/time-out/unknown-result errors must preserve the intent in a non-terminal pending state, avoid issuing a second invoice automatically, and give the user the same cautious support instruction used by G143.
- If the exception type cannot be classified safely, fail closed by preserving the pending intent rather than marking it failed.
- Do not infer success, expose an invoice URL that was never received, or grant access.
- Preserve the existing expiry/reconciliation controls and prevent a second charge attempt while the intent remains unresolved.

Do not rely on guessed exception class names or broad string matching. First verify the installed aiogram version and its documented exception hierarchy from the repository dependency lock/requirements and the actual imported library contract.

## 5. Required focused tests (not run)

1. Definitive Telegram API rejection marks the intent failed.
2. Telegram transport timeout preserves the intent.
3. Connection reset / network interruption preserves the intent.
4. Unknown exception type preserves the intent.
5. Successful URL creation followed by delivery failure continues to preserve the intent.
6. No failure path creates a second invoice automatically.
7. Pending intent expiry and subsequent payment-history reconciliation remain consistent.
8. A later exact confirmed payment is recoverable without duplicate payment or entitlement.
9. No uncertain outcome grants subscription access.
10. Exception logging does not expose invoice URLs, bot tokens, or payment secrets.

Test execution remains separately permissioned. Existing approval for isolated SQLite tests is not permission to use GitHub Actions, production, Telegram API, or Neon.

## 6. Exact prospective implementation boundary

If separately approved, keep the patch narrow:

- `commercial.py`: only invoice-creation exception classification inside `_buy`;
- `tests/test_payment_event_finalization.py`: focused tests for the definitive-vs-uncertain outcomes, unless a separate test file is approved.

No schema, database, payment recovery, Telegram API invocation, environment, production, deployment, Actions, merge or PR workflow changes are included.

## 7. Release impact

G143 remains **implemented, not runtime-verified**. G144 identifies an additional static payment-integrity gap in the invoice-creation failure branch. Until this distinction is addressed and the relevant isolated tests pass, payment handling should not be represented as fully verified or production-ready.

This review does not change the existing production sales gates. Real sales must remain disabled until all legal, operational, payment and technical release conditions are approved and verified.

## 8. Owner approval

No implementation approval is implied by this review. A separate explicit approval is required for the exact source/test patch described in section 6.

## 9. Dependency evidence

The branch's `requirements.txt` declares:

```text
aiogram>=3.30,<4
```

This is a compatibility range, not an exact installed-version pin. The repository does not establish from this declaration alone which concrete aiogram release is running in the deployed environment or which exact exception classes it exposes at runtime.

Therefore this review deliberately does not prescribe specific exception class names. Before implementation, establish the resolved aiogram version from the actual deployment lock/install metadata or a safe non-production environment, then inspect that version's exception hierarchy. Do not query or change production merely to obtain this evidence.

**Dependency file snapshot:** `requirements.txt`, blob `60842bd69634423677b4516fc6a3909af859ce7a`.
