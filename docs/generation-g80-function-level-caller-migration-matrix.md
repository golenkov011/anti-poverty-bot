# G80 — function-level caller migration matrix

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический source mapping. Это план миграции вызовов, не разрешение на изменение application code или БД.

## 1. Источники и проверенные версии

- bot.py — e1e035661546697cdfb589c70104fbf21d64ebe9
- commercial.py — 09f496b1bf98b6ab05451ef1773a2513f8d98253
- commercial_storage.py — b0a823cebfc5ed294a3828258175a1f857768c2e
- storage.py — c09a051b452123071991cea517d53b124185d91b
- product_repository.py — e920f15e05565db017fa421f4a31a6594662b4b2
- generation_repository.py — 65d1228e717fc8f022f6c6a636aa6e601a45f9fc
- external_operation_repository.py — 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0
- reminder_repository.py — f32e4bdf562262ff705390bd94c5e53ce21717ab
- G79 — docs/generation-g79-cross-context-dependency-graph-and-critical-path.md, blob e1dc61ab7442a28ff9327aa59714f2256367c78d

## 2. Правило внедрения context

Для каждого пользовательского сценария целевая цепочка одна:

1. Handler validates private-chat/user identity and required command state.
2. Before any product read/write or external side effect, coordinator captures one immutable UserDataContext after validating current primary privacy consent and active generation.
3. The same context object is passed unchanged through handler → application service → repository UoW; no re-capture mid-operation.
4. Every write/read uses owner key derived from that context; no user_id-only product mutation remains in the migrated path.
5. Before Telegram/AI delivery of data-bearing content, coordinator revalidates the exact generation, consent version/state and relevant entitlement under the shared lifecycle fence.
6. If context is stale, closing, revoked, deleted or unverifiable, abort delivery and do not silently retry with a newly captured generation.

Payment operations are a separate bounded context: use exact user_id/payment scope and verified Telegram charge/chain evidence; do not attach product generation_id by default.

## 3. Diagnostic and product journey

| Existing function / callsite | Current behavior visible in source | Target owner | Required migration |
|---|---|---|---|
| bot.py:335 require_current_privacy_consent | checks current privacy consent for handler | ConsentGenerationCoordinator | return/validate immutable UserDataContext, not only bool; reject CLOSING/REPLAY_REQUIRED |
| bot.py:360 persist_progress | persists diagnostic FSM progress | ProductRepository | accept context and DiagnosticProgress; exact owner predicate includes generation |
| bot.py:451 cmd_start; 802 start_diag | starts/resumes diagnostic | Application service + C1/OPS1-F | capture context once after consent gate; do not attach old progress to a new generation without explicit migration policy |
| bot.py:907 process_number and p_income…p_stability at 936–1063 | diagnostic answer progression | ProductRepository | every progress/profile read/write receives same context; no user_id-only storage functions |
| commercial_storage.py:1634 finalize_diagnostic | one transaction saves profile, deletes progress, inserts snapshot, archives old tasks, creates new tasks/reminders/revision/link; retry inference uses profile/snapshot heuristics | ProductRepository + diagnostic receipt coordinator | replace heuristic retry with stable operation_id + HMAC fingerprint/key version + durable exact receipt; all rows generation-scoped |
| commercial_storage.py:1852 record_financial_snapshot | inserts snapshot by user_id | ProductRepository | merge into atomic finalization or context-bound snapshot UoW; no independent user_id-only writer |
| commercial_storage.py:1891 add_plan_tasks; 1964 list_tasks; 1974 complete_task; 2078 reschedule_task; 2289 carry_forward_archived_task | task lifecycle operations | ProductPlanRepository | context-bound owner key, exact plan/task relation and schedule event transaction |
| commercial_storage.py:1880 get_financial_snapshots; 2240 get_plan_history; 2228 get_plan_calendar; 2161 get_plan_adherence | product reads | ProductPlanRepository | generation predicate on every query/join; response delivery fenced after read |
| commercial.py:2824 show_plan; 2846 show_plan_calendar; 2914 show_plan_history; 2985 show_archived_plan_tasks; 3024 carry_archived_task; 3066 show_task_schedule_history; 3114 mark_task_done; 3178 reschedule_plan_task; 3292 show_progress | Telegram product handlers | ProductApplicationService | capture context at handler start; pass unchanged; final delivery fence before sending financial/task content |

### Diagnostic acceptance evidence
- Retry of same operation_id and same fingerprint returns exact stored receipt/result without a second snapshot or task set.
- Same operation_id with different payload/key version conflicts.
- A stale context cannot read or mutate a newer generation.
- A concurrent revoke/delete serializes against finalization; exactly one operation wins according to lifecycle state.
- No historical task or snapshot is silently assigned to a new generation.

## 4. Privacy revoke and account deletion

| Existing function / callsite | Current behavior visible in source | Target owner | Required migration |
|---|---|---|---|
| bot.py:536 cmd_revoke_privacy; 552 confirm_privacy_revoke | confirmation flow then revoke | LifecycleCoordinator + ConsentRepository | prepare durable operation, acquire shared user lifecycle fence, move generation to CLOSING, append revoke evidence, run bounded saga |
| commercial_storage.py:3245 revoke_privacy_consent | deletes privacy consent, diagnostic/product/reminder/AI data and payment intents/recovery rows in one user_id-based transaction | OPS1-C + C1 + P1/P2/AI1/PAY1 | decompose by bounded context; no direct cross-domain delete; retain required evidence; tombstone receipt before completion |
| bot.py:687 cmd_delete_me; 706 confirm_delete_me | confirmation flow then deletion and possible subscription handling | LifecycleCoordinator + DeletionLedger | capture exact target generation and deletion operation; separate payment retention/cancellation path |
| commercial_storage.py:3272 delete_account_data | deletes product/AI/consent/payment-intent data and marks subscription cancelled while retaining payment ledger | OPS1-C and domain repositories | replace monolithic delete with journaled steps; payment/subscription treatment follows approved legal retention and exact Telegram cancellation state |
| commercial_storage.py:2606 set_ai_consent; 2617 has_ai_consent; 2624 revoke_ai_consent | mutable ai_consents projection keyed by user_id | ConsentRepository | append-only grant/revoke evidence bound to generation and policy version; current projection derived from evidence |
| bot.py:335 require_current_privacy_consent | current consent bool gate | C1/OPS1-F | consent check and generation capture share same lifecycle fence as revoke/delete |

### Revoke/delete ordering invariants
1. Persist operation intent and acquire the shared per-user lifecycle mutex.
2. Mark exact generation CLOSING before accepting further product/AI/reminder work.
3. Append consent revoke/deletion evidence with policy version and immutable operation identity.
4. Block new reservations and deliveries; reconcile any in-flight external operation as confirmed, UNKNOWN or NEEDS_REVIEW.
5. Delete only the authorized generation-scoped product records; preserve payment/accounting/consent evidence according to approved policy.
6. Persist deletion ledger/tombstone receipt and verify postconditions.
7. On restore, replay tombstones before workers or data-bearing handlers start.

Current functions do not demonstrate this shared coordinator/ledger behavior; do not treat their existing transaction atomicity as equivalent.

## 5. Reminder settings, occurrence queue and delivery

| Existing function / callsite | Current behavior visible in source | Target owner | Required migration |
|---|---|---|---|
| commercial_storage.py:2379 get_reminder_settings; 2399 _upsert_reminder_settings; 2412 set_reminder_interval_hours; 2445 set_reminder_timezone; 2467 set_reminder_daily_time; 2489 set_reminders | settings stored in user_reminders keyed by user_id | ReminderSettingsRepository | settings carry owner context; validate timezone/time; revoke/delete fences writes |
| commercial_storage.py:2509 get_due_reminders; 2534 advance_reminder | global due scan and next-time update | ReminderQueueRepository | return generation-bound occurrence and durable lease; no user_id-only due queue |
| commercial_storage.py:2553 get_due_task_reminders; 2569 is_task_reminder_due; 2585 advance_task_reminder | task reminder due/check/advance | ReminderQueueRepository | task owner + generation + occurrence ID; exact CAS and lease fencing |
| commercial.py:3347 reminders | user command toggles reminders | ReminderApplicationService | capture context; subscription/consent policy; settings UoW |
| commercial.py:3601 reminder_worker | background worker sends reminder messages | ReminderDeliveryCoordinator + Gateway | claim durable lease; authorize exact context immediately before send; Telegram call outside transaction; receipt or DELIVERY_UNKNOWN |
| commercial_storage.py:32 init_commercial_db backfill | startup creates task_reminders for open tasks | P2 migration only | remove from startup; map only with task/generation proof; never send during backfill |

### Reminder acceptance evidence
- User preferences are separate from scheduled occurrences.
- Every due occurrence carries immutable context and stable occurrence ID.
- A lease expiration does not imply Telegram did not send.
- Ambiguous Telegram outcome becomes DELIVERY_UNKNOWN; no blind resend.
- Revocation/deletion between queue claim and send blocks final authorization.
- Worker cannot start until schema readiness and restore replay are complete.

## 6. AI request and provider side effects

| Existing function / callsite | Current behavior visible in source | Target owner | Required migration |
|---|---|---|---|
| commercial.py:3425 ai_consent; 3445 ai_revoke | user-facing AI consent commands | ConsentGenerationCoordinator | append grant/revoke evidence and serialize with AI request lifecycle |
| commercial_storage.py:2630 can_spend_ai_budget; 2649 record_ai_cost | reads aggregate monthly cost and increments user usage | GlobalProviderAccountingRepository | replace mutable aggregate-only model with budget bucket + append-only accounting events; independent of deletable user quota |
| commercial_storage.py:2661 begin_ai_request | reserves global/user quota and inserts ai_requests row in one transaction using period lock; user_id-only, no generation context | AIRequestCoordinator + quota/accounting repositories | stable operation_id; lifecycle mutex + consent/entitlement fence; reserve global budget and user generation quota atomically |
| commercial_storage.py:2724 _finish_ai_request; 2789 settle_ai_request_by_id; 2798 fail_ai_request_by_id | settles or releases reservation as settled/failed | AIRequestCoordinator | add provider-started/UNKNOWN states and exact provider evidence; never release unknown exposure |
| commercial.py:3451 ask_ai | user AI request handler | AIRequestCoordinator | immutable context capture; primary + AI consent + entitlement check; stable operation_id propagated to provider |
| AI provider adapter called from ask_ai | network side effect | AIProvider port + ExternalOperationRepository | provider call outside DB transaction; pre-provider and post-provider context fence; correlate provider response/usage with operation_id |
| ask_ai Telegram response | sends generated answer | DeliveryGateway + final generation fence | recheck same generation/consents before Telegram send; stale/revoked context => DELIVERY_BLOCKED |
| commercial.py admin AI reconciliation handlers 1562–1714 | operator review/reconcile existing request ledger | AI accounting reconciliation service | reconcile provider evidence to global accounting and user quota independently; do not let account deletion erase global spend evidence |

### AI acceptance evidence
- Provider call cannot begin without exact generation, privacy consent, AI consent, active entitlement and budget reservation.
- Revoke/delete racing with provider call is serialized at the lifecycle fence.
- Provider correlation ID is stable and present in request, external operation and accounting event.
- Timeout after provider start is UNKNOWN until authoritative reconciliation; no automatic retry.
- Final Telegram delivery is fenced after provider completion.
- Deleting a generation removes its quota projection only as approved; global provider spend remains.

## 7. Telegram Stars payment and subscription

| Existing function / callsite | Current behavior visible in source | Target owner | Required migration |
|---|---|---|---|
| commercial.py:560 _buy; 365 buy_plan_callback; 711 validate_pre_checkout | creates invoice and validates checkout | PaymentApplicationService + PAY1 | payment context only; exact user/payload/currency/amount/plan and checkout claim; no generation FK |
| commercial_storage.py:345 create_payment_intent; 419 claim_payment_intent_for_checkout | serializes per-user invoice/checkout claim with payment_user_locks | PaymentRepository | preserve exact payment-scope lock and idempotency; integrate external operation journal without coupling to product generation |
| commercial.py:788 successful_payment | receives Telegram Stars payment and processes event/entitlement | PaymentEventCoordinator | durable inbox first; exact charge identity; idempotent activation/reconciliation; no AI/product generation assumption |
| commercial_storage.py:517 activate_subscription | writes payment/entitlement/chain state | PaymentRepository | exact charge/payload/chain evidence, rowcount/CAS; keep entitlement as payment-derived projection |
| commercial_storage.py:1264 record_telegram_payment_event; 1379 mark_telegram_payment_event_processed | durable event inbox and processed marker | PaymentEventRepository | mark processed only after exact payment + entitlement + chain postconditions |
| commercial.py:1156 cancel_subscription; 1294 admin_refund; 1021/1073 chain cancellation; 1715+ payment reconciliation/recovery | Telegram API and operator workflows | PaymentOperationCoordinator + ExternalOperationRepository PAYMENT scope | exact charge/chain ID, UNKNOWN on uncertain API result, no blind retry, preserve audit/retention |
| commercial_storage.py:3297 mark_subscription_cancelled; 3345 sync_subscription_auto_renew; 3429+ refund state | local payment/chain state transitions | PaymentRepository | keep atomic exact matching and payment lock; no product generation context |

### Payment acceptance evidence
- Checkout and successful_payment events are idempotent by exact Telegram identifiers.
- No entitlement from an unverified or ambiguous invoice.
- Refund/cancellation external uncertainty remains pending/UNKNOWN and is reconciled against Telegram evidence.
- Deletion/revoke does not erase retained payment evidence or silently cancel recurring billing.
- No migration step calls Telegram API or grants entitlement.

## 8. Cross-cutting caller conversion order

| Sequence | Conversion | Why this order |
|---|---|---|
| 1 | C1 consent evidence + OPS1-F context/mutex | all product operations need one authoritative context and a fence against revoke/delete |
| 2 | P1 diagnostic/profile/snapshot/plan/task repository | core product data and stable finalization receipt |
| 3 | PAY1 payment event/chain repository | independent boundary can proceed in parallel after S0; do not bind to generation |
| 4 | P2 reminder settings/queue/delivery | depends on generation-bound tasks and consent/final send fence |
| 5 | AI1 request/accounting/provider/delivery | depends on consent, generation fence and independent external/accounting ledgers |
| 6 | OPS1-C revoke/delete/recovery saga | coordinates all concrete repositories and verifies cross-context postconditions |

## 9. Legacy API removal criteria

No current storage API is removed merely because a new Protocol exists. Each legacy function may be retired only after:

1. All production callsites are migrated and caller inventory is regenerated from exact branch source.
2. All tests/fixtures are migrated without deleting required regression coverage.
3. SQLite and PostgreSQL adapters pass the same contract suite.
4. Race/failure tests cover revoke/delete versus diagnostic, reminder, AI and payment boundaries.
5. No direct SQL/user_id-only product mutation remains in app handlers/workers.
6. Rollback and restore/tombstone replay evidence exists.
7. Owner explicitly approves the cutover and removal.

## 10. Current blockers and execution status

- G34 and D-01–D-10 remain OPEN; no owner approval inferred.
- Concrete SQLite/PostgreSQL generation, product, external-operation, reminder, consent and AI accounting adapters are not confirmed.
- This document is based on static source mapping; no tests or runtime behavior were verified.
- No code changes, DB connections, catalog/data reads, DDL/DML, migrations, tests, compile checks or Actions were performed.
- No production, Neon, Infrlo, Telegram, payment provider, AI provider, deployment, secret or PR workflow was touched.
- Old Infrlo SQLite data remains out of migration scope.
- Release remains NO-GO pending approvals, implementation, authorized isolated evidence, integration/regression tests, legal/payment/security gates and explicit owner Go.

## 11. Next safe package

G81: reconcile the caller inventory with all 140 rows / 156 direct storage calls in G54, assign each caller to its target bounded context and produce a measurable zero-legacy-call acceptance checklist. Static review only.
