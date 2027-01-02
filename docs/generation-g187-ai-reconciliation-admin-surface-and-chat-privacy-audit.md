# G187 — AI Reconciliation Admin Surface, Chat Privacy and Operator-Control Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Scope:** inspect the AI pending-request queue, two-step review commands, storage confirmation lifecycle and operator-visible responses. No Telegram API, bot session, database, test runner or production service was accessed.

## 1. Executive result

The AI reconciliation commands correctly restrict command execution to the configured ADMIN_TELEGRAM_ID and require a short-lived two-step confirmation tied to that administrator. The storage layer also binds the confirmation to the exact request and checks the entered outcome/token/cost values again before applying the accounting transition.

A significant gap remains: the three AI reconciliation handlers authorize by sender ID but do not require a private chat. Their replies contain user IDs, request IDs, periods, reserve amounts and confirmed AI cost/token data. If the authorized administrator invokes these commands in a group or supergroup, the bot can disclose operational and financial metadata to every group participant.

Findings:

1. **G187-F01 — HIGH: AI reconciliation output is not restricted to private chat.** The handlers for /ai_requests_pending, /ai_request_review and /confirm_ai_request check only the sender's Telegram ID. They do not check message.chat.type or require message.chat.id == message.from_user.id. Replies include user ID, request ID, billing period, reserve amount, token counts and actual cost. An administrator command sent in a group can therefore expose this data to group members.
2. **G187-F02 — MEDIUM: command input and output are not consistently minimized.** The pending queue displays up to 20 individual requests and their user IDs/reserve amounts; the review response repeats the user ID, period and reserve. This is operationally useful but should be confined to a private operator channel and should reveal only the fields needed to identify the provider record.
3. **G187-F03 — MEDIUM: operator confirmation is an attestation, not provider-verified evidence.** The command accepts operator-entered token counts and cost after instructing the operator to inspect the provider console. The application validates the confirmation workflow but does not attach a provider transaction/export reference or verified evidence object to the reconciliation record. This limitation was already identified in G184 and is confirmed here at the command boundary.
4. **G187-F04 — MEDIUM: review timing is stored in one overloaded timestamp.** The confirmation row's created_at is used for preparation expiry, then overwritten at claim time. This loses the original preparation timestamp and does not provide a separate completion timestamp. G184 records the same schema gap.
5. **G187-F05 — LOW/MEDIUM: error and success responses expose operational details when issued in a shared chat.** The responses do not reveal secrets, but they disclose whether a request exists, whether review is pending/expired, and its accounting result. Private-chat enforcement should cover every response branch, including malformed command input and failures.

No unauthorized sender bypass was observed in the inspected handlers. No claim is made that any group disclosure actually occurred.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | admin identity checks and all response branches for three AI reconciliation commands |
| commercial_storage.py | 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a | prepare, claim and reconcile confirmation lifecycle |

## 3. Current authorization behavior

Each handler reads ADMIN_TELEGRAM_ID, requires it to contain only digits, and compares it with message.from_user.id. This is a positive sender-identity gate.

The code does not additionally check:
- whether the chat is private;
- whether the command was sent in the administrator's own private chat;
- whether the bot reply destination is private;
- whether the request is being reviewed from a dedicated operator group with controlled membership.

Because Telegram commands can be issued in group chats, sender authorization alone does not provide output confidentiality.

## 4. Data disclosed by command responses

### /ai_requests_pending

Displays up to 20 records with:
- request ID;
- user Telegram ID;
- accounting period;
- reserve amount in rubles;
- creation timestamp;
- total count among the first 100 pending records.

### /ai_request_review REQUEST_ID

Displays:
- request ID;
- user Telegram ID;
- accounting period;
- reserve amount;
- the exact follow-up command syntax for entering outcome and cost.

### /confirm_ai_request

On success, displays:
- whether the request was marked failed or settled;
- input and output token counts;
- actual cost in rubles.

The output does not include user question text or the structured financial profile. That is a useful minimization property, but the remaining operational metadata is still sensitive enough to keep private.

## 5. Two-step review strengths and limits

Strengths confirmed in source:
- only the configured admin sender can execute the handlers;
- preparation is limited to a request still in reserved state;
- preparation expires after ten minutes;
- confirmation is tied to request_id and admin_id;
- claim checks pending status and freshness;
- claim stores the exact outcome, token counts and cost;
- finalization rechecks those values against the claimed confirmation;
- only one transition from reserved to settled/failed is accepted;
- failed outcome requires zero tokens and zero cost;
- aggregate usage, request terminal state and confirmation completion are updated in one local transaction;
- duplicate finalization cannot apply the reserve release a second time.

Limits:
- the provider result is entered manually and is not independently verified by the application;
- the review record does not preserve a durable provider evidence reference;
- the original prepared_at and a separate completed_at are not preserved;
- the current PostgreSQL lock inversion documented in G181/G184 remains a separate source-level concern.

## 6. Required remediation design

A future approved patch should:
1. Require message.chat.type == "private" for all three AI reconciliation commands before parsing input or reading/writing data.
2. Optionally require message.chat.id == message.from_user.id as a second private-chat check.
3. Apply the same guard to every output branch, including invalid format, unauthorized sender, storage failure and successful reconciliation.
4. Keep unauthorized/group responses generic and avoid returning request existence or accounting details.
5. Consider limiting the queue response to a short list of request IDs and timestamps; retrieve user/amount details only after selecting one request in private chat.
6. Extend the durable review evidence contract with operator ID, prepared_at, claimed_at, completed_at, evidence source/reference and explicit attestation type, subject to G34/O-113 retention approval.
7. Keep provider evidence verification distinct from the Telegram admin identity check; being an authorized administrator does not make typed provider numbers authoritative.

Do not silently treat an operator's manual confirmation as a verified provider receipt. Do not remove the two-step review or weaken the exact request/value checks.

## 7. Acceptance matrix

- AI-ADMIN-187-01: every AI reconciliation command rejects group and supergroup chats before any data access or mutation.
- AI-ADMIN-187-02: private-chat sender and destination IDs match the configured administrator.
- AI-ADMIN-187-03: all failure/success response branches remain private.
- AI-ADMIN-187-04: unauthorized senders cannot learn whether a request ID exists.
- AI-ADMIN-187-05: queue output reveals only the minimum fields required for operator triage.
- AI-ADMIN-187-06: two-step review remains tied to exact request, administrator, freshness and values.
- AI-ADMIN-187-07: preparation, claim and completion timestamps are distinct in the future approved evidence model.
- AI-ADMIN-187-08: manual operator attestation is labeled as such and cannot be mistaken for machine-verified provider evidence.
- AI-ADMIN-187-09: PostgreSQL reconciliation completes under the approved global lock order.
- AI-ADMIN-187-10: no source change is made until the user explicitly approves the exact patch scope.

## 8. Approval boundary and explicit non-actions

This is a documentation-only audit. It does not authorize edits to commercial.py, commercial_storage.py, tests, schema or migrations. No source/tests changed; no compile or tests run; no Telegram API or bot session accessed; no database/Neon branch inspected; no production, Actions, deployment, merge or PR workflow changed.

**Conclusion:** the AI reconciliation accounting workflow has useful identity and idempotency controls, but it does not protect operator output confidentiality when commands are used outside a private chat. Private-chat enforcement is a narrow, high-value security fix, but requires explicit source-change approval.
