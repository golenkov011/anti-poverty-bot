# G176 — Field-Level Personal Data, Purpose, Access, Lifecycle and Deletion Inventory

**Status:** documentation-only static inventory  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review date:** 2026-12-23  
**Scope:** source-level inspection of the current branch; no live database, production environment, Telegram account, provider log, backup or external processor was inspected.

## 1. Purpose and limits

This document converts the existing source schema and deletion callsites into a field-level inventory for the unresolved D-01–D-10 / G34 / O-113 decisions. It is an engineering evidence packet, not a privacy policy, legal opinion, retention schedule, processing-register certification or claim that all data sources have been inventoried.

The inventory distinguishes:
- fields explicitly present in source-defined table schemas;
- fields embedded in JSON or temporary application state;
- operator/provider identifiers;
- current code deletion/retention behavior;
- unknown retention or external copies requiring owner/legal/provider decisions.

No retention duration is inferred where the code does not define one. Database rows being deleted by application code does not establish deletion from Telegram, hosting logs, backups, observability systems, support records or payment-provider systems.

## 2. Source snapshot and evidence basis

The following exact branch files were fetched read-only:

| File | Blob SHA | Use |
|---|---|---|
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | Table DDL, consent/payment/product/AI storage, revoke and account-delete loops |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | Diagnostic profile and progress schema/access |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | Collection gate, account deletion UX and call order |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Paid-flow entry points and AI/payment handlers |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | AI service boundary |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Reminder contract surface |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Product and expense DTO/repository contracts |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | Generation persistence Protocol only |

Source inspection is limited to these files and the relevant line ranges/callsites fetched during this review. It does not assert these are the only storage locations in the whole deployment.

## 3. Source-defined table inventory

The tables below are defined in `commercial_storage.py::init_commercial_db` (DDL block beginning near line 35) or `storage.py::init_db`. Names and fields reflect source DDL, not a live schema introspection.

### 3.1 Financial profile and diagnostic data

| Table | Source fields | Data category / purpose | Current code lifecycle |
|---|---|---|---|
| `user_answers` | `user_id`, `income_kopecks`, `essential_expenses_kopecks`, `discretionary_expenses_kopecks`, `debt_payment_kopecks`, `savings_kopecks`, `has_overdue`, `tracks_expenses`, `has_budget`, `impulse_spending`, `income_stability`, `current_step` | Direct Telegram user identifier plus financial profile and behavioral answers used for diagnosis | Updated on profile save; removed by privacy revoke and account deletion |
| `diagnostic_progress` | `user_id`, `answers_json`, `current_step` | Incomplete diagnostic answers; JSON includes profile fields, schema version and last accepted Telegram message ID | Replaced as diagnostic advances; removed on completion/cancel/revoke/account deletion |
| `financial_snapshots` | `snapshot_id`, `user_id`, `recorded_at`, `income_kopecks`, `balance_kopecks`, `debt_ratio`, `reserve_months`, `risk_level` | Derived financial history and risk indicators | Current implementation retains at most 12 snapshots in normal diagnostic finalization; removed by revoke/account deletion |
| `plan_diagnostic_links` | `plan_id`, `user_id`, `snapshot_id`, `recorded_at`, `income_kopecks`, `balance_kopecks`, `debt_ratio`, `reserve_months`, `risk_level` | Duplicated financial summary tying a plan revision to diagnostic result | Removed by revoke/account deletion |
| `action_plan_revisions` | `plan_id`, `user_id`, `previous_plan_id`, `source`, `created_at`, `previous_open_count`, `previous_done_count`, `new_task_count` | Plan lineage and progress counts | Removed by revoke/account deletion |
| `action_tasks` | `task_id`, `user_id`, `title`, `due_at`, `status`, `created_at`, `completed_at`, `schedule_locked`, `plan_id`, `supersedes_task_id` | Personalized action-plan tasks; task title may reveal a user's financial action | Removed by revoke/account deletion |
| `task_schedule_events` | `event_id`, `task_id`, `user_id`, `old_due_at`, `new_due_at`, `source`, `created_at` | Task schedule-change history | Removed by revoke/account deletion |
| `task_reminders` | `task_id`, `user_id`, `enabled`, `next_at`, `last_sent_at` | Per-task notification schedule | Removed by revoke/account deletion |
| `user_reminders` | `user_id`, `enabled`, `next_at`, `updated_at`, `interval_hours`, `timezone_name`, `daily_time` | Reminder preference and timing/time-zone metadata | Removed by revoke/account deletion |

### 3.2 Consent and legal-notice evidence

| Table | Source fields | Data category / purpose | Current code lifecycle |
|---|---|---|---|
| `privacy_acceptances` | `user_id`, `accepted_at`, `version` | Evidence of acceptance of the current financial-data notice | Replaced on new acceptance; deleted by revoke/account deletion |
| `ai_consents` | `user_id`, `consented_at` | Separate AI consent flag/evidence | Deleted by AI revoke, privacy revoke and account deletion |
| `terms_acceptances` | `user_id`, `accepted_at`, `version` | Evidence of terms acceptance | Deleted by account deletion; not included in the current privacy-revoke deletion loop |

The source stores one current row per user for each of these tables; it does not preserve a versioned append-only consent history in these tables. Whether this is sufficient evidence, what notice text/version must be retained, and for how long remain legal/owner decisions. D-03 model C is approved as a design direction, but that approval does not settle retention periods or final notice text.

### 3.3 Paid financial analysis and AI accounting

| Table | Source fields | Data category / purpose | Current code lifecycle |
|---|---|---|---|
| `expense_breakdowns` | `user_id`, `data_json`, `updated_at`, `expires_at` | Completed expense categories and integer amounts stored as JSON | Application expiry is 30 days; lazy read and cleanup function physically delete expired rows; explicit delete/revoke/account deletion also remove |
| `ai_requests` | `request_id`, `user_id`, `period`, `reserve_kopecks`, `status`, `created_at`, `settled_at`, `input_tokens`, `output_tokens`, `actual_cost_kopecks` | AI request lifecycle, quota reserve and provider cost accounting; no prompt/answer field in this table's DDL | Deleted by privacy revoke/account deletion; unresolved requests are also used to locate operator reconciliation metadata |
| `ai_usage` | `user_id`, `period`, `request_count`, `input_tokens`, `output_tokens`, `cost_kopecks` | Per-user usage and cost aggregates | Deleted by privacy revoke/account deletion |
| `ai_request_reconciliation_confirmations` | `request_id`, `admin_id`, `created_at`, `status`, `outcome`, `input_tokens`, `output_tokens`, `actual_cost_kopecks` | Operator confirmation for reconciling an uncertain AI request; request_id links indirectly to user via `ai_requests` | Removed by a subquery before corresponding `ai_requests` rows are deleted |
| `expense_breakdowns.data_json` | JSON array of `category` and `amount_kopecks` | Detailed expense categories and amounts | Expiry at 30 days is explicit in code |
| Temporary FSM drafts | Expense wizard: category/amount items; debt wizard: income, expenses, debts, rates, arrears, strategy and extra payment; savings wizard: target/current/monthly contribution/horizon | Temporary user-entered financial details in bot conversation state | Source comments/handlers indicate drafts live in FSM MemoryStorage and are lost on process restart; no persistent DB table is defined for these drafts |

The AI service sends user questions to the configured provider, but the inspected `ai_requests` schema does not contain prompt or answer text. This inventory does not establish what the AI provider, Telegram, runtime logs or hosting platform retain.

### 3.4 Payment, subscription and operational records

| Table | Source fields | Data category / purpose | Current code lifecycle |
|---|---|---|---|
| `payment_intents` | `payload`, `user_id`, `plan`, `currency`, `amount`, `status`, `created_at`, `checkout_claimed_at`, `checkout_query_id` | Invoice intent, amount and checkout idempotency metadata | Deleted by privacy revoke and account deletion |
| `payments` | `charge_id`, `payload`, `user_id`, `plan`, `currency`, `amount`, `status`, `created_at` | Payment ledger and provider transaction reference | Intentionally retained by privacy revoke/account deletion for accounting/audit |
| `telegram_payment_events` | `charge_id`, `user_id`, `payload`, `currency`, `amount`, `is_recurring`, `is_first_recurring`, `expires_at`, `status`, `failure_reason`, `received_at`, `processed_at` | Durable inbound Telegram payment event and reconciliation status | Not deleted by current revoke/account-delete loops |
| `confirmed_payment_reviews` | `charge_id`, `user_id`, `payload`, `currency`, `amount`, `is_recurring`, `is_first_recurring`, `expires_at`, `reason`, `status`, `created_at`, `resolved_at` | Operator review record for confirmed but not normally finalized payment | Not deleted by current revoke/account-delete loops |
| `telegram_subscription_chains` | `initial_charge_id`, `user_id`, `invoice_payload`, `plan`, `currency`, `amount`, `last_charge_id`, `starts_at`, `expires_at`, `auto_renew`, `state`, `review_reason`, `created_at`, `updated_at` | Subscription chain identity, payment references, expiry and reconciliation state | Not deleted by current revoke/account-delete loops |
| `subscriptions` | `user_id`, `plan`, `status`, `starts_at`, `expires_at`, `telegram_charge_id`, `auto_renew`, `last_payment_charge_id`, `updated_at` | Current entitlement and Telegram subscription references | Retained; account deletion updates status to cancelled and auto_renew=0 |
| `subscription_cancel_confirmations` | `initial_charge_id`, `user_id`, `admin_id`, `created_at`, `status` | Operator confirmation record for chain cancellation | Not deleted by current revoke/account-delete loops |
| `payment_recovery_confirmations` | `charge_id`, `user_id`, `admin_id`, `auto_renew`, `created_at`, `status` | Operator-assisted payment recovery confirmation | Deleted by privacy revoke/account deletion |
| `payment_user_locks` | `user_id` | Technical serialization row for payment operations | Not deleted by current revoke/account-delete loops |

Payment identifiers such as `charge_id`, `initial_charge_id`, `last_charge_id`, invoice payload and checkout query ID are not ordinary profile fields. They can identify or correlate provider transactions and therefore require restricted access, integrity protection and an owner/legal decision on accounting retention. The current source stores several of these identifiers in clear text; the P0 ExternalOperation HMAC identity work does not retroactively pseudonymize existing payment tables.

## 4. Current access surfaces and processing boundaries

### 4.1 User-facing collection and access

- Diagnostic data is collected only in private chats: `bot.py` applies a private-chat router filter.
- Starting the diagnostic checks the current privacy notice acceptance; when missing, financial answers are not collected.
- Paid financial wizards are private-chat only in `commercial.py`.
- Financial calculations and expense/debt/savings workflows consume values supplied in the conversation. Temporary drafts are held in FSM state, not the persistent relational tables listed above.
- User-facing commands expose selected diagnosis, plan, history, expense and subscription information; this inventory does not constitute a complete authorization review of every command.

### 4.2 Operator access

The source has admin-only payment/AI reconciliation and review commands gated by `ADMIN_TELEGRAM_ID`. Operator metadata includes `admin_id` and can expose Telegram user IDs, transaction references, amounts, plan names, token counts, costs, and event/reconciliation reasons. The inspected schema does not itself define row-level operator roles or an audit of every read.

### 4.3 External systems and copies

The following are outside the inspected application DB deletion loops:
- Telegram messages and bot chat history;
- Telegram Stars transaction and subscription records;
- AI provider request/abuse/diagnostic logs and provider-side retention;
- hosting/runtime logs, process diagnostics and platform backups;
- GitHub repository contents, commits and CI artifacts;
- support messages or manual operator records outside the DB.

The source's `/delete_me` response explicitly tells the user that Telegram message history and platform technical logs are not deleted by the command. No source evidence reviewed here proves provider-side deletion or backup expiry.

## 5. Current deletion and retention behavior

### 5.1 `/revoke_privacy` / `revoke_privacy_consent`

Current source deletion loop removes:
- `privacy_acceptances`
- `user_answers`
- `diagnostic_progress`
- `financial_snapshots`
- `plan_diagnostic_links`
- `task_reminders`
- `task_schedule_events`
- `action_tasks`
- `action_plan_revisions`
- `user_reminders`
- `ai_consents`
- `ai_usage`
- `ai_requests`
- `expense_breakdowns`
- `payment_intents`
- `payment_recovery_confirmations`

It first deletes `ai_request_reconciliation_confirmations` for request IDs belonging to the user's `ai_requests`. It retains the payment ledger, Telegram payment events, confirmed payment reviews, subscription chain records, subscription records, cancellation confirmations, terms acceptance and payment-user lock rows. The function's docstring says subscription cancellation is separate and Telegram history/provider logs are outside this DB.

### 5.2 `/delete_me` / `delete_account_data`

The bot requests explicit text confirmation. If a subscription is returned by `get_subscription_for_cancellation`, the handler calls Telegram's subscription-cancel API, then synchronizes local cancellation against the exact Telegram charge ID, and only then calls `delete_account_data`.

The account-delete DB function removes:
- `task_reminders`
- `task_schedule_events`
- `action_tasks`
- `plan_diagnostic_links`
- `action_plan_revisions`
- `user_reminders`
- `ai_consents`
- `ai_usage`
- `ai_requests`
- `terms_acceptances`
- `privacy_acceptances`
- `expense_breakdowns`
- `payment_intents`
- `payment_recovery_confirmations`
- `financial_snapshots`
- `diagnostic_progress`
- `user_answers`

It also removes AI reconciliation confirmation rows via the request-ID subquery, updates the current subscription row to `status='cancelled'` and `auto_renew=0`, and intentionally retains the payment ledger. The user-facing response says payment history, payment events and reconciliation results, subscription-chain journal, cancellation confirmations and payment lock rows remain.

### 5.3 Retention periods actually encoded in source

| Data | Source-defined duration | Evidence / qualification |
|---|---:|---|
| Completed expense breakdown | 30 days | Explicit `expires_at = now + 30 days`, lazy deletion and cleanup function |
| Financial snapshots | At most 12 rows per user in normal finalization | Count cap, not a time-based retention period |
| Diagnostic progress | No time limit found in inspected code | Removed on completion/cancel/revoke/account deletion |
| AI requests/usage | No time limit found in inspected code | Deleted on privacy revoke/account deletion |
| Consent records | No time limit found in inspected code | Current-row upsert; deleted as specified above |
| Payment ledger/events/reviews/chains | No time limit found in inspected code | Some retained on revoke/account deletion; no source-defined expiry |
| Subscription records | No time limit found in inspected code | Retained and status changed on account deletion |
| Temporary FSM drafts | Process-memory lifetime | Lost on process restart per current design; no persistent TTL found |
| Telegram/provider/hosting/GitHub/backup copies | Not established | Requires external system contracts and evidence |

“No time limit found” means the inspected source does not encode one; it does not mean indefinite retention has been approved or is lawful.

## 6. Cross-cutting risks and unresolved controls

| ID | Finding | Severity | Required closure evidence |
|---|---|---|---|
| G176-F01 | Retained payment-related tables contain direct user IDs and raw provider identifiers, including events/reviews/chain/cancellation records. | HIGH | Approved D-04/D-09/D-10 and O-113 decisions; exact legal/accounting purpose and retention; access controls; deletion/anonymization decision |
| G176-F02 | Privacy revoke and account deletion intentionally retain different sets; terms acceptance is retained on revoke but deleted on account deletion. | HIGH | Owner-approved state-by-state matrix tied to G34 lifecycle and lawful purpose |
| G176-F03 | Current consent tables are mutable one-row-per-user records, not append-only historical evidence. | HIGH | D-03/O-113 decision on evidence sufficiency, notice version, retention and proof |
| G176-F04 | Source-defined 30-day expiry exists only for completed expense breakdowns among the reviewed user-financial tables; snapshots use a count cap, not time retention. | HIGH | O-113 field-level retention schedule; implement only after approval |
| G176-F05 | AI request schema excludes prompts/answers, but provider and platform copies are outside the app DB and unverified. | HIGH | D-05 provider inventory, contracts, retention/deletion evidence and in-flight request handling |
| G176-F06 | ExternalOperation persistence and audit tables are not part of the current `init_commercial_db` schema snapshot; their future audit retention must not be inferred from P0 contracts. | HIGH | G34/O-113 and migration/readiness approvals before schema implementation |
| G176-F07 | `payment_user_locks` rows are not deleted for revoked/deleted users. They are technical identifiers with user_id; cleanup policy is not defined. | MEDIUM | Owner decision whether to retain, anonymize or safely garbage-collect after all payment workflows close |
| G176-F08 | FSM temporary drafts are not part of relational deletion; `/delete_me` clears state before confirmation and reports the active draft is removed, but exact FSM backend durability/backup behavior must be verified for deployment. | MEDIUM | D-01/D-05/D-09 runtime and platform evidence |
| G176-F09 | Deletion code cannot remove Telegram chat history, provider logs, hosting logs, GitHub data or backups. | HIGH | External processor inventory, user-facing boundary, retention/deletion request procedures and proof |
| G176-F10 | Existing payment tables store raw charge IDs and payloads while P0 adds HMAC identities for new generic operations. | HIGH | Approved migration strategy for legacy references; dual lookup/key rotation plan; no unsafe retroactive rewrite |

## 7. Owner decision crosswalk

This inventory does not reopen already approved decisions:
- O150-01..08 remain approved as recorded in G151.
- G148 Option A remains approved.
- D-03 model C remains approved as a direction, not as final legal text or retention.
- A2 and B3 remain approved only within their recorded scope.

The following remain owner/legal/provider gates before lifecycle or retention implementation:
- D-01: data processor/hosting jurisdiction and residency.
- D-02: HMAC/integrity key storage and rotation.
- D-04: payment evidence, unknown charges and entitlement/accounting treatment.
- D-05: AI in-flight requests, provider data and cost settlement.
- D-06: reminder send ambiguity and revoke races.
- D-08: test database identity and permissions.
- D-09: backup/restore and deletion-ledger replay.
- D-10: legal/tax/consumer/operator model.
- G34-O1..O5: lifecycle procedure, state, retry, graph, notification and quarantine decisions.
- O-113-01..10: qualified legal review of field-level purpose, lawful basis, retention, deletion, accounting exceptions and external processors.

No retention duration is recommended here because the necessary legal and accounting facts are not established in the inspected source.

## 8. Implementation gates and safe next sequence

1. Reconcile this inventory against the complete G54 caller manifest and all source modules, including logging, FSM backend, configuration, deployment platform and payment-support flows.
2. Resolve D-01/D-02/D-04/D-05/D-06/D-09/D-10 and G34/O-113 owner/legal gates.
3. Produce an owner-approved data lifecycle matrix for each command/state: collect, use, disclose, export, revoke, account-delete, legal/accounting retain, anonymize, purge, backup expiry.
4. Only then specify the G34 lifecycle ledger and deletion receipts, including how retained payment evidence is detached from ordinary product identity without breaking accounting/reconciliation.
5. Implement in a separately approved source/schema work package with migration preflight, backup/recovery, adapter parity and failure injection.
6. Verify behavior in the isolated test database only after separate authorization; no production action is implied.

## 9. Explicit non-actions

This generation changed documentation only. It did not:
- modify application source code or tests;
- create or alter SQL schema, tables, migrations or live database data;
- inspect or connect to Neon, SQLite production data or backups;
- call Telegram APIs or AI providers;
- change Infrlo, environment variables, secrets, GitHub Actions, production, deployment or services;
- merge or retarget any pull request;
- approve a privacy policy, legal basis, retention period, payment retention exception or production readiness.

**Conclusion:** G176 provides a source-grounded field inventory and identifies the concrete mismatch between current deletion behavior and the still-unresolved lifecycle/retention requirements. It is an input to owner/legal decisions and later G34 implementation, not permission to change source or schema.
