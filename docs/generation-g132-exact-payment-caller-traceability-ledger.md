# G132 — exact G54 payment caller traceability and closure ledger

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC TRACEABILITY / ALL ROWS OPEN  
**Основание:** G54 machine-readable matrix, G131, G123–G130.

## 1. Purpose

G132 resolves the missing row-level traceability between the payment-first implementation packet G131 and the authoritative G54 caller matrix. It uses the exact G54 JSON from the same branch and does not invent or renumber caller IDs.

G54 totals: **140 caller/API rows and 156 direct call occurrences**. PAYMENT classification contains **65 rows and 74 calls**. Every PAYMENT row currently has status NOT_CLOSED. This document maps those rows to G131 work packages; it does not mark any caller implemented or verified.

Source artifact: `docs/generation-g54-caller-context-propagation-matrix.json`  
Source blob SHA: `a3d3d098596e01ec71d072239bd4268b3213db2f`  
Source ref: `integration/final-diagnostic-polling-postgres-2026-12-21`

## 2. Classification and boundary

All listed rows are classified PAYMENT by G54 and require the matrix's separate PaymentContext:
- exact user identity;
- exact invoice payload / intent where applicable;
- exact Telegram charge or transaction identity where applicable;
- exact subscription-chain identity where applicable;
- no product `generation_id`.

Important nuance: some rows are subscription-entitlement reads used by product/AI/reminder handlers. They remain PAYMENT-owned reads, but their final API contract must distinguish a bounded entitlement query from a charge-mutating operation; do not fabricate a charge ID where the callsite has none. A future adapter may expose a narrowly scoped entitlement-read capability while retaining PAYMENT ownership and no generation_id.

## 3. Row-level mapping to G131

| G54 row | Source | Caller | Storage API | Direct calls | Tables in G54 | G131 workstream | G54 status |
|---|---|---|---|---:|---|---|---|
| G12-010 | bot.py | `confirm_delete_me` | `get_subscription_for_cancellation` | 1 | subscriptions | Subscription cancellation / lifecycle boundary | NOT_CLOSED |
| G12-011 | bot.py | `confirm_delete_me` | `mark_subscription_cancelled` | 1 | payment_user_locks, telegram_subscription_chains, subscriptions | Subscription cancellation / lifecycle boundary | NOT_CLOSED |
| G12-015 | bot.py | `p_stability` | `get_subscription` | 1 | subscriptions | Entitlement read / consumer | NOT_CLOSED |
| G12-020 | commercial.py | `_buy` | `create_payment_intent` | 1 | payment_user_locks, payment_intents | Checkout | NOT_CLOSED |
| G12-021 | commercial.py | `_buy` | `get_subscription` | 1 | subscriptions | Checkout | NOT_CLOSED |
| G12-022 | commercial.py | `_buy` | `get_subscription_for_cancellation` | 1 | subscriptions | Checkout | NOT_CLOSED |
| G12-024 | commercial.py | `_buy` | `has_unresolved_payment_activity` | 1 | confirmed_payment_reviews, telegram_payment_events, payments | Checkout | NOT_CLOSED |
| G12-025 | commercial.py | `_buy` | `mark_payment_intent_failed` | 1 | payment_intents | Checkout | NOT_CLOSED |
| G12-028 | commercial.py | `_require_paid_followup` | `get_subscription` | 1 | subscriptions | Entitlement read / consumer | NOT_CLOSED |
| G12-030 | commercial.py | `_scan_multiple_paid_invoice_payloads` | `get_payment_intent` | 1 | payment_intents | Other payment operations | NOT_CLOSED |
| G12-031 | commercial.py | `_scan_unrecorded_paid_invoices` | `get_payment_by_charge_id` | 1 | payments, subscriptions | Other payment operations | NOT_CLOSED |
| G12-032 | commercial.py | `_scan_unrecorded_paid_invoices` | `get_payment_intent` | 1 | payment_intents | Other payment operations | NOT_CLOSED |
| G12-035 | commercial.py | `admin_chain_cancel_pending` | `list_chain_cancel_confirmations` | 1 | subscription_cancel_confirmations | Chain cancellation | NOT_CLOSED |
| G12-038 | commercial.py | `admin_confirm_chain_cancellation` | `claim_chain_cancel_confirmation` | 1 | subscription_cancel_confirmations | Chain cancellation | NOT_CLOSED |
| G12-039 | commercial.py | `admin_confirm_chain_cancellation` | `finish_chain_cancel_confirmation` | 3 | subscription_cancel_confirmations | Chain cancellation | NOT_CLOSED |
| G12-040 | commercial.py | `admin_confirm_chain_cancellation` | `get_telegram_subscription_chain` | 1 | telegram_subscription_chains | Chain cancellation | NOT_CLOSED |
| G12-041 | commercial.py | `admin_confirm_chain_cancellation` | `mark_telegram_subscription_chain_cancelled` | 1 | subscriptions, telegram_subscription_chains | Chain cancellation | NOT_CLOSED |
| G12-042 | commercial.py | `admin_confirm_payment_recovery` | `claim_payment_recovery_confirmation` | 1 | payment_recovery_confirmations | Recovery | NOT_CLOSED |
| G12-043 | commercial.py | `admin_confirm_payment_recovery` | `get_payment_by_charge_id` | 1 | payments, subscriptions | Recovery | NOT_CLOSED |
| G12-044 | commercial.py | `admin_confirm_payment_recovery` | `get_telegram_payment_event` | 1 | telegram_payment_events | Recovery | NOT_CLOSED |
| G12-045 | commercial.py | `admin_confirm_payment_recovery` | `recover_confirmed_first_payment` | 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, payments, payment_intents, confirmed_payment_reviews, telegram_payment_events | Recovery | NOT_CLOSED |
| G12-046 | commercial.py | `admin_confirm_payment_recovery` | `release_payment_recovery_confirmation` | 1 | payment_recovery_confirmations, confirmed_payment_reviews | Recovery | NOT_CLOSED |
| G12-047 | commercial.py | `admin_confirm_payment_renewal_recovery` | `claim_payment_recovery_confirmation` | 1 | payment_recovery_confirmations | Recovery | NOT_CLOSED |
| G12-048 | commercial.py | `admin_confirm_payment_renewal_recovery` | `recover_confirmed_renewal_payment` | 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events | Recovery | NOT_CLOSED |
| G12-049 | commercial.py | `admin_confirm_payment_renewal_recovery` | `release_payment_recovery_confirmation` | 1 | payment_recovery_confirmations, confirmed_payment_reviews | Recovery | NOT_CLOSED |
| G12-052 | commercial.py | `admin_payment_event_review` | `get_telegram_payment_event` | 1 | telegram_payment_events | Event review / reconciliation | NOT_CLOSED |
| G12-053 | commercial.py | `admin_payment_event_review` | `mark_telegram_payment_event_review` | 1 | telegram_payment_events | Event review / reconciliation | NOT_CLOSED |
| G12-054 | commercial.py | `admin_payment_event_review` | `record_confirmed_payment_for_review` | 1 | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments | Event review / reconciliation | NOT_CLOSED |
| G12-055 | commercial.py | `admin_payment_events` | `list_pending_telegram_payment_events` | 1 | telegram_payment_events | Event review / reconciliation | NOT_CLOSED |
| G12-056 | commercial.py | `admin_payment_recovery_pending` | `list_payment_recovery_confirmations` | 1 | payment_recovery_confirmations | Recovery | NOT_CLOSED |
| G12-057 | commercial.py | `admin_payment_review` | `list_confirmed_payment_reviews` | 1 | confirmed_payment_reviews | Event review / reconciliation | NOT_CLOSED |
| G12-059 | commercial.py | `admin_prepare_chain_cancellation` | `get_telegram_subscription_chain` | 1 | telegram_subscription_chains | Chain cancellation | NOT_CLOSED |
| G12-060 | commercial.py | `admin_prepare_chain_cancellation` | `prepare_chain_cancel_confirmation` | 1 | telegram_subscription_chains, subscription_cancel_confirmations | Chain cancellation | NOT_CLOSED |
| G12-061 | commercial.py | `admin_prepare_payment_recovery` | `get_payment_by_charge_id` | 1 | payments, subscriptions | Recovery | NOT_CLOSED |
| G12-062 | commercial.py | `admin_prepare_payment_recovery` | `get_telegram_payment_event` | 1 | telegram_payment_events | Recovery | NOT_CLOSED |
| G12-063 | commercial.py | `admin_prepare_payment_recovery` | `prepare_payment_recovery_confirmation` | 1 | payments, subscriptions, telegram_subscription_chains, payment_recovery_confirmations, confirmed_payment_reviews | Recovery | NOT_CLOSED |
| G12-064 | commercial.py | `admin_prepare_payment_renewal_recovery` | `prepare_payment_renewal_recovery_confirmation` | 1 | payment_recovery_confirmations, confirmed_payment_reviews | Recovery | NOT_CLOSED |
| G12-065 | commercial.py | `admin_reconcile_chain_cancellation` | `finish_chain_cancel_confirmation` | 1 | subscription_cancel_confirmations | Chain cancellation | NOT_CLOSED |
| G12-066 | commercial.py | `admin_reconcile_chain_cancellation` | `get_telegram_subscription_chain` | 1 | telegram_subscription_chains | Chain cancellation | NOT_CLOSED |
| G12-067 | commercial.py | `admin_reconcile_chain_cancellation` | `list_chain_cancel_confirmations` | 1 | subscription_cancel_confirmations | Chain cancellation | NOT_CLOSED |
| G12-068 | commercial.py | `admin_reconcile_chain_cancellation` | `mark_telegram_subscription_chain_cancelled` | 1 | subscriptions, telegram_subscription_chains | Chain cancellation | NOT_CLOSED |
| G12-069 | commercial.py | `admin_reconcile_payment_event` | `reconcile_payment_event_as_processed` | 1 | telegram_payment_events, payment_user_locks, payments, subscriptions, telegram_subscription_chains, confirmed_payment_reviews | Event review / reconciliation | NOT_CLOSED |
| G12-070 | commercial.py | `admin_refund` | `get_payment_by_charge_id` | 2 | payments, subscriptions | Refund / orphan | NOT_CLOSED |
| G12-071 | commercial.py | `admin_refund` | `mark_payment_refund_pending` | 1 | payments, payment_user_locks | Refund / orphan | NOT_CLOSED |
| G12-072 | commercial.py | `admin_refund` | `mark_payment_refunded` | 3 | payments, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, subscriptions, telegram_subscription_chains | Refund / orphan | NOT_CLOSED |
| G12-073 | commercial.py | `admin_refund` | `mark_subscription_cancelled` | 1 | payment_user_locks, telegram_subscription_chains, subscriptions | Refund / orphan | NOT_CLOSED |
| G12-074 | commercial.py | `admin_refund` | `record_orphan_star_payment_for_refund` | 1 | payment_user_locks, payments | Refund / orphan | NOT_CLOSED |
| G12-075 | commercial.py | `admin_subscription_chains` | `list_telegram_subscription_chains` | 1 | telegram_subscription_chains | Chain audit | NOT_CLOSED |
| G12-080 | commercial.py | `ask_ai` | `get_subscription` | 1 | subscriptions | Entitlement read / consumer | NOT_CLOSED |
| G12-086 | commercial.py | `cancel_subscription` | `get_subscription` | 1 | subscriptions | Subscription cancellation / lifecycle boundary | NOT_CLOSED |
| G12-087 | commercial.py | `cancel_subscription` | `get_subscription_for_cancellation` | 1 | subscriptions | Subscription cancellation / lifecycle boundary | NOT_CLOSED |
| G12-088 | commercial.py | `cancel_subscription` | `mark_subscription_cancelled` | 1 | payment_user_locks, telegram_subscription_chains, subscriptions | Subscription cancellation / lifecycle boundary | NOT_CLOSED |
| G12-097 | commercial.py | `plans` | `get_subscription` | 1 | subscriptions | Entitlement read / consumer | NOT_CLOSED |
| G12-103 | commercial.py | `reminder_worker` | `get_subscription` | 2 | subscriptions | Entitlement read / consumer | NOT_CLOSED |
| G12-125 | commercial.py | `subscription_updated` | `sync_subscription_auto_renew` | 1 | payment_user_locks, subscriptions, payments, telegram_subscription_chains | Payment intake / entitlement | NOT_CLOSED |
| G12-126 | commercial.py | `successful_payment` | `activate_subscription` | 1 | payment_user_locks, payments, payment_intents, subscriptions, telegram_subscription_chains | Payment intake / entitlement | NOT_CLOSED |
| G12-128 | commercial.py | `successful_payment` | `get_payment_intent` | 1 | payment_intents | Payment intake / entitlement | NOT_CLOSED |
| G12-129 | commercial.py | `successful_payment` | `get_telegram_payment_event_status` | 1 | telegram_payment_events | Payment intake / entitlement | NOT_CLOSED |
| G12-131 | commercial.py | `successful_payment` | `mark_telegram_payment_event_processed` | 1 | telegram_payment_events | Payment intake / entitlement | NOT_CLOSED |
| G12-132 | commercial.py | `successful_payment` | `mark_telegram_payment_event_review` | 3 | telegram_payment_events | Payment intake / entitlement | NOT_CLOSED |
| G12-133 | commercial.py | `successful_payment` | `record_confirmed_payment_for_review` | 2 | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments | Payment intake / entitlement | NOT_CLOSED |
| G12-134 | commercial.py | `successful_payment` | `record_telegram_payment_event` | 1 | telegram_payment_events | Payment intake / entitlement | NOT_CLOSED |
| G12-135 | commercial.py | `validate_pre_checkout` | `claim_payment_intent_for_checkout` | 1 | payment_user_locks, payment_intents, subscriptions | Checkout | NOT_CLOSED |
| G12-136 | commercial.py | `validate_pre_checkout` | `get_payment_intent` | 1 | payment_intents | Checkout | NOT_CLOSED |
| G12-139 | main.py | `main` | `init_commercial_db` | 1 | task_reminders, action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments, ai_usage | Startup / schema initializer | NOT_CLOSED |

## 4. Workstream coverage totals

| G131 workstream | Direct call occurrences represented | Required closure evidence |
|---|---:|---|
| Subscription cancellation / lifecycle boundary | 5 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Entitlement read / consumer | 6 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Checkout | 7 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Other payment operations | 3 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Chain cancellation | 13 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Recovery | 13 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Event review / reconciliation | 6 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Refund / orphan | 8 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Chain audit | 1 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Payment intake / entitlement | 11 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |
| Startup / schema initializer | 1 | Exact source migration, repository contract, transaction semantics and acceptance evidence for every mapped row |

These totals are grouped from the 65 exact G54 rows and their `count` values. They are not test results.

## 5. Critical cross-cutting observations

### 5.1 Payment caller matrix is wider than checkout/payment handlers

The 65 rows include:
- checkout and pre-checkout;
- successful-payment intake and entitlement activation;
- delayed/first recurring payment recovery;
- payment event review/reconciliation;
- subscription-chain cancellation and audit;
- refund and orphan-payment processing;
- subscription entitlement reads from plans, paid tools, AI and reminder worker;
- account deletion's subscription cancellation handoff;
- startup's `init_commercial_db` call.

Therefore G131's seven work packages must close all these surfaces, not only the purchase path.

### 5.2 Startup initializer is a distinct concern

G54 row G12-139 classifies `main.main → commercial_storage.init_commercial_db` as PAYMENT and lists payment tables together with reminder/action-task tables. This is a startup/schema-initialization boundary, not a user payment transaction. It must be handled under the separate migration/readiness gate (WP-READY / S-READY and G128 PRE-01..10), not casually moved into a payment request repository.

The presence of payment DDL in `init_commercial_db` is not proof of a versioned migration system or live schema parity.

### 5.3 Account deletion is a cross-domain handoff

G12-010 and G12-011 are payment-owned subscription lookup/cancellation calls invoked by `confirm_delete_me`. They must remain payment operations, but the lifecycle saga must define how an exact active subscription/chain is handled. No generation_id should be added to payment records, and the deletion flow must not silently erase payment evidence or trigger blind external cancellation retries.

### 5.4 Entitlement reads need explicit capability design

Rows G12-015, G12-021, G12-022, G12-028, G12-080, G12-086, G12-087, G12-097 and G12-103 are examples of subscription lookups used outside direct checkout. The adapter design must make read-only entitlement checks explicit and bounded, while keeping entitlement authority in PAYMENT. They do not all possess an exact charge ID at the point of use; the capability should accept the correct owner/user scope and return a constrained entitlement view, without turning a user ID into permission to mutate a payment chain.

## 6. Closure protocol per row

A row can move from NOT_CLOSED only when all applicable evidence is recorded:
1. exact current source SHA and caller/function/branch are identified;
2. caller is migrated to an explicit payment-owned port/capability;
3. PaymentContext or the narrowly approved entitlement-read context is captured once and propagated without generation_id;
4. every repository query/mutation scopes exact owner and payment identity as applicable;
5. transaction/UoW, locks, rowcount/CAS and rollback behavior are proven;
6. external Telegram calls occur outside DB transactions;
7. timeout/ambiguous result becomes UNKNOWN/review, not an automatic retry;
8. isolated unit/contract/integration and failure-injection tests pass;
9. SQLite/PostgreSQL parity passes where the path is supported;
10. reviewer records exact source lines, commit/blob SHAs and test IDs.

Allowed dispositions remain OPEN, MAPPED, IMPLEMENTED, VERIFIED, EXEMPT or BLOCKED as defined by G130. No row is VERIFIED in G132.

## 7. Dependencies and approval boundaries

Before source changes:
- explicit approval for each source file and function set;
- explicit approval for each new payment context/port/repository/adapter module;
- explicit DDL/migration approval for S-PAY and any startup migration separation;
- resolve owner decisions affecting payment retention, pending checkout, refund/support terms and account deletion handoff;
- preserve G34 and O-113 legal/owner signoff requirements;
- separate approval for isolated DB access and test execution.

No broad «Продолжай» approval is inferred. Existing restrictions on production, Neon/Infrlo, GitHub Actions, runtime tests, Telegram API, billing, PR merge/retarget/close and deployment remain unchanged.

## 8. Execution record

- Read G54 JSON from exact branch.
- Filtered 65 rows by `function_classification=PAYMENT`.
- Preserved original row IDs, callers, APIs, counts and table lists.
- Recomputed 74 direct call occurrences as sum of row `count`.
- No source/test/schema/DB/production changes and no test/API execution.

## 9. Next step

G133 should perform a focused static transaction review of the payment storage functions referenced by these 65 rows: map each function to its transaction, lock, expected-state predicates, rowcount checks, external-call boundary and uncertainty behavior. It must remain documentation-only until source/test permissions are separately granted.
