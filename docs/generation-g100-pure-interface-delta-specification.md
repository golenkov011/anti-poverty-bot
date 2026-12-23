# G100 — pure interface delta specification for missing bounded-context ports

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** PURE CONTRACT DESIGN / NOT IMPLEMENTED  
**Источники:** G54/G81/G90/G96/G98/G99; G42/G44; G74–G78; G92–G95.

## 1. Purpose and strict boundary

G100 specifies the missing pure interface surface for C1, PAY1, AI1, lifecycle coordination and operational startup/readiness. It is an API delta specification only.

It does not create Python modules, change runtime callers, select unresolved business policy, add schema/DDL, connect to databases, run tests or authorize migrations. Any concrete signature that depends on D-01–D-10 or G34 remains a decision point, not an assumed default.

## 2. Scope reconciliation

G54 contains 140 caller rows and 156 direct calls. The unique API groups are preserved by source classification. The G99 MISSING total includes 55 API groups, but one apparent PAYMENT-classified API, init_commercial_db, is a cross-context startup initializer, not a PaymentRepository operation. It must be split by bounded context according to G74–G78.

| Contract area | Missing APIs in G54 scope | Target |
|---|---:|---|
| C1 consent evidence | 7 | ConsentEvidenceRepository + ConsentGenerationCoordinator |
| PAY1 payment | 37 | PaymentRepository + PaymentEventRepository + PaymentOperationCoordinator |
| AI1 request/accounting | 6 of MIXED rows | AIRequestCoordinator + AIAccountingRepository + ExternalOperationRepository |
| OPS1-C lifecycle | 2 of MIXED rows | LifecycleCloseCoordinator + deletion ledger |
| S0 operational | 2 | StartupReadinessCoordinator + Clock port |
| Cross-context initializer | 1 | split into S0/C1/P1/P2/PAY1/AI1/OPS1 migration units |
 
The counts above describe API groups in G54, not implementation completion.

## 3. C1 — ConsentEvidenceRepository delta

### 3.1 Missing source API groups

| API | G54 rows | Caller(s) | Calls | Tables |
|---|---|---|---:|---|
| accept_privacy_consent | G12-001 | cmd_accept_privacy | 1 | privacy_acceptances |
| has_privacy_consent | G12-004, G12-006, G12-008, G12-017, G12-019, G12-026, G12-027, G12-029, G12-076, G12-083, G12-104 | cmd_financial_history, cmd_last_result, cmd_start, require_current_privacy_consent, start_diag, _require_debt_plan_access, _require_expense_privacy_consent, _require_savings_plan_access, ai_consent, ask_ai, reminder_worker | 12 | privacy_acceptances |
| has_accepted_terms | G12-023, G12-137 | _buy, validate_pre_checkout | 2 | terms_acceptances |
| accept_terms | G12-033 | accept_terms_callback | 1 | terms_acceptances |
| set_ai_consent | G12-077 | ai_consent | 1 | ai_consents |
| revoke_ai_consent | G12-078 | ai_revoke | 1 | ai_consents |
| has_ai_consent | G12-082 | ask_ai | 1 | ai_consents |

### 3.2 Required pure capabilities

The interface layer needs to express:

- append immutable privacy-consent evidence;
- read current privacy-consent projection from evidence;
- append terms acceptance evidence and read current terms acceptance;
- append AI-consent grant/revoke evidence as a distinct purpose;
- query current AI-consent projection;
- return policy version, evidence identity and effective status without treating absence as consent;
- coordinate generation open/close semantics with the lifecycle fence, without assuming D-03's unresolved generation-binding rule.

### 3.3 Contract constraints

- Grant and revoke are evidence events; mutable projections are derived state.
- Primary privacy, terms and AI consent are separate purposes.
- Every mutation must be idempotent by stable evidence/event identity.
- No implied consent or synthetic historical timestamps.
- No migration of legacy consent rows without evidence disposition.
- D-03 and G34 must be approved before lifecycle semantics are implemented.

## 4. PAY1 — PaymentRepository and operation ports

### 4.1 Missing source API groups

| API | G54 rows | Caller(s) | Calls | Tables |
|---|---|---|---:|---|
| get_subscription_for_cancellation | G12-010, G12-022, G12-087 | confirm_delete_me, _buy, cancel_subscription | 3 | subscriptions |
| mark_subscription_cancelled | G12-011, G12-073, G12-088 | confirm_delete_me, admin_refund, cancel_subscription | 3 | payment_user_locks, telegram_subscription_chains, subscriptions |
| get_subscription | G12-015, G12-021, G12-028, G12-080, G12-086, G12-097, G12-103 | p_stability, _buy, _require_paid_followup, ask_ai, cancel_subscription, plans, reminder_worker | 8 | subscriptions |
| create_payment_intent | G12-020 | _buy | 1 | payment_user_locks, payment_intents |
| has_unresolved_payment_activity | G12-024 | _buy | 1 | confirmed_payment_reviews, telegram_payment_events, payments |
| mark_payment_intent_failed | G12-025 | _buy | 1 | payment_intents |
| get_payment_intent | G12-030, G12-032, G12-128, G12-136 | _scan_multiple_paid_invoice_payloads, _scan_unrecorded_paid_invoices, successful_payment, validate_pre_checkout | 4 | payment_intents |
| get_payment_by_charge_id | G12-031, G12-043, G12-061, G12-070 | _scan_unrecorded_paid_invoices, admin_confirm_payment_recovery, admin_prepare_payment_recovery, admin_refund | 5 | payments, subscriptions |
| list_chain_cancel_confirmations | G12-035, G12-067 | admin_chain_cancel_pending, admin_reconcile_chain_cancellation | 2 | subscription_cancel_confirmations |
| claim_chain_cancel_confirmation | G12-038 | admin_confirm_chain_cancellation | 1 | subscription_cancel_confirmations |
| finish_chain_cancel_confirmation | G12-039, G12-065 | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | 4 | subscription_cancel_confirmations |
| get_telegram_subscription_chain | G12-040, G12-059, G12-066 | admin_confirm_chain_cancellation, admin_prepare_chain_cancellation, admin_reconcile_chain_cancellation | 3 | telegram_subscription_chains |
| mark_telegram_subscription_chain_cancelled | G12-041, G12-068 | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | 2 | subscriptions, telegram_subscription_chains |
| claim_payment_recovery_confirmation | G12-042, G12-047 | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | 2 | payment_recovery_confirmations |
| get_telegram_payment_event | G12-044, G12-052, G12-062 | admin_confirm_payment_recovery, admin_payment_event_review, admin_prepare_payment_recovery | 3 | telegram_payment_events |
| recover_confirmed_first_payment | G12-045 | admin_confirm_payment_recovery | 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, payments, payment_intents, confirmed_payment_reviews, telegram_payment_events |
| release_payment_recovery_confirmation | G12-046, G12-049 | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | 2 | payment_recovery_confirmations, confirmed_payment_reviews |
| recover_confirmed_renewal_payment | G12-048 | admin_confirm_payment_renewal_recovery | 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events |
| mark_telegram_payment_event_review | G12-053, G12-132 | admin_payment_event_review, successful_payment | 4 | telegram_payment_events |
| record_confirmed_payment_for_review | G12-054, G12-133 | admin_payment_event_review, successful_payment | 3 | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments |
| list_pending_telegram_payment_events | G12-055 | admin_payment_events | 1 | telegram_payment_events |
| list_payment_recovery_confirmations | G12-056 | admin_payment_recovery_pending | 1 | payment_recovery_confirmations |
| list_confirmed_payment_reviews | G12-057 | admin_payment_review | 1 | confirmed_payment_reviews |
| prepare_chain_cancel_confirmation | G12-060 | admin_prepare_chain_cancellation | 1 | telegram_subscription_chains, subscription_cancel_confirmations |
| prepare_payment_recovery_confirmation | G12-063 | admin_prepare_payment_recovery | 1 | payments, subscriptions, telegram_subscription_chains, payment_recovery_confirmations, confirmed_payment_reviews |
| prepare_payment_renewal_recovery_confirmation | G12-064 | admin_prepare_payment_renewal_recovery | 1 | payment_recovery_confirmations, confirmed_payment_reviews |
| reconcile_payment_event_as_processed | G12-069 | admin_reconcile_payment_event | 1 | telegram_payment_events, payment_user_locks, payments, subscriptions, telegram_subscription_chains, confirmed_payment_reviews |
| mark_payment_refund_pending | G12-071 | admin_refund | 1 | payments, payment_user_locks |
| mark_payment_refunded | G12-072 | admin_refund | 3 | payments, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, subscriptions, telegram_subscription_chains |
| record_orphan_star_payment_for_refund | G12-074 | admin_refund | 1 | payment_user_locks, payments |
| list_telegram_subscription_chains | G12-075 | admin_subscription_chains | 1 | telegram_subscription_chains |
| sync_subscription_auto_renew | G12-125 | subscription_updated | 1 | payment_user_locks, subscriptions, payments, telegram_subscription_chains |
| activate_subscription | G12-126 | successful_payment | 1 | payment_user_locks, payments, payment_intents, subscriptions, telegram_subscription_chains |
| get_telegram_payment_event_status | G12-129 | successful_payment | 1 | telegram_payment_events |
| mark_telegram_payment_event_processed | G12-131 | successful_payment | 1 | telegram_payment_events |
| record_telegram_payment_event | G12-134 | successful_payment | 1 | telegram_payment_events |
| claim_payment_intent_for_checkout | G12-135 | validate_pre_checkout | 1 | payment_user_locks, payment_intents, subscriptions |

### 4.2 Required capability groups

**Subscription and entitlement read/write**
- read current subscription and exact cancellation candidate;
- activate entitlement from exact confirmed payment evidence;
- synchronize auto-renew state against exact Telegram chain/charge identity;
- mark cancellation only after the external result is reconciled.

**Checkout and payment intent**
- create/read/claim payment intent;
- claim must bind exact user, payload, currency and amount;
- mark intent failed only with the correct local state transition;
- reject overlapping unresolved payment activity according to approved policy.

**Durable payment inbox and event review**
- record Telegram payment event idempotently;
- read event/status and pending events;
- mark processed only after exact payment/entitlement/chain consistency;
- move ambiguous events to review without granting entitlement.

**Payment and chain evidence**
- retrieve payment by exact charge ID;
- retrieve subscription chain by exact chain/charge identity;
- list chains and pending cancellation confirmations;
- claim/finish chain cancellation confirmation with exact CAS/fencing.

**Recovery and refund**
- prepare/claim/release first-payment and renewal recovery confirmations;
- recover only when verified Telegram evidence and exact payload/amount/currency/user/plan/expiry match;
- mark refund pending and refunded through separate evidence-aware steps;
- record orphan payment for review/refund without silently granting access.

### 4.3 Contract constraints

- PaymentContext is separate from UserDataContext; no generation_id by default.
- All local payment state transitions share payment lock and exact CAS/rowcount.
- Telegram API calls remain outside DB transactions.
- Unknown external outcomes are reconciled; no blind retry.
- Confirmed payment history and retention are governed by D-01/D-04/D-09/D-10.
- Pure Protocol presence does not close any payment caller.

### 4.4 Cross-context initializer exception

The G54 row G12-139 classifies init_commercial_db as PAYMENT because the initializer includes payment tables among its operations. Its table set also includes reminders, tasks, user_reminders and ai_usage. G74–G78 already establish that init_commercial_db is a cross-context initializer and must be split into separate migration units.

Therefore:
- do not implement init_commercial_db as PaymentRepository;
- do not leave it as an ordinary runtime initializer;
- extract S0/C1/P1/P2/PAY1/AI1/OPS1 schema/data changes into explicit versioned migrations;
- runtime startup calls read-only readiness only.

## 5. AI1 — AIRequestCoordinator and AIAccountingRepository delta

### 5.1 Missing source API groups from MIXED

| API | G54 rows | Caller(s) | Calls | Tables |
|---|---|---|---:|---|
| list_pending_ai_requests | G12-034 | admin_ai_requests_pending | 1 | ai_requests |
| claim_ai_request_reconciliation | G12-036 | admin_confirm_ai_request_review | 1 | ai_request_reconciliation_confirmations |
| reconcile_ai_request | G12-037 | admin_confirm_ai_request_review | 1 | ai_request_reconciliation_confirmations, ai_requests, ai_usage |
| prepare_ai_request_reconciliation | G12-058 | admin_prepare_ai_request_review | 1 | ai_requests, ai_request_reconciliation_confirmations |
| begin_ai_request | G12-079 | ask_ai | 1 | ai_usage, ai_requests |
| settle_ai_request_by_id | G12-084 | ask_ai | 1 | — |

### 5.2 Required pure capabilities

- reserve per-generation user quota and global provider budget in one canonical local transaction;
- create stable AI request and external operation identity;
- claim provider work with lease/fencing and persist provider-start evidence;
- settle confirmed usage or preserve UNKNOWN exposure;
- release reservation only with verified no-charge evidence;
- list and claim reconciliation work;
- reconcile provider outcome with exact request/operation/accounting IDs;
- authorize delivery only after final same-generation, primary-consent, AI-consent and entitlement fence.

### 5.3 Contract constraints

- Follow G42/G44 separation: generation-scoped quota, global provider accounting, external-operation journal and lifecycle journal are distinct ledgers.
- Global spend survives account/product deletion.
- Do not store prompt/answer or financial payloads in operational journals.
- Provider call is outside DB transaction.
- Provider correlation ID is stable across request, external operation and accounting.
- UNKNOWN is never treated as zero cost or safe retry.
- D-02/D-05/D-08/D-09/D-10 remain open and must be approved before implementation.

## 6. OPS1-C — lifecycle close coordinator delta

### 6.1 Missing mixed APIs

| API | G54 rows | Caller(s) | Calls | Tables |
|---|---|---|---:|---|
| delete_account_data | G12-009 | confirm_delete_me | 1 | ai_request_reconciliation_confirmations, ai_requests, subscriptions |
| revoke_privacy_consent | G12-012 | confirm_privacy_revoke | 1 | ai_request_reconciliation_confirmations, ai_requests |

### 6.2 Required pure capabilities

- begin close with exact user/generation and stable operation ID;
- acquire the same OPS1-F lifecycle mutex used by all product writers;
- append consent revoke evidence and establish CLOSING fence;
- execute versioned allowlisted close steps through separate context repositories;
- create durable deletion-ledger intent before external deletion/replay obligations;
- persist step receipt, audit, checkpoint and recovery status;
- resume exact unfinished step after crash;
- finish only when all required postconditions and deletion receipt evidence are satisfied.

### 6.3 Contract constraints

- revoke/delete is a Saga, not one broad storage function;
- PAYMENT remains separate and follows approved retention policy;
- AI provider global spend is not deleted with product data;
- external UNKNOWN blocks false completion;
- G34 and D-01–D-10 remain hard owner gates.

## 7. S0 and operational ports

| API | G54 rows | Caller(s) | Calls | Tables |
|---|---|---|---:|---|
| get_operational_queue_summary | G12-050 | admin_ops_status | 1 | — |
| utc_now | G12-051, G12-085, G12-090, G12-118 | admin_ops_status, ask_ai, carry_archived_task, show_plan_calendar | 4 | — |
| init_db | G12-140 | main | 1 | — |

Required distinction:
- utc_now is a pure Clock dependency, not a database repository;
- init_db must be replaced in runtime startup by read-only readiness assertion, with explicit migration runner kept separate;
- init_commercial_db is the cross-context initializer exception described in section 4.4;
- get_operational_queue_summary is a read-only bounded OperationalReadModel across PAY1/AI1, not an unrestricted write UoW.

## 8. Shared DTO/Protocol rules

Every new pure port should obey:

1. No import-time DB/network/environment side effects.
2. No hidden connection factory; adapters receive transaction-bound UoW.
3. No adapter-owned commit/rollback or nested UoW.
4. Context types are immutable and purpose-specific.
5. Exact stable operation/event IDs and idempotency fingerprints.
6. Explicit UNKNOWN/NEEDS_REVIEW semantics for ambiguous external outcomes.
7. Narrow capability surface per transaction purpose.
8. No credentials, DSNs, prompts, answers or unnecessary personal/financial data in DTO repr/logging.
9. No default production path or implicit backend selection.
10. No method is considered complete until adapter, caller, transaction and test evidence exist.

## 9. Owner decisions that must not be encoded implicitly

- G34 lifecycle states, allowed transitions and procedure registry.
- D-01 payment history/retention.
- D-02 key custody and fingerprint key version.
- D-03 consent semantics and generation binding.
- D-04 payment entitlement/cancellation.
- D-05 AI provider/data/budget.
- D-06 reminder unknown-send.
- D-07/D-08 product ownership and constraints.
- D-09 payment reconciliation/refund.
- D-10 retention/access.

G100 deliberately leaves these as unresolved policy inputs.

## 10. Result and next step

G100 defines the pure-interface delta and target boundaries. No Python source or runtime code was changed; no database, test, compile, Actions, provider, Telegram, production or deployment action was taken.

**Pure interface design: specified.**  
**Concrete adapters: not implemented.**  
**Caller closure: 0 proven.**  
**Owner decisions: OPEN.**  
**Execution authorization: NONE.**  
**Release: NO-GO.**

Next safe package: G101 may review existing Protocol files against G100 and identify exact additive DTO/method deltas, without implementing adapters or encoding unresolved owner policy.
