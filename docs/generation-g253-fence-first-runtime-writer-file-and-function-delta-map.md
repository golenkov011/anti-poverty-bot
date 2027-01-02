# G253 — Fence-First Runtime Writer File and Function Delta Map

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: source-free implementation planning map; no source approval.

## 1. Purpose

G253 turns G250–G252 into a file/function-level work map. It distinguishes:
- current runtime files that own the relevant behavior;
- pure contract files that already exist;
- new adapter/manager surfaces that do not yet exist in the reviewed runtime;
- exact areas requiring a fresh source fetch before an implementation request;
- dependencies and separate permission gates.

This map is not permission to edit any listed file. All source fingerprints must be refreshed before a future exact patch request.

## 2. Target architecture recap

Approved O246:
- per-user UserAuthorizationFence first;
- G34 remains separate;
- one generic ExternalOperation per provider effect;
- ReminderOccurrence owns schedule revision and references ExternalOperation;
- one canonical provider lease/fence;
- final authorization and RUNNING marker commit atomically;
- Telegram outside DB transaction;
- close/revoke precedence determined by which durable transition commits first;
- UNKNOWN is never blindly retried.

## 3. Current file ownership and candidate deltas

| File | Current responsibility | Candidate future delta | Status / caveat |
|---|---|---|---|
| New user_authorization_fence.py (candidate name) | None; no current exact symbol found in 24 root Python files | Pure DTOs, Protocol and typed transition results for fence | New file; exact module name not approved |
| transaction_uow.py | Transaction purpose/capability Protocols | Add narrow fence-first operational capability; preserve Payment and read-only isolation | Existing file; current manager is Protocol-only |
| external_operation.py | Pure generic operation model and identity/status contracts | Bind reminder operation metadata/evidence only if generic envelope can support it without domain leakage | Existing file; do not create reminder-only provider journal |
| external_operation_repository.py | Generic repository Protocol and contracts | Add operation methods needed for one canonical lease, RUNNING, receipt/evidence transitions | No concrete SQLite/PostgreSQL adapter wired |
| external_operation_coordinator.py | Generic coordinator; scoped OPERATIONAL path uses generation context/product lock | Add explicit fence-first orchestration entry point and canonical lease ownership | Must reconcile current lock_product_context behavior and G34 |
| reminder_repository.py | Pure ReminderOccurrence/ReminderQueueRepository Protocols and gateway | Add schedule_revision, occurrence supersession and operation reference; remove/avoid independent provider lease | Pure interface only; no SQL adapter |
| generation_models.py | Partial pure lifecycle/generation models | Bind optional lifecycle context into fence/dispatch snapshot without merging state machines | G34-O1..O5 remain open |
| generation_repository.py | Generation repository Protocol | Add lifecycle context locking capability only if exact G34 design requires it | No concrete adapter wired |
| commercial_storage.py | Legacy SQL and transaction-owning functions for payment, AI, tasks and reminders | Eventually add connection-accepting low-level methods or delegate to concrete repositories; migrate writers incrementally | Large high-risk file; no nested get_db/commit wrappers inside UoW |
| commercial.py | Active command handlers, payment routes, AI route and reminder worker | Replace legacy due/check/send/advance path with dispatcher; route task/payment operations through fence-first services | Runtime cutover only after adapters/tests; no current worker fence |
| bot.py | Diagnostic finalization, privacy revoke and account deletion handlers | Fence-first authorization/close transitions and durable G34 orchestration | Exact functions include p_stability/finalization, confirm_privacy_revoke, confirm_delete_me; refresh before patch |
| main.py | Startup/storage initialization, polling and reminder worker task startup | Wire concrete managers/adapters and a single controlled dispatcher; prevent legacy/new worker overlap | No concrete adapter currently wired; startup migration must remain separately controlled |
| storage.py | Diagnostic progress and SQLite/Postgres connection helper | Only change if TransactionManager must be extracted or legacy progress writers need fence composition | Existing get_db closes connection; no shared UoW; avoid broad rewrite |
| readiness_contracts.py | Readiness DTO and read-only Protocol | Add readiness for fence/ExternalOperation/reminder schema versions without writable capability | Existing readiness contracts; keep genuinely read-only |
| application_ports.py | Application service Protocols | Add only minimal fence-first application port if a real use case needs it | Refresh exact current content before any proposed edit |
| tests/test_external_operation*.py | P0 pure model/repository/coordinator/fake tests | Extend for canonical reminder operation mapping and fence capability after source contract freeze | Test authoring/execution separately approved |
| tests/test_transaction_uow_contracts.py | UoW capability contract tests | Verify fence-first ordering and Payment capability isolation | Test authoring/execution separately approved |
| tests/test_readiness_contracts.py | Readiness Protocol tests | Verify fence/occurrence schema readiness is read-only | Test authoring/execution separately approved |
| tests/test_commercial_storage.py | Existing SQLite task/reminder/payment/AI storage tests | Add transaction integration and legacy writer migration coverage | Do not modify without test approval |
| tests/test_postgres_integration.py | PostgreSQL integration tests | Two-session fence/close/payment/reminder race and backend parity | Requires separate isolated DB permission and test execution permission |

## 4. Function-level runtime work map

Function names below are taken from the previously reviewed branch source and G219/G220/G231/G233/G236/G238 evidence. Exact line numbers and source fingerprints must be re-fetched before any patch packet.

### 4.1 Fence transitions and close
- bot.py::confirm_privacy_revoke → commercial_storage.py::revoke_privacy_consent
- bot.py::confirm_delete_me → commercial_storage.py::get_subscription_for_cancellation / mark_subscription_cancelled / delete_account_data
- commercial.py::ai_revoke → commercial_storage.py consent revoke helper
- Required delta: acquire fence first, increment version in same transaction as consent/opt-out/close state change; preserve unresolved in-flight operation evidence.
- Constraint: privacy revoke must not implicitly cancel auto-renew; account delete uses G34; do not merge these flows.

### 4.2 AI
- commercial.py::ask_ai → commercial_storage.py::begin_ai_request / settle_ai_request_by_id / fail_ai_request_by_id
- commercial_storage.py::prepare_ai_request_reconciliation / reconcile_ai_request / _finish_ai_request
- Required delta: reservation/authorization and invocation marker must be separately explicit; fence version bound before provider dispatch; preserve request/usage evidence across revoke/close; response delivery remains separate.
- Constraint: keep current local AI request → confirmation → usage order unless full lock graph proves a safe change. Detailed quota semantics remain open.

### 4.3 Payments
- commercial.py checkout/pre-checkout/successful_payment/cancellation/refund handlers
- commercial_storage.py payment_user_locks and payment/intent/subscription/chain APIs
- Required delta: fence first, then payment_user_locks and payment rows; generic ExternalOperation owns Telegram invoice/cancel/refund effects as approved per operation identity; delayed payment after close is evidence/review if close fence wins.
- Constraint: no entitlement from unverified event; no blind retry after uncertain provider result; payment UoW must not acquire hidden G34/product lock.

### 4.4 Reminders
- commercial.py::reminder_worker
- commercial_storage.py due list, final eligibility, advance daily reminder, task reminder due/advance, reminder settings
- Required delta: read-only candidate scan; durable canonical operation claim; fence-first final authorization and RUNNING marker; Telegram outside transaction; typed outcome; occurrence revision CAS; UNKNOWN reconciliation.
- Constraint: one dispatcher authority; do not run legacy and new worker concurrently; no schedule advancement after pre-send failure or ambiguous outcome without exact evidence.

### 4.5 Task and plan mutations
- commercial.py::mark_task_done, reschedule_plan_task, show_plan_calendar, carry_archived_task, successful_payment plan rebuild
- commercial_storage.py::complete_task, reschedule_task, rebalance_overdue_tasks, carry_forward_archived_task, finalize_diagnostic, add_plan_tasks
- Required delta: fence-first mutation where user authorization or occurrence invalidation is affected; increment schedule revision or supersede due occurrences in the same transaction as task state change.
- Constraint: preserve existing task archive/carry-forward uniqueness and task reminder creation transaction.

## 5. Proposed work packages and dependencies

| Package | Scope | Depends on | Permission gate |
|---|---|---|---|
| WP-FENCE-PURE | New fence DTO/Protocol and typed results | O246; G251 | Exact source approval |
| WP-UOW-OP | Fence-first operational UoW capability; preserve Payment/readiness | G215 lock proof, G34 contract | Exact source approval |
| WP-EXTOP-REM | One canonical ExternalOperation mapping for reminder send | O150, G148, O246, G245 | Exact source approval |
| WP-REM-PERSIST | Reminder occurrence revision + concrete adapters | WP-FENCE-PURE, WP-UOW-OP, WP-EXTOP-REM; R241 decisions | Separate schema + source approval |
| WP-PAY-FENCE | Compose fence with payment mutex and account-close precedence | WP-UOW-OP, G34 decisions, D-04 | Separate source + schema approval |
| WP-AI-FENCE | Fence AI reservation/dispatch/revoke/close evidence | WP-UOW-OP, D-05, quota decision, G34 | Separate source + schema approval |
| WP-TASK-FENCE | Fence task/plan writers and invalidate reminder occurrence revisions | WP-REM-PERSIST, G34 | Separate source approval |
| WP-RUNTIME | Wire new dispatcher and remove legacy worker overlap | all above + tests | Explicit runtime/production approval |

## 6. Required fresh-source preflight before any future patch

For every proposed patch:
1. Fetch exact current file from target branch.
2. Record blob SHA and exact function body/related callers.
3. Search every caller and direct SQL writer.
4. Confirm no intervening commit changed the baseline.
5. Define exact file list and allowed functions/sections.
6. Define non-goals and forbidden side effects.
7. Provide acceptance tests and rollback plan.
8. Obtain explicit owner approval for that exact scope.

A prior approval for one source function or another work package does not transfer to these packages.

## 7. Unresolved blockers

- G34-O1..O5: OPEN.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10: OPEN.
- O-113-01..10: OPEN.
- R241-D01..D07: OPEN.
- Global lock order: NOT PROVEN.
- Concrete fence/operational UoW/ExternalOperation/reminder adapters: NOT IMPLEMENTED in reviewed runtime.
- Exact schema and migration: NOT APPROVED.
- Exact source/test changes: NOT APPROVED.
- Production rollout: NOT APPROVED.

## 8. Non-actions

G253 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

## 9. Next safe step

G254 should consolidate the remaining owner decisions into a critical-path decision packet and identify which decisions can be parallelized. Continue documentation/static analysis only; request exact implementation permissions only when a fully bounded patch packet is ready.
