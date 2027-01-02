# G466 — Legacy storage-helper caller closure

Date: 2026-12-29
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: fb9f1543d72b613faaf04862f8b84854c6f0f938
Status: targeted exact symbol/callsite inventory; documentation-only.
Related: G445–G465, especially G457, G459, G462 and G465.
Scope: scan all 113 Python files present in the active branch tree for selected AI, payment, lifecycle, reminder and product storage-helper symbols; classify live runtime references versus test-only/legacy references. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

The named legacy helper callsites now fall into three clear groups:

1. **Live runtime bypasses that need migration or a separate reviewed decision:**
   - AI settlement and failed-reservation release from /ask still call legacy storage helpers.
   - Admin AI reconciliation still calls direct storage functions.
   - The /refund path may create an orphan refund-only payment row through a direct helper that acquires payment_user_locks but not Authorization Fence.
   - The reminder worker still uses direct due-list/check/advance helpers around Telegram sends.

2. **Live runtime paths already using the approved fence-first UoW direction:**
   - payment confirmation application, intent/checkout, refund dispatch, subscription cancellation/update, payment recovery and premium-plan creation;
   - privacy revoke and account-close initiation/finalization;
   - diagnostic and paid-follow-up mutations;
   - reminder preference updates.

3. **Legacy functions still referenced by tests but with no direct callsite found in the inspected runtime modules:**
   - activate_subscription;
   - mark_subscription_cancelled;
   - sync_subscription_auto_renew;
   - begin_ai_request and aggregate-only reserve_ai_request;
   - delete_account_data;
   - direct reminder preference helpers and several older reminder read helpers.

Do not remove the third group yet. The tests themselves still exercise these functions, and the next test window must establish the exact migration and compatibility boundary.

## 2. Scan scope and method

- Active branch HEAD before this document: fb9f1543d72b613faaf04862f8b84854c6f0f938.
- Total Python files in the recursive repository tree: 113.
- All 113 Python files were scanned for the selected symbol set.
- Runtime entrypoints and service modules were then re-read at exact file/line ranges for every material hit.
- Tests and test fixtures were included in the symbol scan.
- This is a static text/callsite inventory. It cannot prove the absence of dynamic imports, reflection, generated code, external platform scripts or non-Python callers.
- No tests or runtime execution were performed.

## 3. Live runtime callsites

### 3.1 AI

| Helper/capability | Live callsite | Current boundary | Classification |
|---|---|---|---|
| USER_DATA reserve_ai_request | commercial.py /ask, around line 4170 | Fence first; reservation still uses legacy AI fields in USER_DATA | Partial migration; no canonical AI ExternalOperation/project ledger |
| fail_ai_request_by_id | commercial.py /ask, around line 4200 | Direct storage helper after dispatch denial | Legacy release path; must be replaced with proof-bound not-started release |
| settle_ai_request_by_id | commercial.py /ask, around line 4224 | Direct storage helper after provider call | P0 migration; no fence-first AI_EVIDENCE UoW |
| prepare_ai_request_reconciliation | commercial.py admin command, around line 1962 | Direct storage transaction | P0 migration; no Authorization Fence |
| claim_ai_request_reconciliation | commercial.py admin command, around line 2015 | Direct storage transaction | P0 migration; no Authorization Fence |
| reconcile_ai_request | commercial.py admin command, around line 2031 | Direct storage transaction | P0 migration; no AI_EVIDENCE UoW |
| revoke_privacy_consent | bot.py, around line 578 | Wrapper opens USER_DATA UoW and locks fence | Fence-first, but lifecycle cleanup still deletes AI request/usage evidence |
| begin_account_close / finalize_account_close | bot.py, around lines 768 and 835 | Wrappers use USER_DATA UoW and blocked fence | Fence-first, but close cleanup still deletes AI evidence |

The active /ask path does not call the legacy begin_ai_request() function. It uses the USER_DATA AI capability to reserve. The active path does call legacy settlement/release helpers and therefore remains only partially migrated.

The admin AI reconciliation handlers directly call the legacy prepare/claim/reconcile functions. They must move together to AI_EVIDENCE; changing only /ask would not close the admin race.

### 3.2 Payment and subscription

| Helper/service | Live callsite | Current boundary | Classification |
|---|---|---|---|
| record_orphan_star_payment_for_refund | commercial.py /refund, around line 1637 | Direct helper; acquires payment_user_locks, not Authorization Fence | Residual live P1 bypass before fenced refund dispatch |
| recover_confirmed_first_payment | commercial.py admin recovery | Dedicated PAYMENT_RECOVERY UoW; fence then payment scope | Already fence-first |
| recover_confirmed_renewal_payment | commercial.py admin recovery | Dedicated PAYMENT_RECOVERY UoW; fence then payment scope | Already fence-first |
| create_premium_plan_for_payment | commercial.py paid-plan creation | PAYMENT FINALIZE UoW; fence then payment scope | Already fence-first |
| reserve/start/finish payment invoice operation | commercial.py checkout flow | Payment service UoWs | Already fence-first |
| record_telegram_payment_event | commercial.py successful-payment handler | Receipt-only inbox; no entitlement mutation | Intentionally exempt at receipt stage |
| settle_telegram_payment_event | commercial.py successful-payment handler | Fence then payment scope before entitlement application | Already fence-first |
| apply_subscription_update | commercial.py Telegram subscription update | Fence then payment scope | Already fence-first |
| execute_subscription_cancellation | bot.py account close / admin cancellation | Fence then payment scope; network outside transaction | Already fence-first |

The orphan-payment helper is the notable live exception. It is called only after a Telegram-history verification attempt in /refund, but it writes the refund-only local payment marker through a legacy transaction. The subsequent refund service is fenced. This audit does not authorize changing or blocking the helper; it must receive a narrow reviewed migration because the payment evidence still needs to be retained after close.

### 3.3 Reminder delivery

Live worker references in commercial.py:
- get_due_reminders();
- is_reminder_due();
- advance_reminder();
- get_due_task_reminder_candidates();
- get_task_reminder_delivery_snapshot();
- advance_task_reminder().

The current worker does a fenced paid-delivery authorization, then separate direct due reads, Telegram send and direct schedule advancement. On a send exception it advances/backoffs rather than persisting a delivery UNKNOWN receipt.

This is a live legacy path, not a dead helper. It is the exact O203-04/G468 migration target.

### 3.4 Product and diagnostic

- finalize_diagnostic() is a live bot path and routes through the USER_DATA diagnostic-finalization capability.
- paid follow-up, diagnostic progress, financial history, expense breakdown and reminder settings use fence-first USER_DATA capabilities in the reviewed handlers.
- create_premium_plan_for_payment() is a live payment-owned operation and uses the fenced Payment UoW.
- GenerationRepository, ProductRepository and ReminderQueueRepository are still Protocol contracts; no concrete runtime adapter is established merely by their presence.

## 4. Legacy/test-only helper references

The following helper definitions are still exercised by tests, but no direct callsite was found in the reviewed runtime entrypoint/service modules:

| Helper | Test references | Runtime finding |
|---|---|---|
| activate_subscription | test_commercial_storage.py, test_payment_event_finalization.py, test_postgres_integration.py | No active service/handler call found; legacy helper remains defined |
| mark_subscription_cancelled | test_commercial_storage.py, test_postgres_integration.py | No active service/handler call found |
| sync_subscription_auto_renew | test_commercial_storage.py, test_postgres_integration.py | No active service/handler call found |
| begin_ai_request | test_commercial_storage.py, test_postgres_integration.py | No active /ask call found; /ask uses USER_DATA reserve capability |
| reserve_ai_request (aggregate-only API) | test_commercial_storage.py, test_postgres_integration.py | No active runtime call found |
| delete_account_data | test_commercial_storage.py, test_postgres_integration.py and older bot-handler test fixtures | Current /delete_me path uses begin_account_close/finalize_account_close; no active direct call found |
| set_reminders and older interval/timezone helpers | test_commercial_storage.py, test_postgres_integration.py, handler test fixtures | Current handler uses update_reminder_settings_uow; no direct live call found |
| get_due_task_reminders / is_task_reminder_due | test_commercial_storage.py, test_postgres_integration.py | Active worker uses identifier-only candidates plus fenced snapshot instead |

These functions are not declared safe or dead. They remain callable and tests rely on their historical semantics. Remove or alter them only after a separate caller/test migration decision.

### Test seam drift

The scan found older test seams that no longer match current runtime imports/flows:
- test_bot_handlers.py still monkeypatches bot_module.delete_account_data, while current bot.py imports begin_account_close/finalize_account_close and its active handler uses those wrappers.
- test_commercial_privacy_gate.py still monkeypatches begin_ai_request, while current /ask reserves through USER_DATA AI capability.
- test_commercial_handlers.py tests the direct AI reconciliation helpers and legacy reminder worker behavior.
- test_commercial_storage.py and test_postgres_integration.py intentionally exercise broad legacy storage APIs, including helper functions not used by current handlers.

This may represent stale fixtures or retained compatibility coverage. No conclusion about test pass/fail is made because tests were not run.

## 5. Residual live bypass priority

| Priority | Path | Why it matters | Target |
|---|---|---|---|
| P0 | /ask settlement and release helpers | Can settle/release outside fence and canonical operation; no durable invocation marker | AI_EVIDENCE + AI_DISPATCH |
| P0 | Admin AI prepare/claim/reconcile | Direct transaction without fence; operator evidence must be scoped and typed | AI_EVIDENCE |
| P0 | Revoke/close AI cleanup | Deletes unresolved request/usage/confirmation evidence | Evidence handoff before permitted cleanup |
| P1 | /refund orphan payment marker | Writes payment ledger under payment mutex only, not the approved first fence | Narrow fenced payment-evidence capability |
| P1 | Reminder worker | No occurrence lease, durable delivery receipt or UNKNOWN outcome | Reminder queue/receipt adapter |
| P2 | Legacy test-only payment/AI/reminder helpers | Could be reintroduced by future callers; test seams may be stale | Deprecation plan after caller proof |

## 6. Safe migration order

1. Preserve all legacy helpers until their callsites and tests are migrated.
2. Implement AI_DISPATCH and AI_EVIDENCE contracts before changing /ask or admin reconciliation.
3. Add evidence-preserving revoke/close handoff before removing or moving AI request rows.
4. Migrate /refund orphan recording through a narrow fence-first payment evidence operation; keep inbox receipt-only semantics unchanged.
5. Implement reminder occurrence lease/receipt/UNKNOWN before replacing the active worker.
6. Only then deprecate unused legacy APIs and update test fixtures.
7. Run focused tests on exact candidate commit after Actions quota and test permission are rechecked. Do not claim test status from static scans.

## 7. Non-actions

No application source or tests changed. No tests, compile, lint or Actions were run. No SQLite/PostgreSQL/Neon database was opened. No AI provider or Telegram API was called. No production, service, PR, merge or deployment action was performed.

**Conclusion:** the active live bypasses are now isolated to AI settlement/reconciliation, orphan refund-only recording and reminder delivery. The remaining direct payment/AI/delete/preference helpers are test-only or legacy surfaces in the scanned Python tree and must be retained until a deliberate deprecation gate closes them.
