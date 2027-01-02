# G96 — caller inventory to migration acceptance traceability

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC TRACEABILITY / NOT CLOSED  
**Источники:** G54 caller context propagation manifest; G81 reconciled caller inventory; G90 caller-to-contract traceability; G94 acceptance matrix; G95 dependency graph validation.

## 1. Назначение и границы

G96 связывает каждую строку исходного G54 caller manifest с acceptance gates из G94. Цель — не допустить, чтобы общая готовность bounded context ошибочно считалась доказательством миграции каждого caller.

G54 содержит 140 caller/API rows и 156 direct calls. В G96 сохранены все исходные row IDs, API names, callers, call counts и classification. Статус каждой строки сохраняется из source manifest; ни одна строка не закрыта этим документом.

Проверка статическая. Runtime-код, схемы, БД, тесты, compile, GitHub Actions, Neon, Infrlo, Telegram, provider, production, deployment и PR workflow не запускались/не менялись.

## 2. Source manifest reconciliation

| Classification | Rows | Direct calls | G96 target |
|---|---:|---:|---|
| CONSENT_EVIDENCE | 18 | 19 | C1 ConsentRepository / ConsentGenerationCoordinator |
| PRODUCT | 43 | 49 | P1/P2 repositories + OPS1-F fence |
| PAYMENT | 65 | 74 | PAY1 PaymentRepository / PaymentCoordinator |
| MIXED | 8 | 8 | quarantine until split into AI1/OPS1-C/payment boundaries |
| OPERATIONAL | 6 | 6 | S0 readiness, OperationalReadModel or Clock port |
| **Total** | **140** | **156** | **No row is closed** |

Source G54 blob SHA: a3d3d098596e01ec71d072239bd4268b3213db2f.

## 3. Row-level acceptance mapping

Gate IDs refer to G94. A range such as C1-01…C1-05 means every criterion in that range applies unless a row-specific review explicitly narrows it. Additional gates are included when the row name/caller/table inventory indicates a reminder, AI or lifecycle-close concern. This mapping is a review aid, not a substitute for checking exact call semantics.

| G54 row | Class | Storage API | Caller | Calls | Required acceptance gates | Source status |
|---|---|---|---|---:|---|---|
| G12-001 | CONSENT_EVIDENCE | accept_privacy_consent | cmd_accept_privacy | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-002 | PRODUCT | delete_progress | cmd_cancel | 1 | OF-01…OF-03; P1-01…P1-05; OC-01…OC-06 | NOT_CLOSED |
| G12-003 | PRODUCT | get_financial_snapshots | cmd_financial_history | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-004 | CONSENT_EVIDENCE | has_privacy_consent | cmd_financial_history | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-005 | PRODUCT | get_user | cmd_last_result | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-006 | CONSENT_EVIDENCE | has_privacy_consent | cmd_last_result | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-007 | PRODUCT | list_tasks | cmd_last_result | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-008 | CONSENT_EVIDENCE | has_privacy_consent | cmd_start | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-009 | MIXED | delete_account_data | confirm_delete_me | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06; OC-01…OC-06 | NOT_CLOSED |
| G12-010 | PAYMENT | get_subscription_for_cancellation | confirm_delete_me | 1 | PAY-01…PAY-05; A-06; OC-01…OC-06 | NOT_CLOSED |
| G12-011 | PAYMENT | mark_subscription_cancelled | confirm_delete_me | 1 | PAY-01…PAY-05; A-06; OC-01…OC-06 | NOT_CLOSED |
| G12-012 | MIXED | revoke_privacy_consent | confirm_privacy_revoke | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06; OC-01…OC-06 | NOT_CLOSED |
| G12-013 | PRODUCT | finalize_diagnostic | p_stability | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-014 | PRODUCT | get_financial_snapshots | p_stability | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-015 | PAYMENT | get_subscription | p_stability | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-016 | PRODUCT | save_progress | persist_progress | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-017 | CONSENT_EVIDENCE | has_privacy_consent | require_current_privacy_consent | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-018 | PRODUCT | get_progress | start_diag | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-019 | CONSENT_EVIDENCE | has_privacy_consent | start_diag | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-020 | PAYMENT | create_payment_intent | _buy | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-021 | PAYMENT | get_subscription | _buy | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-022 | PAYMENT | get_subscription_for_cancellation | _buy | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-023 | CONSENT_EVIDENCE | has_accepted_terms | _buy | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-024 | PAYMENT | has_unresolved_payment_activity | _buy | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-025 | PAYMENT | mark_payment_intent_failed | _buy | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-026 | CONSENT_EVIDENCE | has_privacy_consent | _require_debt_plan_access | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-027 | CONSENT_EVIDENCE | has_privacy_consent | _require_expense_privacy_consent | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-028 | PAYMENT | get_subscription | _require_paid_followup | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-029 | CONSENT_EVIDENCE | has_privacy_consent | _require_savings_plan_access | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-030 | PAYMENT | get_payment_intent | _scan_multiple_paid_invoice_payloads | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-031 | PAYMENT | get_payment_by_charge_id | _scan_unrecorded_paid_invoices | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-032 | PAYMENT | get_payment_intent | _scan_unrecorded_paid_invoices | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-033 | CONSENT_EVIDENCE | accept_terms | accept_terms_callback | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-034 | MIXED | list_pending_ai_requests | admin_ai_requests_pending | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06 | NOT_CLOSED |
| G12-035 | PAYMENT | list_chain_cancel_confirmations | admin_chain_cancel_pending | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-036 | MIXED | claim_ai_request_reconciliation | admin_confirm_ai_request_review | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06 | NOT_CLOSED |
| G12-037 | MIXED | reconcile_ai_request | admin_confirm_ai_request_review | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06 | NOT_CLOSED |
| G12-038 | PAYMENT | claim_chain_cancel_confirmation | admin_confirm_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-039 | PAYMENT | finish_chain_cancel_confirmation | admin_confirm_chain_cancellation | 3 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-040 | PAYMENT | get_telegram_subscription_chain | admin_confirm_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-041 | PAYMENT | mark_telegram_subscription_chain_cancelled | admin_confirm_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-042 | PAYMENT | claim_payment_recovery_confirmation | admin_confirm_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-043 | PAYMENT | get_payment_by_charge_id | admin_confirm_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-044 | PAYMENT | get_telegram_payment_event | admin_confirm_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-045 | PAYMENT | recover_confirmed_first_payment | admin_confirm_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-046 | PAYMENT | release_payment_recovery_confirmation | admin_confirm_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-047 | PAYMENT | claim_payment_recovery_confirmation | admin_confirm_payment_renewal_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-048 | PAYMENT | recover_confirmed_renewal_payment | admin_confirm_payment_renewal_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-049 | PAYMENT | release_payment_recovery_confirmation | admin_confirm_payment_renewal_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-050 | OPERATIONAL | get_operational_queue_summary | admin_ops_status | 1 | S0-01…S0-05 for init_db; A-04/A-09 for readiness/startup; Clock port for utc_now | NOT_CLOSED |
| G12-051 | OPERATIONAL | utc_now | admin_ops_status | 1 | S0-01…S0-05 for init_db; A-04/A-09 for readiness/startup; Clock port for utc_now | NOT_CLOSED |
| G12-052 | PAYMENT | get_telegram_payment_event | admin_payment_event_review | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-053 | PAYMENT | mark_telegram_payment_event_review | admin_payment_event_review | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-054 | PAYMENT | record_confirmed_payment_for_review | admin_payment_event_review | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-055 | PAYMENT | list_pending_telegram_payment_events | admin_payment_events | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-056 | PAYMENT | list_payment_recovery_confirmations | admin_payment_recovery_pending | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-057 | PAYMENT | list_confirmed_payment_reviews | admin_payment_review | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-058 | MIXED | prepare_ai_request_reconciliation | admin_prepare_ai_request_review | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06 | NOT_CLOSED |
| G12-059 | PAYMENT | get_telegram_subscription_chain | admin_prepare_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-060 | PAYMENT | prepare_chain_cancel_confirmation | admin_prepare_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-061 | PAYMENT | get_payment_by_charge_id | admin_prepare_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-062 | PAYMENT | get_telegram_payment_event | admin_prepare_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-063 | PAYMENT | prepare_payment_recovery_confirmation | admin_prepare_payment_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-064 | PAYMENT | prepare_payment_renewal_recovery_confirmation | admin_prepare_payment_renewal_recovery | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-065 | PAYMENT | finish_chain_cancel_confirmation | admin_reconcile_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-066 | PAYMENT | get_telegram_subscription_chain | admin_reconcile_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-067 | PAYMENT | list_chain_cancel_confirmations | admin_reconcile_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-068 | PAYMENT | mark_telegram_subscription_chain_cancelled | admin_reconcile_chain_cancellation | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-069 | PAYMENT | reconcile_payment_event_as_processed | admin_reconcile_payment_event | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-070 | PAYMENT | get_payment_by_charge_id | admin_refund | 2 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-071 | PAYMENT | mark_payment_refund_pending | admin_refund | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-072 | PAYMENT | mark_payment_refunded | admin_refund | 3 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-073 | PAYMENT | mark_subscription_cancelled | admin_refund | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-074 | PAYMENT | record_orphan_star_payment_for_refund | admin_refund | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-075 | PAYMENT | list_telegram_subscription_chains | admin_subscription_chains | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-076 | CONSENT_EVIDENCE | has_privacy_consent | ai_consent | 1 | C1-01…C1-05; A-06; D-03; AI-01…AI-06 | NOT_CLOSED |
| G12-077 | CONSENT_EVIDENCE | set_ai_consent | ai_consent | 1 | C1-01…C1-05; A-06; D-03; AI-01…AI-06 | NOT_CLOSED |
| G12-078 | CONSENT_EVIDENCE | revoke_ai_consent | ai_revoke | 1 | C1-01…C1-05; A-06; D-03; AI-01…AI-06; OC-01…OC-06 | NOT_CLOSED |
| G12-079 | MIXED | begin_ai_request | ask_ai | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06 | NOT_CLOSED |
| G12-080 | PAYMENT | get_subscription | ask_ai | 1 | PAY-01…PAY-05; A-06; AI-01…AI-06 | NOT_CLOSED |
| G12-081 | PRODUCT | get_user | ask_ai | 1 | OF-01…OF-03; P1-01…P1-05; AI-01…AI-06 | NOT_CLOSED |
| G12-082 | CONSENT_EVIDENCE | has_ai_consent | ask_ai | 1 | C1-01…C1-05; A-06; D-03; AI-01…AI-06 | NOT_CLOSED |
| G12-083 | CONSENT_EVIDENCE | has_privacy_consent | ask_ai | 1 | C1-01…C1-05; A-06; D-03; AI-01…AI-06 | NOT_CLOSED |
| G12-084 | MIXED | settle_ai_request_by_id | ask_ai | 1 | OF-01…OF-05; AI-01…AI-06; OC-01…OC-06; payment boundary where applicable; AI-01…AI-06 | NOT_CLOSED |
| G12-085 | OPERATIONAL | utc_now | ask_ai | 1 | S0-01…S0-05 for init_db; A-04/A-09 for readiness/startup; Clock port for utc_now; AI-01…AI-06 | NOT_CLOSED |
| G12-086 | PAYMENT | get_subscription | cancel_subscription | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-087 | PAYMENT | get_subscription_for_cancellation | cancel_subscription | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-088 | PAYMENT | mark_subscription_cancelled | cancel_subscription | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-089 | PRODUCT | carry_forward_archived_task | carry_archived_task | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-090 | OPERATIONAL | utc_now | carry_archived_task | 1 | S0-01…S0-05 for init_db; A-04/A-09 for readiness/startup; Clock port for utc_now | NOT_CLOSED |
| G12-091 | PRODUCT | delete_expense_breakdown | delete_saved_expense_analysis | 1 | OF-01…OF-03; P1-01…P1-05; OC-01…OC-06 | NOT_CLOSED |
| G12-092 | PRODUCT | save_expense_breakdown | finish_expense_analysis | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-093 | PRODUCT | complete_task | mark_task_done | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-094 | PRODUCT | get_plan_calendar | mark_task_done | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-095 | PRODUCT | rebalance_overdue_tasks | mark_task_done | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-096 | PRODUCT | task_progress | mark_task_done | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-097 | PAYMENT | get_subscription | plans | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-098 | PRODUCT | advance_reminder | reminder_worker | 2 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-099 | PRODUCT | advance_task_reminder | reminder_worker | 2 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-100 | PRODUCT | cleanup_expired_expense_breakdowns | reminder_worker | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-101 | PRODUCT | get_due_reminders | reminder_worker | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-102 | PRODUCT | get_due_task_reminders | reminder_worker | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-103 | PAYMENT | get_subscription | reminder_worker | 2 | PAY-01…PAY-05; A-06; P2-01…P2-05 | NOT_CLOSED |
| G12-104 | CONSENT_EVIDENCE | has_privacy_consent | reminder_worker | 2 | C1-01…C1-05; A-06; D-03; P2-01…P2-05 | NOT_CLOSED |
| G12-105 | PRODUCT | is_reminder_due | reminder_worker | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-106 | PRODUCT | is_task_reminder_due | reminder_worker | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-107 | PRODUCT | set_reminders | reminder_worker | 4 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-108 | PRODUCT | get_reminder_settings | reminders | 2 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-109 | PRODUCT | set_reminder_daily_time | reminders | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-110 | PRODUCT | set_reminder_interval_hours | reminders | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-111 | PRODUCT | set_reminder_timezone | reminders | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-112 | PRODUCT | set_reminders | reminders | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-113 | PRODUCT | reschedule_task | reschedule_plan_task | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-114 | PRODUCT | get_archived_open_tasks | show_archived_plan_tasks | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-115 | PRODUCT | list_tasks | show_plan | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-116 | PRODUCT | get_plan_calendar | show_plan_calendar | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-117 | PRODUCT | rebalance_overdue_tasks | show_plan_calendar | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-118 | OPERATIONAL | utc_now | show_plan_calendar | 1 | S0-01…S0-05 for init_db; A-04/A-09 for readiness/startup; Clock port for utc_now | NOT_CLOSED |
| G12-119 | PRODUCT | get_plan_history | show_plan_history | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-120 | PRODUCT | get_financial_snapshots | show_progress | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-121 | PRODUCT | get_plan_adherence | show_progress | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-122 | PRODUCT | get_repeatedly_rescheduled_tasks | show_progress | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-123 | PRODUCT | task_progress | show_progress | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-124 | PRODUCT | get_task_schedule_history | show_task_schedule_history | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-125 | PAYMENT | sync_subscription_auto_renew | subscription_updated | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-126 | PAYMENT | activate_subscription | successful_payment | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-127 | PRODUCT | add_plan_tasks | successful_payment | 1 | OF-01…OF-03; P1-01…P1-05; P2-01…P2-05 | NOT_CLOSED |
| G12-128 | PAYMENT | get_payment_intent | successful_payment | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-129 | PAYMENT | get_telegram_payment_event_status | successful_payment | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-130 | PRODUCT | get_user | successful_payment | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-131 | PAYMENT | mark_telegram_payment_event_processed | successful_payment | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-132 | PAYMENT | mark_telegram_payment_event_review | successful_payment | 3 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-133 | PAYMENT | record_confirmed_payment_for_review | successful_payment | 2 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-134 | PAYMENT | record_telegram_payment_event | successful_payment | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-135 | PAYMENT | claim_payment_intent_for_checkout | validate_pre_checkout | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-136 | PAYMENT | get_payment_intent | validate_pre_checkout | 1 | PAY-01…PAY-05; A-06 | NOT_CLOSED |
| G12-137 | CONSENT_EVIDENCE | has_accepted_terms | validate_pre_checkout | 1 | C1-01…C1-05; A-06; D-03 | NOT_CLOSED |
| G12-138 | PRODUCT | get_expense_breakdown | view_expense_analysis | 1 | OF-01…OF-03; P1-01…P1-05 | NOT_CLOSED |
| G12-139 | PAYMENT | init_commercial_db | main | 1 | PAY-01…PAY-05; A-06; P2-01…P2-05; AI-01…AI-06 | NOT_CLOSED |
| G12-140 | OPERATIONAL | init_db | main | 1 | S0-01…S0-05 for init_db; A-04/A-09 for readiness/startup; Clock port for utc_now | NOT_CLOSED |

## 4. Rules for closing a caller row

A row can be marked CLOSED only when all applicable evidence is attached to the exact reviewed source revision:

1. **Caller proof:** exact source function and callsite now invoke the approved repository/coordinator/port; no hidden direct storage call remains.
2. **Context capture:** immutable context captured at the correct scenario entry. PRODUCT uses one UserDataContext; PAYMENT uses PaymentContext and no generation_id; CONSENT_EVIDENCE uses approved policy-versioned evidence semantics; MIXED is split before writes.
3. **Propagation:** the same context reaches every read/write/join/UPSERT/delete and any data-bearing response. No re-derivation from user_id inside repositories.
4. **Transaction:** correct composed UoW, shared lifecycle/payment lock, canonical lock order, exact CAS/rowcount and rollback behavior.
5. **Side-effect fence:** reminders/AI/Telegram actions have the required pre-side-effect and final delivery authorization; external UNKNOWN is reconciled, not blindly retried.
6. **Tests and evidence:** authorized unit/contract/integration/fault tests prove the row's behavior on the required backend(s). Static interface existence is not caller closure.
7. **Inventory freshness:** G54 source hashes and row inventory are refreshed after any source change; newly introduced calls reopen the zero-legacy-call gate.

## 5. Classification-specific closure rules

### CONSENT_EVIDENCE — 18 rows / 19 calls
- Must use immutable evidence and policy version, not mutable projection as sole proof.
- Primary privacy, terms and AI consent remain distinct.
- D-03 must determine generation binding and re-consent semantics.
- Missing evidence never becomes implied consent.
- has_ai_consent is included in this class and must be routed through the approved consent evidence contract.

### PRODUCT — 43 rows / 49 calls
- Every product row requires immutable UserDataContext and the OPS1-F shared lifecycle fence.
- All ownership predicates and joins must include user_id + generation_id.
- P1 handles profile, diagnostic, plans, tasks, snapshots, history and expenses; P2 handles reminder settings/occurrences/delivery.
- Existing user_id-only APIs remain open until each caller is migrated and proven.
- No legacy mapping by timestamp alone.

### PAYMENT — 65 rows / 74 calls
- PaymentContext remains separate from product generation by default.
- Exact user/charge/payload/currency/amount/chain identity must be preserved.
- Telegram API calls remain outside DB transactions; local state updates use payment lock and durable operation evidence.
- Payment event inbox, entitlement, refund, cancellation and recovery retain distinct reconciliation semantics.
- No caller is closed by the existence of pure PaymentRepository Protocol alone.

### MIXED — 8 rows / 8 calls
- All rows remain quarantined until ownership is split.
- begin_ai_request and settlement/reconciliation require AI1 accounting, external-operation and generation/consent fence contracts.
- revoke_privacy_consent and delete_account_data require OPS1-C orchestration over C1/P1/AI1 and the approved PAY1 retention boundary.
- AI quota must not be conflated with global provider spend.
- No direct migration of a mixed API as one repository method.

### OPERATIONAL — 6 rows / 6 calls
- init_db belongs to S0 migration/readiness extraction; runtime startup must not perform DDL or data migration.
- get_operational_queue_summary is an operational read model across bounded contexts and must not become an unrestricted write UoW.
- utc_now is a Clock port/pure operational dependency, not a database repository; it still remains in inventory for caller accounting but should not create a DB migration requirement.

## 6. Aggregate closure gates

The zero-legacy-call gate is satisfied only when:

- G54 rows: 140/140 have exact CLOSED evidence references;
- direct calls: 156/156 are routed through approved context-aware contracts or explicitly excluded by owner-approved classification;
- PRODUCT: zero direct app calls to user_id-only product storage APIs;
- CONSENT_EVIDENCE: zero consent mutations bypassing immutable evidence lifecycle;
- PAYMENT: zero accidental product-generation ownership; exact payment identity and lock proof retained;
- MIXED: zero unreviewed mixed APIs; AI quota/global spend/external/lifecycle journals separated;
- OPERATIONAL: startup/readiness and operational helpers have explicit scope.

Current source status remains NOT_CLOSED for all rows, with entry context and immutable propagation UNVERIFIED and side-effect/delivery fence REVIEW_REQUIRED. G96 does not upgrade any evidence status.

## 7. Current blockers and authorization

- G34 and D-01–D-10 remain OPEN.
- Concrete adapters/coordinators and caller migrations are not established by this static trace.
- No test/compile/Actions/DB/runtime evidence was run.
- Existing production, Neon, Infrlo, Telegram/provider, deployment and PR workflow restrictions remain unchanged.
- No owner approval is inferred from continued documentation work.

**Result: traceability mapping completed; caller closure: 0 proven by G96; release: NO-GO.**

## 8. Next safe package

G97 may produce a focused static implementation backlog ordered by caller-criticality and shared dependencies, separating code work that is purely additive from work blocked by G34/D-01–D-10. No application code or database changes will be made without the required explicit permission.
