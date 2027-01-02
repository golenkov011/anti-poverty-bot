# G121 — caller-to-context and repository migration map

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC CALLER MAP / ALL ROWS OPEN / NO SOURCE CHANGES  
**Основание:** G54 caller context propagation matrix, G115–G120, approved D-03 model C and A2/B3.

## 1. Purpose

G121 takes the existing machine-readable direct caller matrix and gives each row a target context/repository boundary. It is a migration map, not evidence that any caller has already been migrated.

## 2. Source baseline

Source: docs/generation-g54-caller-context-propagation-matrix.json  
Source blob SHA: a3d3d098596e01ec71d072239bd4268b3213db2f

| Context class | Rows | Direct calls | Target |
|---|---:|---:|---|
| PRODUCT | 43 | 49 | immutable UserDataContext + generation-scoped Product UoW |
| CONSENT_EVIDENCE | 18 | 19 | ConsentEvidenceContext + policy-versioned event evidence; D-03 operation fence |
| MIXED | 8 | 8 | quarantined pending ownership split |
| PAYMENT | 65 | 74 | separate PaymentContext; exact charge/payload/chain identity |
| OPERATIONAL | 6 | 6 | explicit operational scope and stable operation identity |
| **Total** | **140** | **156** | |

All source rows in the baseline are NOT_CLOSED. The G54 matrix explicitly says direct API presence is not proof of generation-fence propagation.

## 3. Context rules

### 3.1 PRODUCT
Capture immutable UserDataContext once at scenario entry and pass it through every repository call, join, upsert, delete, worker envelope and data-bearing response. Product UoW must bind user_id + generation_id. Do not resolve the active generation afresh at each callback or worker step.

Target repository families:
- Profile/progress repository: user_answers and diagnostic_progress.
- Product history repository: generation-scoped financial snapshots.
- Plan/task repository: action_plan_revisions, plan_diagnostic_links, action_tasks and task_schedule_events.
- Reminder repository: user_reminders and task_reminders.
- Paid report repository: expense_breakdowns.
- Product finalization UoW: atomic profile/progress/snapshot/plan/task composition.

### 3.2 CONSENT_EVIDENCE
Use account/subject-scoped evidence with exact policy version and append-only accepted/revoked events under B3. The authorization operation must also carry the exact generation context and D-03 shared lifecycle fence. Consent evidence and product authorization are distinct: a current consent projection alone must not authorize a closed or different generation.

Keep general privacy, AI consent and terms acceptance as distinct purposes and policies. Do not silently merge their event streams.

### 3.3 MIXED
Keep all affected tables quarantined from new backfill/migration until D-05/D-02 resolves:
- global provider spend accounting;
- per-user/per-generation quota;
- AI request lifecycle and settlement;
- operator reconciliation evidence.

Do not infer generation ownership from user_id in the current mixed tables.

### 3.4 PAYMENT
Use PaymentContext and exact Telegram charge ID, invoice payload, subscription chain and currency/amount. Keep payment ledger, charge history, subscription renewal and reconciliation outside Product generation ownership. A successful payment may trigger a separate product operation, but that product operation must independently capture/validate UserDataContext and be idempotent.

### 3.5 OPERATIONAL
Use explicit operation scope, procedure version, lease/fencing identity and stable operation ID. A worker must not silently turn an operational record into product or payment ownership.

## 4. Caller-by-caller migration matrix

The table below reproduces all 140 source rows from G54 and adds the target context rule. It does not silently omit payment or operational callers.

| Row | Source | Caller | API | Tables | Target context | State |
|---|---|---|---|---|---|---|
| G12-001 | bot.py | cmd_accept_privacy | accept_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-002 | bot.py | cmd_cancel | delete_progress | diagnostic_progress | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-003 | bot.py | cmd_financial_history | get_financial_snapshots | financial_snapshots | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-004 | bot.py | cmd_financial_history | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-005 | bot.py | cmd_last_result | get_user | user_answers | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-006 | bot.py | cmd_last_result | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-007 | bot.py | cmd_last_result | list_tasks | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-008 | bot.py | cmd_start | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-009 | bot.py | confirm_delete_me | delete_account_data | ai_request_reconciliation_confirmations, ai_requests, subscriptions | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-010 | bot.py | confirm_delete_me | get_subscription_for_cancellation | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-011 | bot.py | confirm_delete_me | mark_subscription_cancelled | payment_user_locks, telegram_subscription_chains, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-012 | bot.py | confirm_privacy_revoke | revoke_privacy_consent | ai_request_reconciliation_confirmations, ai_requests | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-013 | bot.py | p_stability | finalize_diagnostic | diagnostic_progress, user_answers, financial_snapshots, action_tasks, task_reminders, action_plan_revisions, plan_diagnostic_links | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-014 | bot.py | p_stability | get_financial_snapshots | financial_snapshots | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-015 | bot.py | p_stability | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-016 | bot.py | persist_progress | save_progress | diagnostic_progress | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-017 | bot.py | require_current_privacy_consent | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-018 | bot.py | start_diag | get_progress | diagnostic_progress | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-019 | bot.py | start_diag | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-020 | commercial.py | _buy | create_payment_intent | payment_user_locks, payment_intents | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-021 | commercial.py | _buy | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-022 | commercial.py | _buy | get_subscription_for_cancellation | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-023 | commercial.py | _buy | has_accepted_terms | terms_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-024 | commercial.py | _buy | has_unresolved_payment_activity | confirmed_payment_reviews, telegram_payment_events, payments | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-025 | commercial.py | _buy | mark_payment_intent_failed | payment_intents | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-026 | commercial.py | _require_debt_plan_access | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-027 | commercial.py | _require_expense_privacy_consent | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-028 | commercial.py | _require_paid_followup | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-029 | commercial.py | _require_savings_plan_access | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-030 | commercial.py | _scan_multiple_paid_invoice_payloads | get_payment_intent | payment_intents | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-031 | commercial.py | _scan_unrecorded_paid_invoices | get_payment_by_charge_id | payments, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-032 | commercial.py | _scan_unrecorded_paid_invoices | get_payment_intent | payment_intents | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-033 | commercial.py | accept_terms_callback | accept_terms | terms_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-034 | commercial.py | admin_ai_requests_pending | list_pending_ai_requests | ai_requests | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-035 | commercial.py | admin_chain_cancel_pending | list_chain_cancel_confirmations | subscription_cancel_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-036 | commercial.py | admin_confirm_ai_request_review | claim_ai_request_reconciliation | ai_request_reconciliation_confirmations | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-037 | commercial.py | admin_confirm_ai_request_review | reconcile_ai_request | ai_request_reconciliation_confirmations, ai_requests, ai_usage | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-038 | commercial.py | admin_confirm_chain_cancellation | claim_chain_cancel_confirmation | subscription_cancel_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-039 | commercial.py | admin_confirm_chain_cancellation | finish_chain_cancel_confirmation | subscription_cancel_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-040 | commercial.py | admin_confirm_chain_cancellation | get_telegram_subscription_chain | telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-041 | commercial.py | admin_confirm_chain_cancellation | mark_telegram_subscription_chain_cancelled | subscriptions, telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-042 | commercial.py | admin_confirm_payment_recovery | claim_payment_recovery_confirmation | payment_recovery_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-043 | commercial.py | admin_confirm_payment_recovery | get_payment_by_charge_id | payments, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-044 | commercial.py | admin_confirm_payment_recovery | get_telegram_payment_event | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-045 | commercial.py | admin_confirm_payment_recovery | recover_confirmed_first_payment | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, payments, payment_intents, confirmed_payment_reviews, telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-046 | commercial.py | admin_confirm_payment_recovery | release_payment_recovery_confirmation | payment_recovery_confirmations, confirmed_payment_reviews | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-047 | commercial.py | admin_confirm_payment_renewal_recovery | claim_payment_recovery_confirmation | payment_recovery_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-048 | commercial.py | admin_confirm_payment_renewal_recovery | recover_confirmed_renewal_payment | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-049 | commercial.py | admin_confirm_payment_renewal_recovery | release_payment_recovery_confirmation | payment_recovery_confirmations, confirmed_payment_reviews | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-050 | commercial.py | admin_ops_status | get_operational_queue_summary | — | Explicit operational scope and stable operation identity | NOT_CLOSED |
| G12-051 | commercial.py | admin_ops_status | utc_now | — | Explicit operational scope and stable operation identity | NOT_CLOSED |
| G12-052 | commercial.py | admin_payment_event_review | get_telegram_payment_event | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-053 | commercial.py | admin_payment_event_review | mark_telegram_payment_event_review | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-054 | commercial.py | admin_payment_event_review | record_confirmed_payment_for_review | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-055 | commercial.py | admin_payment_events | list_pending_telegram_payment_events | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-056 | commercial.py | admin_payment_recovery_pending | list_payment_recovery_confirmations | payment_recovery_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-057 | commercial.py | admin_payment_review | list_confirmed_payment_reviews | confirmed_payment_reviews | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-058 | commercial.py | admin_prepare_ai_request_review | prepare_ai_request_reconciliation | ai_requests, ai_request_reconciliation_confirmations | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-059 | commercial.py | admin_prepare_chain_cancellation | get_telegram_subscription_chain | telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-060 | commercial.py | admin_prepare_chain_cancellation | prepare_chain_cancel_confirmation | telegram_subscription_chains, subscription_cancel_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-061 | commercial.py | admin_prepare_payment_recovery | get_payment_by_charge_id | payments, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-062 | commercial.py | admin_prepare_payment_recovery | get_telegram_payment_event | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-063 | commercial.py | admin_prepare_payment_recovery | prepare_payment_recovery_confirmation | payments, subscriptions, telegram_subscription_chains, payment_recovery_confirmations, confirmed_payment_reviews | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-064 | commercial.py | admin_prepare_payment_renewal_recovery | prepare_payment_renewal_recovery_confirmation | payment_recovery_confirmations, confirmed_payment_reviews | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-065 | commercial.py | admin_reconcile_chain_cancellation | finish_chain_cancel_confirmation | subscription_cancel_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-066 | commercial.py | admin_reconcile_chain_cancellation | get_telegram_subscription_chain | telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-067 | commercial.py | admin_reconcile_chain_cancellation | list_chain_cancel_confirmations | subscription_cancel_confirmations | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-068 | commercial.py | admin_reconcile_chain_cancellation | mark_telegram_subscription_chain_cancelled | subscriptions, telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-069 | commercial.py | admin_reconcile_payment_event | reconcile_payment_event_as_processed | telegram_payment_events, payment_user_locks, payments, subscriptions, telegram_subscription_chains, confirmed_payment_reviews | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-070 | commercial.py | admin_refund | get_payment_by_charge_id | payments, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-071 | commercial.py | admin_refund | mark_payment_refund_pending | payments, payment_user_locks | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-072 | commercial.py | admin_refund | mark_payment_refunded | payments, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, subscriptions, telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-073 | commercial.py | admin_refund | mark_subscription_cancelled | payment_user_locks, telegram_subscription_chains, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-074 | commercial.py | admin_refund | record_orphan_star_payment_for_refund | payment_user_locks, payments | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-075 | commercial.py | admin_subscription_chains | list_telegram_subscription_chains | telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-076 | commercial.py | ai_consent | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-077 | commercial.py | ai_consent | set_ai_consent | ai_consents | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-078 | commercial.py | ai_revoke | revoke_ai_consent | ai_consents | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-079 | commercial.py | ask_ai | begin_ai_request | ai_usage, ai_requests | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-080 | commercial.py | ask_ai | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-081 | commercial.py | ask_ai | get_user | user_answers | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-082 | commercial.py | ask_ai | has_ai_consent | ai_consents | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-083 | commercial.py | ask_ai | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-084 | commercial.py | ask_ai | settle_ai_request_by_id | — | QUARANTINED pending D-05/D-02 ownership split | NOT_CLOSED |
| G12-085 | commercial.py | ask_ai | utc_now | — | Explicit operational scope and stable operation identity | NOT_CLOSED |
| G12-086 | commercial.py | cancel_subscription | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-087 | commercial.py | cancel_subscription | get_subscription_for_cancellation | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-088 | commercial.py | cancel_subscription | mark_subscription_cancelled | payment_user_locks, telegram_subscription_chains, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-089 | commercial.py | carry_archived_task | carry_forward_archived_task | action_tasks, task_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-090 | commercial.py | carry_archived_task | utc_now | — | Explicit operational scope and stable operation identity | NOT_CLOSED |
| G12-091 | commercial.py | delete_saved_expense_analysis | delete_expense_breakdown | expense_breakdowns | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-092 | commercial.py | finish_expense_analysis | save_expense_breakdown | expense_breakdowns | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-093 | commercial.py | mark_task_done | complete_task | action_tasks, task_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-094 | commercial.py | mark_task_done | get_plan_calendar | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-095 | commercial.py | mark_task_done | rebalance_overdue_tasks | — | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-096 | commercial.py | mark_task_done | task_progress | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-097 | commercial.py | plans | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-098 | commercial.py | reminder_worker | advance_reminder | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-099 | commercial.py | reminder_worker | advance_task_reminder | user_reminders, task_reminders, action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-100 | commercial.py | reminder_worker | cleanup_expired_expense_breakdowns | expense_breakdowns | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-101 | commercial.py | reminder_worker | get_due_reminders | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-102 | commercial.py | reminder_worker | get_due_task_reminders | task_reminders, action_tasks, user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-103 | commercial.py | reminder_worker | get_subscription | subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-104 | commercial.py | reminder_worker | has_privacy_consent | privacy_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-105 | commercial.py | reminder_worker | is_reminder_due | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-106 | commercial.py | reminder_worker | is_task_reminder_due | task_reminders, action_tasks, user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-107 | commercial.py | reminder_worker | set_reminders | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-108 | commercial.py | reminders | get_reminder_settings | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-109 | commercial.py | reminders | set_reminder_daily_time | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-110 | commercial.py | reminders | set_reminder_interval_hours | user_reminders, task_reminders, action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-111 | commercial.py | reminders | set_reminder_timezone | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-112 | commercial.py | reminders | set_reminders | user_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-113 | commercial.py | reschedule_plan_task | reschedule_task | action_tasks, task_schedule_events, task_reminders | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-114 | commercial.py | show_archived_plan_tasks | get_archived_open_tasks | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-115 | commercial.py | show_plan | list_tasks | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-116 | commercial.py | show_plan_calendar | get_plan_calendar | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-117 | commercial.py | show_plan_calendar | rebalance_overdue_tasks | — | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-118 | commercial.py | show_plan_calendar | utc_now | — | Explicit operational scope and stable operation identity | NOT_CLOSED |
| G12-119 | commercial.py | show_plan_history | get_plan_history | action_tasks, action_plan_revisions, plan_diagnostic_links | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-120 | commercial.py | show_progress | get_financial_snapshots | financial_snapshots | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-121 | commercial.py | show_progress | get_plan_adherence | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-122 | commercial.py | show_progress | get_repeatedly_rescheduled_tasks | action_tasks, task_schedule_events | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-123 | commercial.py | show_progress | task_progress | action_tasks | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-124 | commercial.py | show_task_schedule_history | get_task_schedule_history | action_tasks, task_schedule_events | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-125 | commercial.py | subscription_updated | sync_subscription_auto_renew | payment_user_locks, subscriptions, payments, telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-126 | commercial.py | successful_payment | activate_subscription | payment_user_locks, payments, payment_intents, subscriptions, telegram_subscription_chains | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-127 | commercial.py | successful_payment | add_plan_tasks | action_tasks, task_reminders, action_plan_revisions | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-128 | commercial.py | successful_payment | get_payment_intent | payment_intents | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-129 | commercial.py | successful_payment | get_telegram_payment_event_status | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-130 | commercial.py | successful_payment | get_user | user_answers | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-131 | commercial.py | successful_payment | mark_telegram_payment_event_processed | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-132 | commercial.py | successful_payment | mark_telegram_payment_event_review | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-133 | commercial.py | successful_payment | record_confirmed_payment_for_review | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-134 | commercial.py | successful_payment | record_telegram_payment_event | telegram_payment_events | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-135 | commercial.py | validate_pre_checkout | claim_payment_intent_for_checkout | payment_user_locks, payment_intents, subscriptions | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-136 | commercial.py | validate_pre_checkout | get_payment_intent | payment_intents | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-137 | commercial.py | validate_pre_checkout | has_accepted_terms | terms_acceptances | ConsentEvidenceContext + exact policy/event state; operation authorization also requires D-03 generation fence | NOT_CLOSED |
| G12-138 | commercial.py | view_expense_analysis | get_expense_breakdown | expense_breakdowns | UserDataContext + generation-scoped Product UoW | NOT_CLOSED |
| G12-139 | main.py | main | init_commercial_db | task_reminders, action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments, ai_usage | PaymentContext + exact charge/payload/chain identity; no product generation_id | NOT_CLOSED |
| G12-140 | main.py | main | init_db | — | Explicit operational scope and stable operation identity | NOT_CLOSED |

## 5. High-risk caller clusters

### Diagnostic and profile
- G12-005 get_user from cmd_last_result;
- G12-013 finalize_diagnostic from p_stability;
- G12-016 save_progress from persist_progress;
- G12-018 get_progress from start_diag.

These must share one captured generation identity. Finalization must atomically write profile, snapshot, plan/task data and close progress in one composed UoW.

### Financial history
- G12-003 get_financial_snapshots from cmd_financial_history;
- G12-014 get_financial_snapshots from p_stability;
- G12-120 get_financial_snapshots from show_progress.

All three must use the same generation-scoped ProductRepository contract. No legacy user_id-only fallback is allowed. G12-003 and G12-004 remain specifically open after D-03 approval.

### Consent and privacy
- G12-001 acceptance;
- G12-004/G12-006/G12-008/G12-017/G12-019 and commercial consent checks;
- G12-077/G12-078/G12-082 AI consent;
- G12-023/G12-033/G12-137 terms acceptance;
- G12-012 revoke and G12-009 account deletion.

Every consent read must resolve exact policy/effective event state. Revoke/delete must go through the approved lifecycle coordinator, not direct legacy storage deletion.

### Paid product and reminders
Expense reports, task completion, plans, progress and reminder workers are all product-owned flows. FSM drafts are not represented by the direct SQL manifest and need a separate state-payload audit. Reminder due envelopes and Telegram delivery must retain exact generation identity and re-check the relevant consent/entitlement/delivery fence.

### AI
G12-079 begin_ai_request and G12-084 settle_ai_request_by_id are mixed/quarantined. The AI request must carry its originating generation through reserve, provider call, settlement and response delivery, while global provider spend remains separately accounted. AI consent remains separate and explicit.

### Payments
Payment callers remain in PaymentContext. In particular, successful_payment is not permission to attach payment rows to a generation. If it creates plan tasks, that product-side effect is a distinct, idempotent operation with its own generation capture and authorization.

## 6. Additional surfaces not fully represented by the 140 rows

G24/G118/G119 identify important surfaces outside the direct storage-call matrix:
1. FSM MemoryStorage state/draft payloads and restart behavior.
2. Telegram outbound message delivery and callback handoffs.
3. AI provider request/response boundary and provider logs.
4. Reminder/background worker scheduling and queue envelopes.
5. Dynamic SQL deletion loops and their allowlisted table names.
6. Foreign keys, unique constraints, indexes and cascades in the actual database schema.
7. Backup/restore and external deletion-ledger replay.
8. Indirect wrappers, aliased imports and dynamic dispatch.

These require separate inventories. The 140-row matrix is not a complete transitive call graph.

## 7. Required migration closure evidence

A caller row closes only when:
1. exact current source SHA and reviewed diff are recorded;
2. immutable context is captured at scenario entry;
3. context reaches every storage operation and data-bearing response;
4. repository/UoW validates owner scope and active generation;
5. consent, entitlement and delivery fences are checked at the correct boundary;
6. SQLite/PostgreSQL contract tests pass;
7. concurrency and failure/recovery cases pass where applicable;
8. no legacy user_id-only fallback remains;
9. the corresponding row is updated with verifiable evidence.

A Protocol, DTO, documentation entry or unrun test does not close a caller.

## 8. Open gates

| Gate | State |
|---|---|
| A2/B3 | APPROVED within recorded scope |
| D-03 model C | APPROVED |
| G34 lifecycle | OWNER REVIEW PENDING |
| D-07/D-08 | PENDING |
| D-05/D-02 AI split | PENDING |
| Legal retention/provider treatment | PENDING |
| Source/schema implementation | NOT APPROVED for these changes |
| Tests/Actions | not run; existing restrictions remain |
| Production rollout | NOT APPROVED |

## 9. Next documentation-only step

Prepare G122: a cross-boundary state-carrier inventory for FSM states, reminder jobs, Telegram callback/message delivery and AI provider requests. It must identify where UserDataContext, ConsentEvidenceContext, PaymentContext and operation identity are lost or re-resolved, without changing code or invoking external services.

## 10. Execution record

- All 140 rows/156 calls were loaded from the exact G54 JSON source and included in this matrix.
- Target contexts are architecture mappings, not claims of existing implementation.
- No source code, manifest, SQL/DDL, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
