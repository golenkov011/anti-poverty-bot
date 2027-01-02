# G186 — AI Data Minimization, User-Question Redaction and Provider Payload Contract

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Scope:** inspect the exact data assembled for AI provider requests, user-question redaction, consent prompts, provider transport settings and answer delivery. No provider API, network request, database, test runner or production service was accessed.

## 1. Executive result

The current AI request sends two distinct data groups to the configured external provider:

1. The user's free-text question after a small set of regex substitutions.
2. A structured financial profile containing exact monthly income, essential expenses, discretionary expenses, debt payments, monthly balance, debt ratio and reserve duration, plus overdue, income stability and risk level.

The code labels the structured profile as “Обезличенные показатели бюджета пользователя”, but the values are exact financial amounts. The profile omits the Telegram user ID and obvious direct account identifiers, which is positive, but the data is still personal financial information when associated with a user and should not be described as anonymized solely because direct identifiers are absent.

Findings:

1. **G186-F01 — HIGH: “anonymized” label overstates the transformation.** commercial.py passes exact amounts and financial ratios to ai_assistant.py; they are not masked, generalized or bucketed. This conflicts with the ordinary meaning of anonymized data and the consent/notice wording previously identified in G178/G179.
2. **G186-F02 — HIGH: question redaction is deliberately narrow and cannot guarantee removal of personal data.** The redaction helper masks email-like strings, phone-like number sequences and 12–19 digit sequences. It does not detect names, postal addresses, dates of birth, employer names, bank names, account/contract identifiers of other lengths, URLs, Telegram handles, or indirect identifiers. The source correctly warns users not to submit names, addresses, contract numbers or bank details; this warning is not a technical redaction control.
3. **G186-F03 — HIGH: exact financial profile is sent regardless of what the question needs.** The same full profile dictionary is built for every /ask request. There is no intent-specific field selection, per-question minimization, or explicit user choice between a generalized profile and exact amounts.
4. **G186-F04 — MEDIUM: no explicit payload schema/version or field-level purpose mapping.** The profile is stringified into one text block. There is no stable versioned DTO that can be audited against the privacy notice and consent text.
5. **G186-F05 — MEDIUM: provider logging control is provider-specific and not a universal retention guarantee.** The Yandex path sets x-data-logging-enabled: false; the OpenAI-compatible path has no corresponding standardized control. A request header alone does not establish region, processor terms, retention, support access or backup deletion.
6. **G186-F06 — MEDIUM: answer authorization is checked before provider dispatch, but not again immediately before sending the answer.** The handler checks privacy and AI consent before creating the reservation and calling the provider, then sends the answer after settlement. It does not re-read consent/close state between provider return and message.answer(answer). This is consistent with the race already recorded in G178/G184 and needs a durable lifecycle fence rather than only another isolated boolean check.

No claim is made that the provider retained or disclosed any particular user's data. This audit describes the outbound payload and control gaps visible in source.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | question redaction, /ask, consent checks, exact profile dictionary, settlement and answer delivery |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | message construction, provider config, Yandex header, API request |
| G178 | previously created | payload/redaction/response-delivery static audit |
| G179 | previously created | privacy notice-to-source conformance matrix |
| G184 | 32bfc8c1ce0da4af58a28ef0563b15e39775f0c5 | in-flight request/revoke and data lifecycle review |

## 3. Exact outbound payload

### 3.1 User question

Before provider dispatch, the handler applies these transformations:
- email-like strings → [скрытый email];
- phone-like digit sequences → [скрытый номер];
- 12–19 digit sequences → [скрытые цифры];
- truncation to 800 characters.

The regular expressions are heuristic. They may miss or incorrectly mask text, and they do not recognize semantic identifiers such as a person's name or street address. The consent prompt tells users not to send names, addresses, contract numbers and bank details. This is a useful user warning, but not proof that such data cannot reach the provider.

### 3.2 Structured profile

The /ask handler currently builds the following fields:

| Field | Current representation | Data-minimization observation |
|---|---|---|
| income_rub | exact amount to 2 decimals | Direct financial detail |
| essential_expenses_rub | exact amount to 2 decimals | Direct financial detail |
| discretionary_expenses_rub | exact amount to 2 decimals | Direct financial detail |
| debt_payment_rub | exact amount to 2 decimals | Direct financial detail |
| monthly_balance_rub | exact amount to 2 decimals | Direct financial detail |
| debt_ratio | exact decimal string | Financial ratio |
| reserve_months | exact decimal string | Financial resilience indicator |
| overdue | boolean | Potentially sensitive financial status |
| income_stability | categorical value | Financial/employment stability |
| risk_level | diagnostic category | Derived financial assessment |

The dictionary does not contain the Telegram ID, name or direct account identifiers. However, the exact financial profile can still be personal data when it is processed in the context of a user's request and subscription.

### 3.3 Provider message construction

ai_assistant.py builds a single user message with the heading “Обезличенные показатели бюджета пользователя (суммы в рублях):”, stringifies the entire profile dictionary, and appends the free-text question. The complete system prompt and combined user message are sent to the configured chat-completions endpoint.

The wording “обезличенные” is therefore inaccurate for the exact-amount payload unless the service adopts a documented legal/technical definition and can substantiate it. The safer product wording is “финансовые показатели без прямых идентификаторов” only if that statement is reviewed and matches the actual notice.

## 4. Minimization alternatives for owner decision

These are design alternatives, not an instruction to silently change model behavior.

### Option A — exact amounts with transparent consent

Keep exact amounts only if:
- exact values are demonstrably necessary for the AI feature;
- consent explicitly describes the categories of financial data and external provider processing;
- provider, endpoint, region, subprocessors, retention and security terms are confirmed;
- user can use core functionality without AI where appropriate;
- the data is not called anonymized.

### Option B — generalized bands by default

Convert amounts to approved ranges and send ratios/categories only where they are needed. For example, income/expense bands and a balance category instead of exact ruble values. This reduces precision but may weaken recommendations and requires careful boundary design to avoid misleading outputs.

### Option C — per-request minimization

Select fields according to question intent:
- debt question: debt-payment band, overdue flag and cash-flow category;
- reserve question: reserve band and essential-expense band;
- budget question: balance category and income-stability category.

This has the strongest purpose limitation but requires an explicit intent/field policy, fallback behavior for ambiguous questions and acceptance tests proving fields are not sent unnecessarily.

No option is selected in this audit. D-05, D-10, G34 and O-113 legal/retention decisions remain open.

## 5. Provider transport and retention boundary

The Yandex configuration sets x-data-logging-enabled: false. The OpenAI-compatible path simply uses the configured base URL and API key. Neither source path proves:
- the provider's physical processing region;
- whether request/response data enters abuse-monitoring logs;
- retention periods for requests, support records or backups;
- processor/subprocessor chain and onward transfers;
- support/operator access;
- deletion propagation and backup expiry;
- applicable contractual data-processing terms.

These must be verified for the exact configured provider/account/endpoint. Do not infer them from an API header or SDK configuration.

## 6. Answer delivery and revocation race

The current sequence is:
1. Check privacy consent.
2. Check subscription and separate AI consent.
3. Build profile and reserve request.
4. Call provider.
5. Settle local usage.
6. Send answer to Telegram.

There is no second authorization check between steps 5 and 6. A user can revoke AI consent or privacy consent while the external request is in flight; the already-running handler can still attempt to deliver the answer after provider completion. Rechecking a boolean immediately before send would narrow but not fully serialize this race across processes and lifecycle operations.

Required architecture:
- a durable per-user close/revoke fence;
- a durable AI operation record linked to the request;
- provider invocation marker before external dispatch;
- final answer-delivery authorization under the same lifecycle generation/fence;
- if revoked, suppress delivery but still reconcile provider cost without erasing the evidence;
- clear retention/deletion treatment for minimal operational evidence.

This is cross-context work and must align with G34, ExternalOperation and the AI accounting work. Do not implement as an isolated has_ai_consent() call without the transaction/fence contract.

## 7. Recommended owner decisions

Before implementation, owner/legal review should decide:

1. Is AI allowed to receive exact amounts, or must the default payload use bands?
2. Which fields are necessary for each supported question category?
3. Is free-text question submission allowed with only heuristic masking, or should the UI explicitly instruct users to avoid personal details and use structured inputs for sensitive topics?
4. Which exact provider/endpoint/region is approved, and what contractual retention controls apply?
5. What user-facing wording accurately describes processing and the limits of automated redaction?
6. What minimal AI operation evidence may be retained after consent revocation or account closure, and for how long?

No answer is inferred from prior approvals of ExternalOperation architecture or P0 contracts.

## 8. Acceptance matrix

- AI-DATA-186-01: every outbound field maps to a documented purpose and notice category.
- AI-DATA-186-02: no field is sent unless required by the approved question-purpose policy.
- AI-DATA-186-03: payload terminology does not call exact financial amounts anonymized.
- AI-DATA-186-04: question redaction tests cover email, phone, card/account-like sequences, names, addresses, dates, URLs, handles and false positives; documentation clearly states residual risk.
- AI-DATA-186-05: user-facing consent explains categories, recipient/provider, purpose, optionality and revocation limits accurately.
- AI-DATA-186-06: provider/endpoint/region and retention contract are verified and recorded before production enablement.
- AI-DATA-186-07: revoke before dispatch prevents the provider call.
- AI-DATA-186-08: revoke during dispatch suppresses later answer delivery while preserving cost-reconciliation evidence.
- AI-DATA-186-09: concurrent revoke/answer delivery is serialized by a durable lifecycle fence, not a best-effort boolean recheck.
- AI-DATA-186-10: SQLite/PostgreSQL and multi-process behavior meet the same acceptance contract.

## 9. Explicit non-actions

Documentation-only static review. No source/tests changed; no compile or tests run; no provider API called; no provider/region/retention terms researched; no database/Neon branch inspected; no secrets, request logs, backups or user payloads accessed; no production, Actions, deployment, merge or PR workflow changed.

**Conclusion:** the current AI flow removes some obvious direct identifiers from free text but sends exact financial amounts and does not guarantee anonymization. A clear owner decision on exact amounts versus generalized bands, plus a verified provider and durable revoke/delivery fence, is required before describing this data flow as fully minimized or production-ready.
