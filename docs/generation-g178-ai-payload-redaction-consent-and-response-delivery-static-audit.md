# G178 — AI Payload, Redaction, Consent and Response Delivery Static Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Scope:** read-only inspection of the current AI consent, question-redaction, profile-summary, provider-call and response-delivery path. No provider API, Telegram API, database or production environment was accessed.

## 1. Executive findings

The current /ask path has several positive safeguards:
- requires current privacy consent;
- requires a paid subscription;
- requires separate AI consent;
- enforces global budget and per-plan request quota;
- checks provider configuration and a supported model price;
- redacts several obvious identifier patterns from the free-text question;
- reserves AI budget before provider dispatch and keeps uncertain requests pending;
- settles accounting before delivering the answer.

The same source reveals important gaps between the consent wording and actual data sent:
1. The AI consent message describes the profile values as “обезличенные”, but the actual profile summary contains exact income, essential expenses, discretionary expenses, debt payments, savings and derived risk information. These are sensitive financial details even without Telegram ID/name.
2. _redact_question masks email-like strings, phone-like strings and 12–19 digit sequences. It does not establish reliable detection of names, addresses, employer names, account/contract references with other formats, or indirect identifiers.
3. The code does not re-check privacy consent, AI consent, subscription or account-generation state after the provider returns and before sending the answer to Telegram.
4. The consent is stored as a mutable current row, not an immutable consent event bound to the exact text/hash, request ID, provider, model and data categories.
5. The AI provider payload and actual external retention behavior are not fully evidenced by source inspection.

These are static source findings, not proof that a race has occurred or that a provider retained a specific request.

## 2. Source snapshot

| File | Blob SHA | Relevant source |
|---|---|---|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | _redact_question, /ai_consent, /ai_revoke, /ask |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | _messages, provider config, request and response |
| commercial_storage.py | 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a | AI consent and request/usage persistence |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | dispatcher storage and update handling |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | privacy notice consent lifecycle |

## 3. Actual /ask preconditions and sequence

The inspected handler follows this order:

1. Read current privacy consent; storage error fails closed.
2. Require privacy consent.
3. Parse question text from the Telegram message.
4. Read subscription; storage error fails closed.
5. Require an active subscription.
6. Read separate AI consent; storage error fails closed.
7. Require AI consent.
8. Read global monthly AI request limit and budget from environment; non-positive values disable AI.
9. Require provider configuration and supported model price.
10. Validate subscription plan and derive per-plan quota.
11. Load the user's current financial profile and require completed diagnosis.
12. Recalculate diagnostic indicators and construct a profile summary.
13. Redact the question, estimate maximum cost and create a durable AI request reservation.
14. Call the external AI provider.
15. If provider outcome is uncertain, retain reservation pending for reconciliation.
16. If provider returns, settle token/cost accounting.
17. Only after successful settlement, send the answer to the user.

The ordering avoids sending a provider request before consent, subscription, budget and reservation checks. However, the consent/subscription checks happen before the external await; no second authorization check is visible immediately before response delivery.

## 4. Data sent to the AI provider

### 4.1 Profile summary

The /ask handler constructs a dictionary from the user's saved financial profile and diagnostic result. The inspected construction includes exact values in rubles for:
- monthly income;
- essential expenses;
- discretionary expenses;
- debt payments;
- savings;

and a derived risk level. The source also computes diagnostic results from the full saved profile. The AI adapter serializes this profile summary into the provider's user message.

The Telegram user ID and Telegram display name are not added to the provider message by the inspected _messages function. That is a narrower statement than saying the request is anonymous: exact financial values and free-text content may still make a person indirectly identifiable.

### 4.2 Free-text question

commercial.py::_redact_question applies three regular-expression substitutions:
- email-like strings → [скрытый email];
- phone-like digit/space/parenthesis/hyphen sequences → [скрытый номер];
- 12–19 digit sequences → [скрытые цифры].

The redacted question is capped at 800 characters before provider use. The helper is heuristic; it is not a general-purpose PII detector and does not guarantee removal of all personal data.

### 4.3 Provider message construction

ai_assistant.py::_messages sends:
- the fixed financial-assistant system prompt;
- the stringified profile summary;
- the redacted question.

The provider receives the exact financial profile summary and question content as composed by the application. No source evidence reviewed here shows that the provider receives Telegram ID/name through this request body, but transport metadata, account/project identifiers and provider-side logs are outside this source-level conclusion.

## 5. Consent text versus implementation

### 5.1 AI consent text

The /ai_consent response tells the user that:
- the question and “обезличенные показатели бюджета” will be sent to the configured external AI provider;
- the indicators include income, expenses, balance, debt burden, reserve and risk signals;
- Telegram ID and name are not sent;
- AI correspondence is not stored in the service database;
- obvious email, phone and long digit sequences are masked;
- the user should not send names, addresses, contract numbers or bank details;
- consent can be revoked using /ai_revoke.

The actual request path does not store prompt/answer text in the inspected ai_requests schema. But the claim “обезличенные показатели” is stronger than the implementation evidence: the handler sends exact monetary values, not generalized bands or ranges.

### 5.2 Consent persistence

ai_consents stores only user_id and consented_at; one row per user is upserted. There is no source-defined consent text version, content hash, provider/model, data-category version, request binding or append-only history in this table.

privacy_acceptances stores user_id, accepted_at, version, but it is also one mutable current row per user. This does not by itself prove what exact notice body the user saw at a historical time.

### 5.3 Revocation

/ai_revoke deletes the AI consent row and responds that consent has been revoked. It does not, in the inspected handler, cancel or mark an in-flight provider request. The AI request lifecycle separately retains uncertain request reservations for manual reconciliation.

A concurrent revocation during a provider request is a potential race if more than one update-processing process or independent caller can operate for the same user. The inspected main startup config uses one dispatcher with handle_as_tasks=False, which serializes updates handled by that process; deployment multiplicity and all other callers were not verified. Therefore this is recorded as a missing invariant, not as a confirmed exploit or observed incident.

## 6. Response-delivery authorization gap

After the provider returns and local AI cost settlement succeeds, the handler calls message.answer(answer). No new read of privacy consent, AI consent, subscription state or generation/close fence is visible between provider response and Telegram delivery.

Consequences if consent is revoked or the account is closed by another process while the request is in flight:
- the provider may already have received the question and financial summary;
- the handler may still send the generated answer after the revocation/close action;
- there is no durable response-delivery receipt or explicit cancellation state in the inspected handler.

The current single-process sequential update configuration reduces one class of interleaving, but it does not replace a durable cross-process authorization fence. G34 generation closure and D-05 in-flight AI handling remain unresolved.

## 7. Findings and severity

| ID | Finding | Severity | Required closure |
|---|---|---|---|
| G178-F01 | Actual profile summary contains exact monetary values despite consent wording calling the metrics anonymized. | HIGH | Owner decision: exact values vs bands/minimization; revise notice and payload consistently |
| G178-F02 | Regex redaction covers only obvious email, phone and 12–19 digit patterns. | HIGH | Data-minimization design, robust validation and adversarial tests; do not claim full anonymization |
| G178-F03 | AI consent row is not bound to notice version/hash, provider/model or data categories. | HIGH | D-03/O-113-approved evidence model and consent event lifecycle |
| G178-F04 | No post-provider authorization re-check before answer delivery. | HIGH | D-05/G34 close-fence and response-delivery authorization protocol |
| G178-F05 | AI revoke removes consent but does not explicitly cancel/reconcile an in-flight request. | HIGH | Durable in-flight state, UNKNOWN outcome handling and user-visible semantics |
| G178-F06 | External provider retention and logging are not established by application source or the Yandex opt-out header. | HIGH | Current provider contractual/configuration evidence |
| G178-F07 | Exact financial data is sent even though Telegram ID/name are omitted from the inspected message body. | HIGH | Privacy impact review and clear disclosure; omission of direct ID is not equivalent to anonymity |

## 8. Required decisions and boundaries

No implementation is authorized by this audit. Before source changes:
- Owner must decide whether the AI feature may send exact monetary values or must send rounded/banded values.
- Legal review must approve the exact AI consent notice, data categories, provider disclosures and retention statement.
- D-05 must settle in-flight provider request, cost settlement, revocation and answer-delivery behavior.
- G34 must provide a durable close fence and operation/step semantics.
- D-02 must settle key and evidence integrity where consent evidence is versioned/signed.
- O-113 must define retention and deletion for consent evidence, request metadata and provider-related operational records.

Previously approved O150-01..08, G148 Option A, D-03 model C, A2 and B3 remain unchanged. This audit does not approve any new source files, schema, tests, provider settings, production action or legal text.

## 9. Next safe sequence

1. Confirm the full profile-summary construction and every callsite that can invoke the AI adapter.
2. Build an exact field-to-purpose map for provider payloads, including derived values.
3. Prepare an owner decision packet for exact values vs bands and for post-provider authorization.
4. Once decisions and legal review are complete, request separate source/test permission for a narrow implementation.
5. Verify provider payload minimization and revoke/close races in isolated tests only after explicit authorization.

## 10. Explicit non-actions

Documentation only. No source or tests changed; no compile or tests run; no provider request or Telegram API call; no DB, Neon, production, logs, platform console, secret or backup inspected; no service, setting, workflow, deployment, merge or PR changed.

**Conclusion:** G178 shows that separate consent and obvious-pattern redaction exist, but the actual request contains precise financial values and the response path lacks a second authorization check. This must be resolved before claiming the AI flow is fully privacy-safe or production-ready.
