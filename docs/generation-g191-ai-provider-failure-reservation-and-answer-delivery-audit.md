# G191 — AI Provider Failure, Reservation Recovery and Answer-Delivery Reliability Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Scope:** inspect `ai_assistant.py`, the `/ask` handler, AI request schema and settlement/reconciliation storage. No provider API, Telegram API, database, test runner or production service was accessed.

## 1. Executive result

The current AI request path has several sound fail-closed controls:
- provider SDK timeout is set to 20 seconds;
- automatic SDK retries are disabled with `max_retries=0`;
- provider exceptions are logged by exception type only, without raw message or traceback;
- an uncertain provider outcome leaves the cost/quota reservation in `reserved` state rather than releasing it or retrying automatically;
- after a successful provider response, local usage settlement occurs before the answer is sent to Telegram;
- if settlement fails, the answer is not sent and the reserve remains available for reconciliation.

A separate reliability gap remains: **after successful settlement, the answer exists only in handler memory and is sent with a direct `message.answer(answer)`.** The inspected `ai_requests` schema stores request status, timestamps, token counts and cost, but not the generated answer or a durable Telegram delivery state. If Telegram delivery fails after settlement, the user may receive no answer even though the request quota and cost have been consumed. No durable resend/outbox path was found in the inspected source.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | SDK client configuration, timeout, retry policy, response/usage handling and close |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | `/ask` preparation, provider call, settlement, answer delivery and exception responses |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | `ai_requests` schema, reservation, settlement and manual reconciliation |
| `app/safe_logging.py` | `09730645078efb5e48dcade5e5c418f22b3c771b` | exception-safe logging helper |

## 3. Positive controls confirmed

### 3.1 Provider call behavior

`answer_financial_question()` configures:
- `timeout=20.0`;
- `max_retries=0`;
- a Yandex-specific `x-data-logging-enabled: false` header;
- a bounded output size of 300 tokens.

The client is closed in a `finally` block. The function returns answer text, input tokens, output tokens and estimated/derived cost. It does not expose the raw provider exception to the user.

### 3.2 Uncertain provider outcome

The `/ask` handler catches provider exceptions, logs only the exception type and tells the user that completion was not confirmed. It explicitly keeps the reserved quota/cost for manual reconciliation and warns against immediately repeating the request.

This is safer than automatically releasing a potentially billable request or automatically retrying a request whose provider-side outcome is unknown.

### 3.3 Settlement before delivery

After the provider returns, the handler calls `settle_ai_request_by_id()`. If settlement returns false or raises, it does not send the answer and leaves the accounting issue for review. Only after successful settlement does it call `message.answer(answer)`.

This ordering avoids delivering a successful answer while silently leaving its cost unaccounted for.

### 3.4 Exception logging

The inspected `log_exception_safely()` records the exception class name only. The `/ask` handler's provider and settlement exception logs likewise record `type(exc).__name__`, not exception text, request content or traceback. No direct source-level disclosure of raw provider errors or the user's financial question was found in these paths.

## 4. Findings

### G191-F01 — MEDIUM: settled AI answer has no durable delivery/retry record

The current `ai_requests` table stores:
- request ID and user ID;
- accounting period and reserved amount;
- status and created/settled timestamps;
- input/output token counts and actual cost.

It does not store generated answer content, a response reference, Telegram message ID, or a separate delivery state. The `/ask` handler settles the request and then sends the answer directly. There is no local try/retry/outbox flow around that final send.

If `message.answer(answer)` fails after settlement:
- the provider cost and request quota remain consumed;
- the user may not receive the answer;
- the generated text is not available from the inspected AI request record for a controlled resend;
- a user retry may create a new paid request and incur another cost.

This is a reliability and user-value issue, not evidence that an accounting entry is lost.

**Required design:** introduce an explicitly approved delivery lifecycle that distinguishes provider completion, accounting settlement and Telegram delivery. Decide whether to retain encrypted/minimized answer text or a secure short-lived delivery artifact; define retention and deletion behavior under G34/O-113; make resend idempotent and avoid repeating the provider call.

### G191-F02 — MEDIUM: provider success is not durably correlated with provider-side evidence

The local request ID is generated before provider dispatch, but the inspected adapter does not persist or return a provider request/response identifier, provider trace ID, or other durable evidence reference. When a timeout or transport failure leaves the request reserved, the operator must inspect provider-side records manually and enter the outcome through the AI reconciliation workflow.

This limitation is consistent with G184/G187 and the wider ExternalOperation design. It does not mean every provider offers a stable request ID; the exact provider capability must be verified before selecting a field.

**Required design:** use provider evidence only where the configured endpoint supplies a documented stable identifier or export reference. If no authoritative reference exists, preserve the status as manual attestation/UNKNOWN rather than inventing machine verification.

### G191-F03 — LOW/MEDIUM: incomplete usage metadata may be treated as a final measured cost

The adapter reads token fields using `getattr(..., 0)`. It falls back to the full reservation when usage is absent or both token counts are zero. If a provider response contains a usage object but one token field is absent/zero while the other is nonzero, the code computes cost from the available values rather than explicitly classifying the usage as incomplete.

The provider's exact usage contract must be checked for the configured model/endpoint. Until then, partial usage should not automatically be assumed complete. This is adjacent to G185-F04 and should be resolved in the same pricing/accounting workstream.

### G191-F04 — LOW: client-close failure can mask an otherwise successful return

The provider response and usage are obtained inside a `try` whose `finally` awaits `client.close()`. If closing the client raises after a successful response, Python can propagate the close exception instead of returning the already obtained answer and usage. The caller then treats the provider call as uncertain and leaves the reservation pending.

This is fail-safe against undercounting, but can create an unnecessary manual-review item after a successful provider response. It needs a focused failure-injection test before any source change.

## 5. End-to-end state map

| Stage | Current behavior | Failure consequence |
|---|---|---|
| Consent/subscription checks | Before provider dispatch | Fail closed; provider not called |
| Reservation | Durable local `reserved` record | Prevents unbudgeted dispatch |
| Provider call | 20s timeout, no automatic retries | Timeout/exception leaves reservation pending |
| Provider success | Answer and usage held in memory | No durable response artifact yet |
| Local settlement | Before Telegram delivery | Settlement failure suppresses answer; reserve remains for review |
| Telegram delivery | Direct `message.answer(answer)` | Failure after settlement can lose user-visible answer; no resend state identified |

## 6. Required decisions before implementation

1. Should the service persist answer text temporarily, or use a different secure delivery artifact?
2. What retention and deletion treatment applies to AI answer content, especially after privacy revoke or account deletion?
3. Can the configured provider expose a stable request ID or authoritative usage record?
4. What evidence is sufficient to settle an unknown provider outcome automatically, if any?
5. How should incomplete token usage be represented: conservative reserve, UNKNOWN/manual review, or provider-specific validation?
6. Should Telegram delivery failure trigger a bounded resend of the same stored answer, with no second provider call?

These decisions intersect with D-05, D-09, D-10, G34, O-113, G185, G186 and ExternalOperation. No answer is inferred from the prior approval of the generic ExternalOperation architecture.

## 7. Acceptance matrix

- AI-DEL-191-01: provider timeout/transport failure does not auto-retry or release a potentially billable reservation.
- AI-DEL-191-02: raw exception messages, tracebacks, prompts and financial profiles are not written to ordinary logs.
- AI-DEL-191-03: provider success followed by settlement failure never sends an unaccounted answer.
- AI-DEL-191-04: provider success followed by Telegram send failure leaves a durable, reviewable delivery state.
- AI-DEL-191-05: answer resend does not call the provider again or consume another quota unit.
- AI-DEL-191-06: answer retention and deletion follow approved purpose/retention policy.
- AI-DEL-191-07: partial/missing usage is not silently treated as authoritative complete usage.
- AI-DEL-191-08: client-close failure after provider success does not erase available response/usage evidence.
- AI-DEL-191-09: provider request IDs/evidence are stored only when documented and verified for the configured provider.
- AI-DEL-191-10: SQLite/PostgreSQL and multi-process behavior meet the same delivery/reconciliation contract.

## 8. Explicit non-actions

Documentation-only static review. No source or test files changed; no compile or tests run; no provider API or Telegram API called; no provider console or billing record inspected; no database/Neon branch inspected; no secrets or user content accessed; no GitHub Actions, production, deployment, merge or PR workflow changed.

**Conclusion:** provider uncertainty is handled conservatively and raw provider exceptions are not exposed in the inspected path. The main new gap is after settlement: there is no durable answer-delivery state or resend path, so a Telegram send failure can consume paid AI usage without delivering the answer. Provider evidence, partial usage and client-close behavior also need explicit acceptance coverage before production readiness.
