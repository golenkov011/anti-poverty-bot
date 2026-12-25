# G99 — static API contract gap analysis across 90 caller groups

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC CONTRACT INVENTORY / NO RUNTIME PROOF  
**Источники:** G54 caller context manifest; G90 caller-to-contract traceability matrix including its has_ai_consent correction; G96 row-level acceptance mapping; G98 source freeze.

## 1. Purpose and scope

G99 reconciles all unique API groups in G54 with the contract-existence statuses documented in G90. It corrects the initial G90 table count by applying its explicit section 10 correction for has_ai_consent.

This is a static inventory. CONTRACT_EXISTS means only that a pure Protocol method was identified; it does not prove a concrete adapter, migrated caller, DB behavior, context propagation or runtime readiness.

No application source, DB, migration, tests, compile, GitHub Actions, production, Neon, Infrlo, Telegram/provider or PR workflow was changed or executed.

## 2. Reconciled totals

| Status | API groups | Meaning |
|---|---:|---|
| MISSING | 55 | Target pure contract/method absent |
| PARTIAL_CONTRACT | 8 | Some primitives exist; full use-case/coordinator contract incomplete |
| CONTRACT_EXISTS | 27 | Pure Protocol method exists; concrete adapter/caller/runtime proof absent |
| **Total** | **90** | **All caller rows remain open** |

G54 source totals remain 140 rows / 156 direct calls. Unique API groups: 90. The has_ai_consent entry is counted exactly once as CONSENT_EVIDENCE / MISSING, consistent with G90 section 10.

## 3. Status by bounded context

| Classification | Missing | Partial | Contract exists | Total |
|---|---:|---:|---:|---:|
| CONSENT_EVIDENCE | 7 | 0 | 0 | 7 |
| PRODUCT | 0 | 7 | 27 | 34 |
| PAYMENT | 38 | 0 | 0 | 38 |
| MIXED | 8 | 0 | 0 | 8 |
| OPERATIONAL | 2 | 1 | 0 | 3 |
| **Total** | **55** | **8** | **27** | **90** |

## 4. Full API gap register

Every API group is listed with its original G54 row IDs, callers and direct call count. No API is considered closed by this classification.

### MISSING — 55 API groups

| Class | API | G54 rows | Calls | Callers |
|---|---|---|---:|---|
| CONSENT_EVIDENCE | accept_privacy_consent | G12-001 | 1 | cmd_accept_privacy |
| CONSENT_EVIDENCE | accept_terms | G12-033 | 1 | accept_terms_callback |
| CONSENT_EVIDENCE | has_accepted_terms | G12-023, G12-137 | 2 | _buy, validate_pre_checkout |
| CONSENT_EVIDENCE | has_ai_consent | G12-082 | 1 | ask_ai |
| CONSENT_EVIDENCE | has_privacy_consent | G12-004, G12-006, G12-008, G12-017, G12-019, G12-026, G12-027, G12-029, G12-076, G12-083, G12-104 | 12 | cmd_financial_history, cmd_last_result, cmd_start, require_current_privacy_consent, start_diag, _require_debt_plan_access, _require_expense_privacy_consent, _require_savings_plan_access, ai_consent, ask_ai, reminder_worker |
| CONSENT_EVIDENCE | revoke_ai_consent | G12-078 | 1 | ai_revoke |
| CONSENT_EVIDENCE | set_ai_consent | G12-077 | 1 | ai_consent |
| MIXED | begin_ai_request | G12-079 | 1 | ask_ai |
| MIXED | claim_ai_request_reconciliation | G12-036 | 1 | admin_confirm_ai_request_review |
| MIXED | delete_account_data | G12-009 | 1 | confirm_delete_me |
| MIXED | list_pending_ai_requests | G12-034 | 1 | admin_ai_requests_pending |
| MIXED | prepare_ai_request_reconciliation | G12-058 | 1 | admin_prepare_ai_request_review |
| MIXED | reconcile_ai_request | G12-037 | 1 | admin_confirm_ai_request_review |
| MIXED | revoke_privacy_consent | G12-012 | 1 | confirm_privacy_revoke |
| MIXED | settle_ai_request_by_id | G12-084 | 1 | ask_ai |
| OPERATIONAL | init_db | G12-140 | 1 | main |
| OPERATIONAL | utc_now | G12-051, G12-085, G12-090, G12-118 | 4 | admin_ops_status, ask_ai, carry_archived_task, show_plan_calendar |
| PAYMENT | activate_subscription | G12-126 | 1 | successful_payment |
| PAYMENT | claim_chain_cancel_confirmation | G12-038 | 1 | admin_confirm_chain_cancellation |
| PAYMENT | claim_payment_intent_for_checkout | G12-135 | 1 | validate_pre_checkout |
| PAYMENT | claim_payment_recovery_confirmation | G12-042, G12-047 | 2 | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery |
| PAYMENT | create_payment_intent | G12-020 | 1 | _buy |
| PAYMENT | finish_chain_cancel_confirmation | G12-039, G12-065 | 4 | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation |
| PAYMENT | get_payment_by_charge_id | G12-031, G12-043, G12-061, G12-070 | 5 | _scan_unrecorded_paid_invoices, admin_confirm_payment_recovery, admin_prepare_payment_recovery, admin_refund |
| PAYMENT | get_payment_intent | G12-030, G12-032, G12-128, G12-136 | 4 | _scan_multiple_paid_invoice_payloads, _scan_unrecorded_paid_invoices, successful_payment, validate_pre_checkout |
| PAYMENT | get_subscription | G12-015, G12-021, G12-028, G12-080, G12-086, G12-097, G12-103 | 8 | p_stability, _buy, _require_paid_followup, ask_ai, cancel_subscription, plans, reminder_worker |
| PAYMENT | get_subscription_for_cancellation | G12-010, G12-022, G12-087 | 3 | confirm_delete_me, _buy, cancel_subscription |
| PAYMENT | get_telegram_payment_event | G12-044, G12-052, G12-062 | 3 | admin_confirm_payment_recovery, admin_payment_event_review, admin_prepare_payment_recovery |
| PAYMENT | get_telegram_payment_event_status | G12-129 | 1 | successful_payment |
| PAYMENT | get_telegram_subscription_chain | G12-040, G12-059, G12-066 | 3 | admin_confirm_chain_cancellation, admin_prepare_chain_cancellation, admin_reconcile_chain_cancellation |
| PAYMENT | has_unresolved_payment_activity | G12-024 | 1 | _buy |
| PAYMENT | init_commercial_db | G12-139 | 1 | main |
| PAYMENT | list_chain_cancel_confirmations | G12-035, G12-067 | 2 | admin_chain_cancel_pending, admin_reconcile_chain_cancellation |
| PAYMENT | list_confirmed_payment_reviews | G12-057 | 1 | admin_payment_review |
| PAYMENT | list_payment_recovery_confirmations | G12-056 | 1 | admin_payment_recovery_pending |
| PAYMENT | list_pending_telegram_payment_events | G12-055 | 1 | admin_payment_events |
| PAYMENT | list_telegram_subscription_chains | G12-075 | 1 | admin_subscription_chains |
| PAYMENT | mark_payment_intent_failed | G12-025 | 1 | _buy |
| PAYMENT | mark_payment_refund_pending | G12-071 | 1 | admin_refund |
| PAYMENT | mark_payment_refunded | G12-072 | 3 | admin_refund |
| PAYMENT | mark_subscription_cancelled | G12-011, G12-073, G12-088 | 3 | confirm_delete_me, admin_refund, cancel_subscription |
| PAYMENT | mark_telegram_payment_event_processed | G12-131 | 1 | successful_payment |
| PAYMENT | mark_telegram_payment_event_review | G12-053, G12-132 | 4 | admin_payment_event_review, successful_payment |
| PAYMENT | mark_telegram_subscription_chain_cancelled | G12-041, G12-068 | 2 | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation |
| PAYMENT | prepare_chain_cancel_confirmation | G12-060 | 1 | admin_prepare_chain_cancellation |
| PAYMENT | prepare_payment_recovery_confirmation | G12-063 | 1 | admin_prepare_payment_recovery |
| PAYMENT | prepare_payment_renewal_recovery_confirmation | G12-064 | 1 | admin_prepare_payment_renewal_recovery |
| PAYMENT | reconcile_payment_event_as_processed | G12-069 | 1 | admin_reconcile_payment_event |
| PAYMENT | record_confirmed_payment_for_review | G12-054, G12-133 | 3 | admin_payment_event_review, successful_payment |
| PAYMENT | record_orphan_star_payment_for_refund | G12-074 | 1 | admin_refund |
| PAYMENT | record_telegram_payment_event | G12-134 | 1 | successful_payment |
| PAYMENT | recover_confirmed_first_payment | G12-045 | 1 | admin_confirm_payment_recovery |
| PAYMENT | recover_confirmed_renewal_payment | G12-048 | 1 | admin_confirm_payment_renewal_recovery |
| PAYMENT | release_payment_recovery_confirmation | G12-046, G12-049 | 2 | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery |
| PAYMENT | sync_subscription_auto_renew | G12-125 | 1 | subscription_updated |

### PARTIAL_CONTRACT — 8 API groups

| Class | API | G54 rows | Calls | Callers |
|---|---|---|---:|---|
| OPERATIONAL | get_operational_queue_summary | G12-050 | 1 | admin_ops_status |
| PRODUCT | add_plan_tasks | G12-127 | 1 | successful_payment |
| PRODUCT | advance_reminder | G12-098 | 2 | reminder_worker |
| PRODUCT | advance_task_reminder | G12-099 | 2 | reminder_worker |
| PRODUCT | get_due_reminders | G12-101 | 1 | reminder_worker |
| PRODUCT | get_due_task_reminders | G12-102 | 1 | reminder_worker |
| PRODUCT | is_reminder_due | G12-105 | 1 | reminder_worker |
| PRODUCT | is_task_reminder_due | G12-106 | 1 | reminder_worker |

### CONTRACT_EXISTS — 27 API groups

| Class | API | G54 rows | Calls | Callers |
|---|---|---|---:|---|
| PRODUCT | carry_forward_archived_task | G12-089 | 1 | carry_archived_task |
| PRODUCT | cleanup_expired_expense_breakdowns | G12-100 | 1 | reminder_worker |
| PRODUCT | complete_task | G12-093 | 1 | mark_task_done |
| PRODUCT | delete_expense_breakdown | G12-091 | 1 | delete_saved_expense_analysis |
| PRODUCT | delete_progress | G12-002 | 1 | cmd_cancel |
| PRODUCT | finalize_diagnostic | G12-013 | 1 | p_stability |
| PRODUCT | get_archived_open_tasks | G12-114 | 1 | show_archived_plan_tasks |
| PRODUCT | get_expense_breakdown | G12-138 | 1 | view_expense_analysis |
| PRODUCT | get_financial_snapshots | G12-003, G12-014, G12-120 | 3 | cmd_financial_history, p_stability, show_progress |
| PRODUCT | get_plan_adherence | G12-121 | 1 | show_progress |
| PRODUCT | get_plan_calendar | G12-094, G12-116 | 2 | mark_task_done, show_plan_calendar |
| PRODUCT | get_plan_history | G12-119 | 1 | show_plan_history |
| PRODUCT | get_progress | G12-018 | 1 | start_diag |
| PRODUCT | get_reminder_settings | G12-108 | 2 | reminders |
| PRODUCT | get_repeatedly_rescheduled_tasks | G12-122 | 1 | show_progress |
| PRODUCT | get_task_schedule_history | G12-124 | 1 | show_task_schedule_history |
| PRODUCT | get_user | G12-005, G12-081, G12-130 | 3 | cmd_last_result, ask_ai, successful_payment |
| PRODUCT | list_tasks | G12-007, G12-115 | 2 | cmd_last_result, show_plan |
| PRODUCT | rebalance_overdue_tasks | G12-095, G12-117 | 2 | mark_task_done, show_plan_calendar |
| PRODUCT | reschedule_task | G12-113 | 1 | reschedule_plan_task |
| PRODUCT | save_expense_breakdown | G12-092 | 1 | finish_expense_analysis |
| PRODUCT | save_progress | G12-016 | 1 | persist_progress |
| PRODUCT | set_reminder_daily_time | G12-109 | 1 | reminders |
| PRODUCT | set_reminder_interval_hours | G12-110 | 1 | reminders |
| PRODUCT | set_reminder_timezone | G12-111 | 1 | reminders |
| PRODUCT | set_reminders | G12-107, G12-112 | 5 | reminder_worker, reminders |
| PRODUCT | task_progress | G12-096, G12-123 | 2 | mark_task_done, show_progress |

## 5. Priority findings

### P0 — contracts missing in lifecycle/consent/payment/mixed boundaries

- CONSENT_EVIDENCE has 7 MISSING API groups. The evidence repository/coordinator must distinguish privacy, terms and AI purposes and preserve policy-versioned evidence. D-03 remains open.
- PAYMENT has 38 MISSING API groups. PaymentRepository/PaymentCoordinator remain a major implementation gap; exact payment chain, charge evidence, durable inbox, refunds, cancellations and reconciliation must remain within PaymentContext.
- MIXED has 8 MISSING API groups. All remain quarantined. AI request accounting, lifecycle close/revoke/delete and payment retention must be split into their own transaction and ownership boundaries.
- The API has_ai_consent is explicitly included as MISSING; it was absent from the initial G90 table and corrected in G90 section 10.

### P1 — partial product and operational contracts

- PRODUCT has 7 PARTIAL_CONTRACT groups; G90 identifies add_plan_tasks as a partial use-case contract. These need a coordinator/receipt contract, not just lower-level methods.
- OPERATIONAL has 1 PARTIAL_CONTRACT group: get_operational_queue_summary is a read model and needs a bounded cross-context query contract.
- init_db and init_commercial_db are migration/readiness boundaries, not ordinary domain repository calls; runtime startup must not perform DDL/backfill.
- utc_now is a Clock port and must not be forced into a DB repository.

### P2 — pure Protocols present but not implemented

- PRODUCT has 27 CONTRACT_EXISTS groups. They still require concrete adapters, context propagation, caller migration, exact owner predicates and backend tests.
- No CONTRACT_EXISTS result closes any of the associated G54 caller rows.

## 6. Workstream order

1. C1 ConsentEvidenceRepository + consent coordinator contract, after D-03 semantics and shared lifecycle fence contract are approved.
2. OPS1-F shared lifecycle mutex/context/operation journal contract; no competing per-domain lock.
3. PAY1 PaymentRepository and operation coordinator as independent payment scope.
4. P1 completion for partial plan/task orchestration and diagnostic receipts.
5. P2 durable reminder queue/delivery authorization under D-06.
6. AI1 global accounting and AI request coordinator under G42/G44 and D-02/D-05/D-08/D-09/D-10.
7. OPS1-C lifecycle close saga after all relevant adapters.
8. Only after approvals: isolated adapters, schema migration, tests and runtime evidence.

This is a dependency-ordered backlog, not permission to implement or execute these steps.

## 7. Owner decisions and permission gates

- G34 remains OPEN.
- D-01–D-10 remain OPEN.
- No migration or database target is authorized.
- Existing restrictions on DB connections, DDL/DML, tests/compile/Actions, production, Neon, Infrlo, Telegram/provider, deployment and PR workflow remain unchanged.
- No owner approval is inferred from continued documentation work.

## 8. Result

**API contract classification:** 55 MISSING / 8 PARTIAL / 27 CONTRACT_EXISTS across 90 API groups.  
**Caller closure:** 0 proven by G99.  
**Implementation readiness:** NOT ESTABLISHED.  
**Release:** NO-GO.

## 9. Next safe package

G100 may produce a bounded pure-interface delta specification for the missing C1, PAY1, AI1 and operational ports, without implementing database adapters or encoding unresolved owner policy. Any runtime integration, schema, DB or restricted verification will be paused for explicit permission.
