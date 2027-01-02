# G260 — Operational Transaction Capability and Legacy Boundary Matrix

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only transaction-capability design; no implementation authorization.

## 1. Purpose

G260 translates G258/G259 into a transaction-capability matrix. It identifies which domain capabilities must share one connection/commit boundary, which current Protocols are insufficient, and which legacy high-level storage functions cannot be nested inside a future composed UoW.

The goal is not to invent one unrestricted mega-UoW. Each transaction receives only the capabilities needed for its purpose, while every user-scoped write/dispatch observes the approved UserAuthorizationFence-first rule.

## 2. Exact reviewed contract/source baseline

Branch: integration/final-diagnostic-polling-postgres-2026-12-21.

| File | Blob SHA |
|---|---|
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |

All contracts below are Protocols/pure contracts in the reviewed baseline. No concrete shared SQLite/PostgreSQL TransactionManager or adapter is wired into the runtime.

## 3. Current capability surface

### 3.1 transaction_uow.py

Current TransactionManager exposes:
- payment_unit_of_work(purpose): PaymentComposedUnitOfWork;
- readiness_unit_of_work(): ReadinessComposedUnitOfWork.

PaymentComposedUnitOfWork exposes:
- payment capability;
- restricted ExternalOperation capability.

It intentionally excludes product-generation locks, operational notification outboxes, broad queue scans and schema mutation/readiness methods. It does not expose UserAuthorizationFence or G34 lifecycle capability.

ReadinessComposedUnitOfWork exposes a genuinely read-only readiness query capability.

There is no operational_unit_of_work, no fence capability and no reminder dispatch capability in this Protocol.

### 3.2 Other repository Protocols

- ExternalOperationUnitOfWork: generic operation/audit/notification operations; exposes independent lock_product_context and lock_payment_scope paths, but no UserAuthorizationFence lock.
- GenerationUnitOfWork: generation-scoped operation and state transitions; no UserAuthorizationFence capability.
- ProductUnitOfWork: immutable UserDataContext-bound product writes; adapter is Protocol-only.
- ProductPlanUnitOfWork: plan/task/reminder projection methods; adapter is Protocol-only.
- ReminderQueueRepository: due occurrence/claim/authorization/delivery contract; no concrete runtime adapter.
- ReminderDeliveryGateway: async provider boundary contract; no runtime ExternalOperation composition.
- ExpenseBreakdownRepository and ReminderSettingsRepository: context-bound Protocols only.

The existence of a Protocol does not prove a concrete adapter, a shared database connection or atomic composition with another Protocol.

## 4. Transaction capability matrix

| Transaction purpose | Required capabilities in one transaction | Must be first / ordering | Must not be included |
|---|---|---|---|
| Read-only display / readiness | Read-only query capability only | No write fence lock required for pure display | Mutators, claim/lease, audit writes, provider dispatch |
| Consent or opt-in change | UserAuthorizationFence + exact consent/opt-in repository + minimal audit | UserAuthorizationFence first; version increment and consent/opt-in change commit together | Payment locks unless payment state changes; provider calls |
| G34 close initiation | UserAuthorizationFence + G34 generation/operation/step capability + close audit | Fence first; fence block/version and G34 ACTIVE→CLOSING intent in one commit | Telegram I/O; product cleanup before ledger receipt |
| Payment prepare/checkout/activation | UserAuthorizationFence + payment_user_locks + exact payment/intent/subscription/chain rows; ExternalOperation only when provider effect is involved | Fence first, then payment mutex, then payment-owned rows, then ExternalOperation/aliases/audit in the proven payment-local order | Hidden product-generation lock; nested legacy commits; provider call before RUNNING marker |
| Payment provider dispatch / cancellation / refund | UserAuthorizationFence + payment capability + one canonical ExternalOperation + exact subscription/payment evidence | Fence first; durable RUNNING and exact auth evidence commit before Telegram | G34 aggregate ownership of provider effect; duplicate payment journal; network inside transaction |
| AI reserve/authorize invocation | UserAuthorizationFence + AI accounting/period serialization + ai_requests/usage/evidence | Fence first; domain AI lock order then request/confirmation/usage order as proven | AI provider call inside transaction; answer delivery treated as settlement |
| AI outcome/settlement after invocation | Fence-first serialization as required + exact request/usage/evidence rows; preserve marker's original auth version | Lock fence first if shared user-scoped order requires it; do NOT require current dispatch_allowed when settling a previously committed RUNNING operation | Erasing unresolved evidence because fence is now blocked; new provider invocation |
| Reminder dispatch authorization | UserAuthorizationFence + optional G34 context + task/occurrence revision + canonical ExternalOperation | Fence first; verify task/occurrence; commit RUNNING and authorization evidence together | Independent reminder provider lease; separate reminder-only provider journal; Telegram inside transaction |
| Reminder provider outcome | Exact ExternalOperation token/fence + occurrence revision CAS + minimal receipt/schedule projection | Serialize through canonical fence/order; do not authorize a new send; preserve result even if authorization has since been revoked | Rewriting a newer schedule; blind resend |
| Product/diagnostic/task write | UserAuthorizationFence + applicable G34/product context + exact product/task repository | Fence first, then lifecycle context if required, then one product/task resource and domain rows | Payment locks unless payment state is involved; provider calls |
| Cross-context account-delete cancellation | UserAuthorizationFence + G34 lifecycle step + payment capability + ExternalOperation | Fence first; lifecycle/payment composition must use one explicit order and one connection; commit marker before Telegram | Payment-first legacy G170 ordering; nested Payment UoW inside G34 UoW; network in transaction |
| Lifecycle notification intent | G34 completion transaction + notification outbox intent | Fence/lifecycle order; intent written atomically with final lifecycle completion | Sending notification inside lifecycle transaction; notification retry re-running close steps |

The outcome/settlement rows are intentionally distinct from dispatch authorization. Once RUNNING has committed, later revoke/close must not erase the minimum evidence needed to determine what the provider did. A blocked current fence prevents new dispatch; it does not erase the obligation to settle or reconcile an already-started operation.

## 5. Required capability composition by workstream

### 5.1 Authorization fence primitive

Minimum required operations:
- lock/read exact per-user fence as the first user-scoped serialization resource;
- compare-and-set monotonic authorization_version;
- atomically mutate fence with the consent/opt-in/close state transition;
- assert dispatch allowed only while holding the fence lock;
- expose a read-only snapshot for diagnostics without granting mutation authority.

Do not expose a raw connection or a general-purpose unrestricted repository to handlers. A caller must not be able to acquire the fence after already acquiring a domain lock.

### 5.2 Payment

Current PaymentComposedUnitOfWork has payment and ExternalOperation capabilities but no fence. The approved target is an explicit fence-first composition while preserving payment-only domain isolation.

Required:
1. fence lock/version validation;
2. payment_user_locks;
3. exact payment/intent/subscription/chain rows in deterministic local order;
4. canonical ExternalOperation row/aliases when provider effect is involved;
5. exact audit/outbox writes;
6. one commit/rollback.

Do not silently add product-generation locks to PaymentComposedUnitOfWork. Account deletion needs a specifically designed cross-context transaction capability, not a hidden broadening of the payment capability.

### 5.3 AI accounting

Required transactions:
- consent mutation: fence + AI consent row + version increment;
- request reservation/authorization: fence + AI period/accounting serialization + request/usage reservation;
- invocation marker: fence + exact request state + durable provider invocation marker, committed before provider call;
- provider result settlement: preserve exact request/evidence and account for the original invocation even if the current fence is blocked;
- answer delivery: separate lifecycle and a fresh authorization decision; delivery failure must not trigger a second provider call.

The global project budget ledger, retention and deletion behavior remain subject to G208-G214 and legal decisions. G260 does not select quota counting semantics.

### 5.4 G34 lifecycle

Required transactions:
- close initiation: fence + generation ACTIVE→CLOSING + operation/step creation atomically;
- each lifecycle step: fence-first lifecycle state transition and step audit;
- ExternalOperation handoff: opaque reference only; canonical provider effect remains owned by ExternalOperation;
- ledger receipt and cleanup checkpoint: G34-owned transactions with exact idempotency/checkpoint semantics;
- finalization: generation CLOSED + lifecycle COMPLETED + notification intent in one transaction;
- notification delivery: separate worker and independent state.

G34-O1..O5 remain OPEN, so the exact state enum, retry, graph, notification and legacy APPLIED treatment are not frozen.

### 5.5 Reminder dispatch

Required authorization transaction:
- fence first;
- optional lifecycle/close check;
- current consent, entitlement and reminder opt-in;
- task state/revision when applicable;
- occurrence ID and schedule revision;
- canonical ExternalOperation lease/fencing token;
- durable RUNNING marker plus minimal authorization evidence;
- one commit.

Then Telegram outside the transaction. Outcome transaction records success/definitive failure/UNKNOWN with exact operation token and schedule CAS. No independent ReminderQueueRepository lease may compete with ExternalOperation's provider lease.

## 6. Legacy helpers that cannot be nested

The following existing high-level functions currently own their storage transactions (or are called as transaction-owning storage APIs) and must not be invoked from inside a future composed operational UoW without an explicitly approved connection-accepting refactor.

### Payment and subscription
- create_payment_intent
- claim_payment_intent_for_checkout
- activate_subscription
- record_confirmed_payment_for_review
- recover_confirmed_first_payment
- mark_telegram_payment_event_processed
- mark_telegram_subscription_chain_cancelled
- mark_subscription_cancelled
- sync_subscription_auto_renew
- mark_payment_refund_pending
- mark_payment_refunded
- recover_confirmed_renewal_payment
- reconcile_payment_event_as_processed

### AI and consent
- set_ai_consent / revoke_ai_consent
- begin_ai_request / _finish_ai_request
- settle_ai_request_by_id / fail_ai_request_by_id
- prepare_ai_request_reconciliation / claim_ai_request_reconciliation / reconcile_ai_request
- accept_privacy_consent / revoke_privacy_consent
- delete_account_data

### Product, tasks and reminders
- finalize_diagnostic / add_plan_tasks
- complete_task / reschedule_task / rebalance_overdue_tasks
- carry_forward_archived_task
- set_reminders / set_reminder_interval_hours / set_reminder_timezone / set_reminder_daily_time
- advance_reminder / advance_task_reminder
- save_progress / delete_progress / delete_user in storage.py
- save_expense_breakdown / delete_expense_breakdown

This list is a static boundary inventory, not a claim that every method has already been migrated or that all helper names are exhaustive. Before source work, each method must be checked for connection ownership, nested helper calls, commit points and backend-specific lock behavior.

## 7. Prohibited composition patterns

- Opening an operational UoW and calling a legacy helper that opens a second get_db() connection.
- Letting a helper commit independently before the outer transaction completes.
- Holding a DB transaction or lock across Telegram/AI network I/O.
- Acquiring payment_user_locks and then attempting to acquire UserAuthorizationFence.
- Acquiring G34/product generation locks inside the Payment-only UoW as a hidden side effect.
- Giving read-only readiness/query capability write methods.
- Giving ReminderQueueRepository an independent provider lease when ExternalOperation already owns the provider-effect lease.
- Treating a read-only pre-check as final authorization for a later mutation/send.
- Blocking evidence settlement for a previously committed RUNNING operation solely because the current fence is now blocked.
- Advancing a reminder schedule without exact occurrence/revision CAS after provider outcome.
- Letting G34 lifecycle retry directly invoke Telegram instead of using the canonical ExternalOperation gateway.

## 8. Required source-contract delta, not yet approved

Before implementation, an exact source packet must decide how to add:
- a UserAuthorizationFence repository/capability;
- fence-first composition to Payment UoW without broadening its domain surface;
- a narrow Operational/G34 close transaction capability for fence + lifecycle state;
- an AI accounting capability that shares the fence and preserves the existing AI request lock order;
- a ReminderDispatch capability that shares fence, occurrence/task revision and ExternalOperation RUNNING;
- connection-accepting repository methods so no nested get_db() helpers are used;
- a truly read-only readiness/query surface;
- one TransactionManager that guarantees one connection, one begin, one commit/rollback and deterministic close.

G260 intentionally does not choose final method signatures or create source changes. The exact API must be reconciled with complete callsite/lock proof and owner-approved implementation scope.

## 9. Acceptance and proof obligations

- G260-A01: every user-scoped mutation/dispatch acquires UserAuthorizationFence first.
- G260-A02: fence mutation and corresponding consent/opt-in/close mutation commit atomically.
- G260-A03: each UoW exposes only purpose-appropriate capabilities.
- G260-A04: Payment UoW stays free of hidden product-generation locks.
- G260-A05: G34 close initiation updates fence and lifecycle operation in one transaction.
- G260-A06: payment cancellation handoff uses one composed transaction for exact local outcome and lifecycle step result where required.
- G260-A07: AI request reservation/invocation marker/settlement are distinct transaction phases.
- G260-A08: already-started AI/Telegram effects can be reconciled after revoke/close without authorizing new effects.
- G260-A09: reminder RUNNING and authorization evidence commit atomically with exact occurrence/task revision.
- G260-A10: provider I/O occurs only after transaction close.
- G260-A11: no nested legacy get_db() helper or hidden independent commit.
- G260-A12: read-only readiness cannot mutate any domain state.
- G260-A13: SQLite/PostgreSQL transition parity and rollback.
- G260-A14: two-session PostgreSQL wait-for/deadlock tests cover all resource cycles.
- G260-A15: process crash/restart after every durable marker preserves recoverability.
- G260-A16: no duplicate active dispatcher during migration/cutover/rollback.

These are proposed acceptance gates. No tests were authored or run by G260.

## 10. Open owner/legal gates

- G34-O1..O5: OPEN.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10: OPEN.
- O-113-01..10: OPEN.
- R241-D01..D07: OPEN.
- O203-06 detailed AI quota semantics: OPEN.
- Global lock order: NOT PROVEN.
- Physical schema/migration: NOT APPROVED.
- Exact source/test permissions: NOT GRANTED.
- DB/Neon, provider, Actions and production permissions: NOT GRANTED.

## 11. Non-actions

G260 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.
