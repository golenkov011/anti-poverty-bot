# G179 — Privacy Notice to Source Storage and Deletion Conformance Matrix

**Status:** documentation-only static review  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Scope:** compare the exact current PRIVACY_NOTICE_TEXT and user-facing consent flows with the current source DDL, AI consent flow, privacy-revoke loop and account-delete loop. No legal sufficiency conclusion.

## 1. Executive result

The current notice is unusually transparent about several important boundaries:
- it lists financial profile, diagnosis, paid expense/debt/savings data and plan history;
- it distinguishes temporary FSM drafts from saved expense reports;
- it discloses the 30-day expense-report period;
- it states that hosting jurisdiction and the complete infrastructure processor list are not confirmed;
- it distinguishes privacy revocation from subscription cancellation;
- it explains that Telegram history and external platform logs are not deleted by the bot.

The static comparison nevertheless finds items that should be resolved before treating the notice as final:
1. Some source-defined retained operator/payment metadata is not described field-by-field in the notice.
2. The notice describes the hosting and processor picture as incomplete; this is a blocker, not a substitute for completing D-01/D-10.
3. The notice describes a mutable consent record, while the implementation does not preserve the exact notice text/hash shown at acceptance.
4. The AI-specific consent wording says the metrics are anonymized, while G178 found that exact financial values are sent.
5. The notice states that certain plan history is retained until revocation/account deletion; the source delete loops do remove those tables, but the code does not define a separate time-based retention period.
6. The privacy-revoke notice describes the broad retained payment categories, but exact retained table/field inventory and the reason/retention authority are not established in source.

## 2. Source snapshot

| File | Blob SHA | Role |
|---|---|---|
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | PRIVACY_NOTICE_TEXT, /privacy, /accept_privacy, /revoke_privacy |
| commercial_storage.py | 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a | schema, consent persistence, revoke/account-delete SQL |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | /ai_consent, /ai_revoke, /ask |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | actual provider payload composition |

The privacy notice version in source is 2026-12-23-plan-history-carryover-v6. The acceptance handler persists this version through the current privacy notice constant.

## 3. Notice-to-source coverage matrix

| Notice statement / category | Source evidence | Conformance assessment |
|---|---|---|
| Telegram user ID and diagnostic answers are processed | user_answers and diagnostic_progress use user_id; bot collects profile fields | Consistent at a high level |
| Income, expenses, debts, savings and financial habits | user_answers DDL contains five monetary fields and behavior flags; diagnostic progress JSON contains answers | Consistent |
| Incomplete answers and diagnostic results | diagnostic_progress and financial_snapshots | Consistent |
| Expense categories and amounts for paid analysis | expense_breakdowns.data_json contains category and amount_kopecks | Consistent |
| Plan versions, task dates/statuses, revisions and carry-forward links | action_plan_revisions, action_tasks, task_schedule_events, plan_diagnostic_links | Consistent |
| Plan history until revoke or account deletion; no separate automatic expiry | revoke/account-delete loops delete these plan tables; no time TTL in inspected DDL/callsites | Consistent, but retention is owner/legal unresolved |
| Incomplete expense input is temporary FSM state | main.py configures MemoryStorage; paid expense draft uses FSM | Consistent with configured process-memory backend; platform memory capture is not assessed |
| Completed expense breakdown up to 30 days | save_expense_breakdown sets expires_at to now + 30 days; lazy and periodic cleanup exist | Consistent |
| Debt wizard inputs temporary, not saved in application DB | inspected flow stores draft in FSM; no dedicated debt-draft table in DDL | Consistent for current flow |
| Savings wizard inputs temporary, not saved in application DB | inspected flow stores draft in FSM; no dedicated savings-draft table in DDL | Consistent for current flow |
| Messages transmitted through Telegram | bot is Telegram/aiogram application | Consistent; Telegram's own retention is outside app control |
| External hosting provider used | main.py starts app; exact hosting platform config not inspected | Consistent at general level; processor details incomplete |
| Hosting country, complete processor list and other retention periods not confirmed | source notice says these are not confirmed | Honest disclosure, but unresolved pre-launch blocker |
| Privacy revoke deletes profile, progress, results, plans, tasks, reminders and AI data | revoke_privacy_consent deletes corresponding tables | Broadly consistent |
| Revoke deletes pending payment intents | payment_intents included in revoke loop | Consistent |
| Payment history, events/reconciliations, chain records and cancellation confirmations retained | payments, telegram_payment_events, confirmed_payment_reviews, telegram_subscription_chains, subscription_cancel_confirmations retained | Consistent at category level |
| Subscription remains unchanged on privacy revoke | revoke_privacy_consent does not update subscriptions | Consistent |
| Account deletion is a separate procedure | /delete_me uses separate confirmation and delete_account_data path | Consistent |
| Bot cannot delete Telegram history or external platform logs | source notice and /delete_me response say so | Consistent with application's own deletion scope |

## 4. Specific omissions and wording gaps

### 4.1 Retained payment and operator metadata

The notice says payment history, payment events/reconciliations, subscription chain journal, cancellation confirmations and technical payment-lock records are retained. The source schema reveals the actual fields include:
- Telegram user IDs;
- raw Telegram charge IDs and initial/last charge IDs;
- invoice payloads;
- plan, currency, amount and event status;
- recurring/first-recurring flags and expiry;
- review reasons and reconciliation status;
- admin Telegram IDs and confirmation timestamps;
- payment-user lock user IDs.

The notice does not enumerate every field. This may be acceptable for a concise notice only if the final legal disclosure and detailed processing register identify the data and the purpose/retention exception. The source itself does not establish that legal basis or retention period.

### 4.2 Payment recovery confirmation rows

The privacy-revoke loop deletes payment_recovery_confirmations, even though the notice's retained payment categories do not explicitly name these rows. This is not a contradiction in the direction of retention, but the data inventory and notice should make clear that pending operator recovery confirmations are deleted with user-linked data while payment events/reviews and chain records are retained.

### 4.3 Terms acceptance

terms_acceptances is deleted by account deletion but not by privacy revoke. The privacy notice does not explicitly describe this table or distinguish terms acceptance evidence from privacy-consent evidence. The owner/legal policy must determine whether and why terms evidence is retained after a privacy revoke, and whether account deletion may remove it.

### 4.4 AI consent wording

The separate /ai_consent message says that “обезличенные показатели бюджета” are sent to the AI provider. G178 shows that exact monetary values are placed in the provider profile summary. The phrase should not be treated as an established anonymization claim. A new approved notice must accurately describe the actual payload or the payload must be minimized before that claim is used.

### 4.5 Consent evidence granularity

The privacy acceptance table stores only one current row per user: accepted_at and version. The source does not preserve the exact text/hash, delivery event, Telegram message ID, language, provider configuration or data categories accepted at that time. The AI consent table stores only user_id and consented_at.

This is a technical evidence gap, not a legal conclusion that the current consent is invalid. D-03 model C and O-113 decisions must settle evidence requirements before a migration is designed.

### 4.6 No automatic retention for many categories

The notice explicitly says that plan history has no separate automatic expiry. The source also has no time-based expiry in the inspected code for several other categories, including payment events/reviews/chains, subscriptions, consent records, AI usage/request metadata and snapshots beyond the 12-row cap. These should be distinguished in the full retention schedule rather than described generically as “until deletion” without purpose-specific review.

## 5. Deletion behavior matrix

| Data family | Privacy revoke | Account deletion | Notes |
|---|---|---|---|
| Financial profile and diagnostic progress | Delete | Delete | Direct user-keyed tables |
| Financial snapshots and plan/task history | Delete | Delete | Includes schedule history and carry-forward metadata |
| User/task reminders | Delete | Delete | Current source loops |
| Expense breakdowns | Delete | Delete | 30-day expiry also applies |
| AI consent, usage and request metadata | Delete | Delete | AI reconciliation confirmation rows removed by request_id subquery |
| Privacy acceptance | Delete | Delete | New explicit consent required after revoke |
| Terms acceptance | Retain | Delete | Must be covered by approved evidence/retention policy |
| Payment intents | Delete | Delete | Pending intents are not retained by these paths |
| Payment recovery confirmations | Delete | Delete | User-linked confirmation rows |
| Payments ledger | Retain | Retain | Source explicitly says retained for accounting/audit |
| Telegram payment events | Retain | Retain | Includes user_id and raw charge ID |
| Confirmed payment reviews | Retain | Retain | Includes user_id, payload, amount and review reason |
| Subscription chains | Retain | Retain | Includes raw initial/last charge references and user_id |
| Subscriptions | Retain unchanged | Retain, mark cancelled/auto_renew=0 | Revoke does not cancel subscription |
| Subscription cancellation confirmations | Retain | Retain | Includes user_id and admin_id |
| Payment-user lock rows | Retain | Retain | Technical row keyed by user_id |
| Telegram chat history | Not deleted | Not deleted | External to application DB |
| Hosting/provider logs and backups | Not deleted by app code | Not deleted by app code | Actual external retention unknown |

## 6. Risk register

| ID | Finding | Severity | Required closure |
|---|---|---|---|
| G179-F01 | AI-specific consent says anonymized metrics but actual payload contains exact financial values. | HIGH | Resolve G178 exact-value/banding decision and align payload + wording |
| G179-F02 | Retained payment tables contain direct user IDs and raw provider identifiers; notice states categories but not exact field inventory or approved retention basis. | HIGH | D-04/D-09/D-10 and O-113 legal/accounting sign-off |
| G179-F03 | terms_acceptances is retained on privacy revoke but deleted on account deletion; rationale and evidence treatment are not defined. | HIGH | Owner/legal decision and G34 state-specific retention matrix |
| G179-F04 | Consent rows do not preserve exact notice content/hash or append-only history. | HIGH | D-03/O-113 evidence contract |
| G179-F05 | External hosting/provider inventory and location are explicitly incomplete. | HIGH | D-01/D-10 verified processor/region inventory |
| G179-F06 | Notice's broad payment-retention wording does not describe the separate deletion of payment recovery confirmations. | MEDIUM | Align field-level register and user-facing wording |
| G179-F07 | Many data categories have no source-defined time retention; 12 snapshots is a count cap, not a duration. | HIGH | O-113 schedule with lawful purpose and backup expiry |
| G179-F08 | Current notice is explicitly preliminary and not final privacy policy. | HIGH | Legal review, operator details, contact and final documents before external pilot/paid launch |

## 7. Owner decisions remain separate

This matrix does not decide:
- operator identity, legal form, legal basis or consumer/tax model;
- hosting and processor region;
- retention duration for payments, consent, AI metadata, logs or backups;
- accounting exceptions to deletion;
- whether exact financial amounts may be sent to an AI provider;
- whether AI consent evidence must be immutable and provider/model-specific.

Relevant open gates: D-01, D-02, D-04, D-05, D-09, D-10; G34-O1..O5; O-113-01..10. Previously approved O150-01..08, G148 Option A, D-03 model C, A2 and B3 remain unchanged.

## 8. Next safe sequence

1. Produce a final owner/legal decision table for each retained payment/consent/terms record.
2. Resolve AI exact-values vs bands and update the payload/notice only under separate source approval.
3. Verify processor and hosting region, runtime logs, backup lifecycle and external deletion paths.
4. Define exact consent evidence and retention contract.
5. Only after these decisions, design G34 migration, deletion receipts and evidence retention; request separate source/schema/test permissions.

## 9. Explicit non-actions

Documentation only. No source or tests changed; no compile/tests run; no live database, Telegram, provider or hosting API accessed; no secrets or environment values inspected; no production, deployment, GitHub Actions, merge or PR workflow changed; no legal policy or retention duration approved.

**Conclusion:** G179 shows the notice is directionally aligned with many current storage and deletion behaviors, and it openly acknowledges major unknowns. It is not yet a final compliance basis: exact AI payload wording, retained payment/terms evidence, consent proof and external processor/retention facts still require decisions and verification.
