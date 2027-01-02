# G98 — source hash freeze and API-to-caller closure worksheet

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC INVENTORY / NO CALLER CLOSED  
**Источник:** G54 caller context propagation matrix, cross-checked against G81 and G90.

## 1. Purpose and scope

G98 выполняет безопасные пункты G97 A-01/A-05/A-06:

- фиксирует точные исходные source hashes, использованные G54;
- отделяет database-backed APIs от pure Clock/read-model/startup responsibilities;
- строит API-level worksheet для всех unique API groups, сохраняя исходные caller row IDs и call counts.

Это inventory/traceability artifact. Он не подтверждает, что APIs перенесены, что adapters существуют, или что callers безопасны в runtime. Все G54 rows остаются NOT_CLOSED.

## 2. Source freeze

| Source | SHA / identity | Role |
|---|---|---|
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | Telegram handlers and product/payment/consent callers |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | paid features, AI, payment and reminder callers |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | startup and worker composition |
| G54 caller manifest | a3d3d098596e01ec71d072239bd4268b3213db2f | exact 140-row / 156-call input |
| G54 callsite manifest | 964a8dd83d868fbe645a7cd2c35bd2814cb59230 | source callsite inventory reference |
| G54 function-table manifest | 557acb4f11775682713730859655586932706a3d | function/table inventory reference |

These hashes are a point-in-time baseline only. Any source change requires a fresh inventory and invalidates the zero-legacy-call gate until reconciliation.

## 3. Reconciled totals

| Classification | Rows | Direct calls | Unique API groups |
|---|---:|---:|---:|
| CONSENT_EVIDENCE | 18 | 19 | 7 |
| PRODUCT | 43 | 49 | 34 |
| PAYMENT | 65 | 74 | 38 |
| MIXED | 8 | 8 | 8 |
| OPERATIONAL | 6 | 6 | 3 |
| **Total** | **140** | **156** | **90** |

G54 source manifest says every row is NOT_CLOSED, entry context is UNVERIFIED, immutable context propagation is UNVERIFIED and final delivery/side-effect fence is REVIEW_REQUIRED.

## 4. API-to-caller closure worksheet

Each API group lists all source row IDs and callers. Multiple callers are deliberately not collapsed into a single closure result. Calls are summed from G54 row counts.

### CONSENT_EVIDENCE — 7 unique API groups

| API | G54 row IDs | Callers | Calls | Tables | Status |
|---|---|---|---:|---|---|
| accept_privacy_consent | G12-001 | cmd_accept_privacy | 1 | privacy_acceptances | NOT_CLOSED |
| accept_terms | G12-033 | accept_terms_callback | 1 | terms_acceptances | NOT_CLOSED |
| has_accepted_terms | G12-023, G12-137 | _buy, validate_pre_checkout | 2 | terms_acceptances | NOT_CLOSED |
| has_ai_consent | G12-082 | ask_ai | 1 | ai_consents | NOT_CLOSED |
| has_privacy_consent | G12-004, G12-006, G12-008, G12-017, G12-019, G12-026, G12-027, G12-029, G12-076, G12-083, G12-104 | cmd_financial_history, cmd_last_result, cmd_start, require_current_privacy_consent, start_diag, _require_debt_plan_access, _require_expense_privacy_consent, _require_savings_plan_access, ai_consent, ask_ai, reminder_worker | 12 | privacy_acceptances | NOT_CLOSED |
| revoke_ai_consent | G12-078 | ai_revoke | 1 | ai_consents | NOT_CLOSED |
| set_ai_consent | G12-077 | ai_consent | 1 | ai_consents | NOT_CLOSED |

### PRODUCT — 34 unique API groups

| API | G54 row IDs | Callers | Calls | Tables | Status |
|---|---|---|---:|---|---|
| add_plan_tasks | G12-127 | successful_payment | 1 | action_tasks, task_reminders, action_plan_revisions | NOT_CLOSED |
| advance_reminder | G12-098 | reminder_worker | 2 | user_reminders | NOT_CLOSED |
| advance_task_reminder | G12-099 | reminder_worker | 2 | user_reminders, task_reminders, action_tasks | NOT_CLOSED |
| carry_forward_archived_task | G12-089 | carry_archived_task | 1 | action_tasks, task_reminders | NOT_CLOSED |
| cleanup_expired_expense_breakdowns | G12-100 | reminder_worker | 1 | expense_breakdowns | NOT_CLOSED |
| complete_task | G12-093 | mark_task_done | 1 | action_tasks, task_reminders | NOT_CLOSED |
| delete_expense_breakdown | G12-091 | delete_saved_expense_analysis | 1 | expense_breakdowns | NOT_CLOSED |
| delete_progress | G12-002 | cmd_cancel | 1 | diagnostic_progress | NOT_CLOSED |
| finalize_diagnostic | G12-013 | p_stability | 1 | diagnostic_progress, user_answers, financial_snapshots, action_tasks, task_reminders, action_plan_revisions, plan_diagnostic_links | NOT_CLOSED |
| get_archived_open_tasks | G12-114 | show_archived_plan_tasks | 1 | action_tasks | NOT_CLOSED |
| get_due_reminders | G12-101 | reminder_worker | 1 | user_reminders | NOT_CLOSED |
| get_due_task_reminders | G12-102 | reminder_worker | 1 | task_reminders, action_tasks, user_reminders | NOT_CLOSED |
| get_expense_breakdown | G12-138 | view_expense_analysis | 1 | expense_breakdowns | NOT_CLOSED |
| get_financial_snapshots | G12-003, G12-014, G12-120 | cmd_financial_history, p_stability, show_progress | 3 | financial_snapshots | NOT_CLOSED |
| get_plan_adherence | G12-121 | show_progress | 1 | action_tasks | NOT_CLOSED |
| get_plan_calendar | G12-094, G12-116 | mark_task_done, show_plan_calendar | 2 | action_tasks | NOT_CLOSED |
| get_plan_history | G12-119 | show_plan_history | 1 | action_tasks, action_plan_revisions, plan_diagnostic_links | NOT_CLOSED |
| get_progress | G12-018 | start_diag | 1 | diagnostic_progress | NOT_CLOSED |
| get_reminder_settings | G12-108 | reminders | 2 | user_reminders | NOT_CLOSED |
| get_repeatedly_rescheduled_tasks | G12-122 | show_progress | 1 | action_tasks, task_schedule_events | NOT_CLOSED |
| get_task_schedule_history | G12-124 | show_task_schedule_history | 1 | action_tasks, task_schedule_events | NOT_CLOSED |
| get_user | G12-005, G12-081, G12-130 | cmd_last_result, ask_ai, successful_payment | 3 | user_answers | NOT_CLOSED |
| is_reminder_due | G12-105 | reminder_worker | 1 | user_reminders | NOT_CLOSED |
| is_task_reminder_due | G12-106 | reminder_worker | 1 | task_reminders, action_tasks, user_reminders | NOT_CLOSED |
| list_tasks | G12-007, G12-115 | cmd_last_result, show_plan | 2 | action_tasks | NOT_CLOSED |
| rebalance_overdue_tasks | G12-095, G12-117 | mark_task_done, show_plan_calendar | 2 | — | NOT_CLOSED |
| reschedule_task | G12-113 | reschedule_plan_task | 1 | action_tasks, task_schedule_events, task_reminders | NOT_CLOSED |
| save_expense_breakdown | G12-092 | finish_expense_analysis | 1 | expense_breakdowns | NOT_CLOSED |
| save_progress | G12-016 | persist_progress | 1 | diagnostic_progress | NOT_CLOSED |
| set_reminder_daily_time | G12-109 | reminders | 1 | user_reminders | NOT_CLOSED |
| set_reminder_interval_hours | G12-110 | reminders | 1 | user_reminders, task_reminders, action_tasks | NOT_CLOSED |
| set_reminder_timezone | G12-111 | reminders | 1 | user_reminders | NOT_CLOSED |
| set_reminders | G12-107, G12-112 | reminder_worker, reminders | 5 | user_reminders | NOT_CLOSED |
| task_progress | G12-096, G12-123 | mark_task_done, show_progress | 2 | action_tasks | NOT_CLOSED |

### PAYMENT — 38 unique API groups

| API | G54 row IDs | Callers | Calls | Tables | Status |
|---|---|---|---:|---|---|
| activate_subscription | G12-126 | successful_payment | 1 | payment_user_locks, payments, payment_intents, subscriptions, telegram_subscription_chains | NOT_CLOSED |
| claim_chain_cancel_confirmation | G12-038 | admin_confirm_chain_cancellation | 1 | subscription_cancel_confirmations | NOT_CLOSED |
| claim_payment_intent_for_checkout | G12-135 | validate_pre_checkout | 1 | payment_user_locks, payment_intents, subscriptions | NOT_CLOSED |
| claim_payment_recovery_confirmation | G12-042, G12-047 | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | 2 | payment_recovery_confirmations | NOT_CLOSED |
| create_payment_intent | G12-020 | _buy | 1 | payment_user_locks, payment_intents | NOT_CLOSED |
| finish_chain_cancel_confirmation | G12-039, G12-065 | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | 4 | subscription_cancel_confirmations | NOT_CLOSED |
| get_payment_by_charge_id | G12-031, G12-043, G12-061, G12-070 | _scan_unrecorded_paid_invoices, admin_confirm_payment_recovery, admin_prepare_payment_recovery, admin_refund | 5 | payments, subscriptions | NOT_CLOSED |
| get_payment_intent | G12-030, G12-032, G12-128, G12-136 | _scan_multiple_paid_invoice_payloads, _scan_unrecorded_paid_invoices, successful_payment, validate_pre_checkout | 4 | payment_intents | NOT_CLOSED |
| get_subscription | G12-015, G12-021, G12-028, G12-080, G12-086, G12-097, G12-103 | p_stability, _buy, _require_paid_followup, ask_ai, cancel_subscription, plans, reminder_worker | 8 | subscriptions | NOT_CLOSED |
| get_subscription_for_cancellation | G12-010, G12-022, G12-087 | confirm_delete_me, _buy, cancel_subscription | 3 | subscriptions | NOT_CLOSED |
| get_telegram_payment_event | G12-044, G12-052, G12-062 | admin_confirm_payment_recovery, admin_payment_event_review, admin_prepare_payment_recovery | 3 | telegram_payment_events | NOT_CLOSED |
| get_telegram_payment_event_status | G12-129 | successful_payment | 1 | telegram_payment_events | NOT_CLOSED |
| get_telegram_subscription_chain | G12-040, G12-059, G12-066 | admin_confirm_chain_cancellation, admin_prepare_chain_cancellation, admin_reconcile_chain_cancellation | 3 | telegram_subscription_chains | NOT_CLOSED |
| has_unresolved_payment_activity | G12-024 | _buy | 1 | confirmed_payment_reviews, telegram_payment_events, payments | NOT_CLOSED |
| init_commercial_db | G12-139 | main | 1 | task_reminders, action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments, ai_usage | NOT_CLOSED |
| list_chain_cancel_confirmations | G12-035, G12-067 | admin_chain_cancel_pending, admin_reconcile_chain_cancellation | 2 | subscription_cancel_confirmations | NOT_CLOSED |
| list_confirmed_payment_reviews | G12-057 | admin_payment_review | 1 | confirmed_payment_reviews | NOT_CLOSED |
| list_payment_recovery_confirmations | G12-056 | admin_payment_recovery_pending | 1 | payment_recovery_confirmations | NOT_CLOSED |
| list_pending_telegram_payment_events | G12-055 | admin_payment_events | 1 | telegram_payment_events | NOT_CLOSED |
| list_telegram_subscription_chains | G12-075 | admin_subscription_chains | 1 | telegram_subscription_chains | NOT_CLOSED |
| mark_payment_intent_failed | G12-025 | _buy | 1 | payment_intents | NOT_CLOSED |
| mark_payment_refund_pending | G12-071 | admin_refund | 1 | payments, payment_user_locks | NOT_CLOSED |
| mark_payment_refunded | G12-072 | admin_refund | 3 | payments, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, subscriptions, telegram_subscription_chains | NOT_CLOSED |
| mark_subscription_cancelled | G12-011, G12-073, G12-088 | confirm_delete_me, admin_refund, cancel_subscription | 3 | payment_user_locks, telegram_subscription_chains, subscriptions | NOT_CLOSED |
| mark_telegram_payment_event_processed | G12-131 | successful_payment | 1 | telegram_payment_events | NOT_CLOSED |
| mark_telegram_payment_event_review | G12-053, G12-132 | admin_payment_event_review, successful_payment | 4 | telegram_payment_events | NOT_CLOSED |
| mark_telegram_subscription_chain_cancelled | G12-041, G12-068 | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | 2 | subscriptions, telegram_subscription_chains | NOT_CLOSED |
| prepare_chain_cancel_confirmation | G12-060 | admin_prepare_chain_cancellation | 1 | telegram_subscription_chains, subscription_cancel_confirmations | NOT_CLOSED |
| prepare_payment_recovery_confirmation | G12-063 | admin_prepare_payment_recovery | 1 | payments, subscriptions, telegram_subscription_chains, payment_recovery_confirmations, confirmed_payment_reviews | NOT_CLOSED |
| prepare_payment_renewal_recovery_confirmation | G12-064 | admin_prepare_payment_renewal_recovery | 1 | payment_recovery_confirmations, confirmed_payment_reviews | NOT_CLOSED |
| reconcile_payment_event_as_processed | G12-069 | admin_reconcile_payment_event | 1 | telegram_payment_events, payment_user_locks, payments, subscriptions, telegram_subscription_chains, confirmed_payment_reviews | NOT_CLOSED |
| record_confirmed_payment_for_review | G12-054, G12-133 | admin_payment_event_review, successful_payment | 3 | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments | NOT_CLOSED |
| record_orphan_star_payment_for_refund | G12-074 | admin_refund | 1 | payment_user_locks, payments | NOT_CLOSED |
| record_telegram_payment_event | G12-134 | successful_payment | 1 | telegram_payment_events | NOT_CLOSED |
| recover_confirmed_first_payment | G12-045 | admin_confirm_payment_recovery | 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, payments, payment_intents, confirmed_payment_reviews, telegram_payment_events | NOT_CLOSED |
| recover_confirmed_renewal_payment | G12-048 | admin_confirm_payment_renewal_recovery | 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events | NOT_CLOSED |
| release_payment_recovery_confirmation | G12-046, G12-049 | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | 2 | payment_recovery_confirmations, confirmed_payment_reviews | NOT_CLOSED |
| sync_subscription_auto_renew | G12-125 | subscription_updated | 1 | payment_user_locks, subscriptions, payments, telegram_subscription_chains | NOT_CLOSED |

### MIXED — 8 unique API groups

| API | G54 row IDs | Callers | Calls | Tables | Status |
|---|---|---|---:|---|---|
| begin_ai_request | G12-079 | ask_ai | 1 | ai_usage, ai_requests | NOT_CLOSED |
| claim_ai_request_reconciliation | G12-036 | admin_confirm_ai_request_review | 1 | ai_request_reconciliation_confirmations | NOT_CLOSED |
| delete_account_data | G12-009 | confirm_delete_me | 1 | ai_request_reconciliation_confirmations, ai_requests, subscriptions | NOT_CLOSED |
| list_pending_ai_requests | G12-034 | admin_ai_requests_pending | 1 | ai_requests | NOT_CLOSED |
| prepare_ai_request_reconciliation | G12-058 | admin_prepare_ai_request_review | 1 | ai_requests, ai_request_reconciliation_confirmations | NOT_CLOSED |
| reconcile_ai_request | G12-037 | admin_confirm_ai_request_review | 1 | ai_request_reconciliation_confirmations, ai_requests, ai_usage | NOT_CLOSED |
| revoke_privacy_consent | G12-012 | confirm_privacy_revoke | 1 | ai_request_reconciliation_confirmations, ai_requests | NOT_CLOSED |
| settle_ai_request_by_id | G12-084 | ask_ai | 1 | — | NOT_CLOSED |

### OPERATIONAL — 3 unique API groups

| API | G54 row IDs | Callers | Calls | Tables | Status |
|---|---|---|---:|---|---|
| get_operational_queue_summary | G12-050 | admin_ops_status | 1 | — | NOT_CLOSED |
| init_db | G12-140 | main | 1 | — | NOT_CLOSED |
| utc_now | G12-051, G12-085, G12-090, G12-118 | admin_ops_status, ask_ai, carry_archived_task, show_plan_calendar | 4 | — | NOT_CLOSED |

## 5. Operational/Clock classification

The OPERATIONAL rows are not all database repository work:

| API | G54 row IDs | Calls | Target port/owner | Closure rule |
|---|---|---:|---|---|
| get_operational_queue_summary | G12-050 | 1 | OperationalReadModel | Read-only cross-context aggregate; PAY1/AI1 data access must be bounded and non-mutating |
| utc_now | G12-051, G12-085, G12-090, G12-118 | 4 | Clock | Pure time dependency; inject deterministic clock where needed; no DB migration requirement |
| init_db | G12-140 | 1 | S0 MigrationRunner + StartupReadinessCoordinator | Remove schema mutation from ordinary runtime startup; readiness must be read-only |

This classification does not exclude these rows from inventory. It identifies the correct target responsibility so the zero-legacy-call gate does not incorrectly demand a database adapter for a pure clock helper.

## 6. API-level closure rules

An API group is CLOSED only after every row and every call under that API has evidence:

1. All listed G54 row IDs are mapped to exact updated callsites.
2. All callers use the approved repository/coordinator/port; no legacy storage call remains.
3. The correct immutable context is captured once and propagated unchanged.
4. Every query/join/UPSERT/delete uses exact ownership predicates.
5. The transaction and lock domain match the bounded context.
6. External side effects have idempotency, UNKNOWN/reconciliation and final delivery fencing where applicable.
7. Authorized tests prove the behavior on required backends.
8. G54 is regenerated against current source hashes and no new callsites are missing.

A pure Protocol or API method does not close an API group. If an API has three callers, all three callers must be proven.

## 7. Priority interpretation

- CONSENT_EVIDENCE API groups require C1 evidence semantics and D-03.
- PRODUCT API groups require OPS1-F context fencing plus P1/P2 ownership and delivery criteria.
- PAYMENT API groups require separate PaymentContext, payment lock, exact charge/chain evidence and D-01/D-04/D-09/D-10.
- MIXED API groups remain quarantined until split across AI1, OPS1-C and PAY1 boundaries.
- OPERATIONAL groups require explicit S0/readiness or Clock/read-model ownership.

## 8. Current state and permission boundaries

- Source freeze and API worksheet are static only.
- No application source files were changed.
- No adapters, migrations, tests, compile, Actions, DB connections or runtime checks were executed.
- G34 and D-01–D-10 remain OPEN.
- Production, Neon, Infrlo, Telegram/provider, deployment and PR workflow remain untouched.
- No caller status was upgraded.

**Result:** 140 source rows and 156 calls are mapped across 90 API groups. **CLOSED: 0. Release: NO-GO.**

## 9. Next safe package

G99 may perform a static API contract gap analysis over the 90 unique API groups, identifying which target Protocol methods already exist, which are partial, and which are missing, while preserving the distinction between pure contract presence and concrete adapter/caller evidence.
