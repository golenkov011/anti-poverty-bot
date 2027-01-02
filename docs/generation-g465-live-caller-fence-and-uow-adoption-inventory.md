# G465 — Live caller fence and UoW adoption inventory

Date: 2026-12-29
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 11933de9c81354f003b2f23586157dfef5d4095a
Status: source-backed static inventory; documentation-only.
Related: G203–G207, G214, G341–G349, G457–G464.
Scope: inspect current runtime entrypoints and concrete storage/service paths for first-lock behavior, UoW use, direct storage bypasses and missing domain adapters. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

The current branch has a useful O203-05 foundation:
- active payment service paths generally acquire Authorization Fence before payment scope;
- consent, diagnostic progress, paid follow-up and reminder-setting UoW paths acquire the fence before sensitive user-data operations;
- account-close initiation commits a blocked fence before Telegram cancellation;
- payment inbox receipt-only paths are deliberately separate from entitlement mutation.

The application is not yet consistently migrated to the approved cross-context UoW model.

Critical remaining gaps:
1. /ask reserves and checks dispatch through USER_DATA, but provider invocation has no durable ExternalOperation RUNNING marker. Settlement still calls a legacy storage helper outside the fenced UoW.
2. Admin AI reconciliation still uses direct storage transactions without Authorization Fence.
3. Privacy revoke and account close still delete ai_requests and ai_usage, including evidence potentially needed after a provider invocation.
4. Reminder worker authorizes with a fenced read, then sends Telegram and advances legacy schedule rows through separate direct storage transactions. There is no durable occurrence lease/receipt/UNKNOWN state.
5. Legacy direct payment and user-data helpers remain in commercial_storage.py; complete caller closure is needed before claiming every mutation uses the fence.
6. PostgreSQL session lifecycle exists, but concrete PostgreSQL capability builders/domain adapters for the composed AI and user-data behavior are absent. PostgreSQL USER_DATA paths fail closed.

This is source-level risk inventory, not evidence of a production incident.

## 2. Source snapshot

All files were re-read from the active branch at parent 11933de9c81354f003b2f23586157dfef5d4095a.

| File | Blob SHA | Scope |
|---|---|---|
| commercial.py | 378d4abce44ebacb934621e87eede11be000097a | /ask, consent, paid follow-up, reminder worker and UoW handlers |
| bot.py | e962e46227b377bfe9b0511751ac7d0f7d8f497b | privacy revoke, account close, diagnostic lifecycle |
| commercial_storage.py | c54f0f7b7cc9a7c509678ff845f08cb102aa1abf | concrete SQLite storage, legacy direct helpers, account-close wrappers and AI tables |
| payment_confirmation_service.py | 9af22b100b3ce36e829b59d7502e14e412599a9f | Telegram payment inbox and fenced entitlement application |
| payment_intent_service.py | 65e53235918e159f8e91afc1e69f73a1a67ba5e7 | checkout/payment intent |
| payment_refund_service.py | 57d9381d61ea758ce7e55076e93cb2d431b32843 | fenced refund service |
| subscription_cancellation_service.py | b4b3a180a4481ec0916da826d9f22474cd1e5966 | fenced subscription cancellation |
| subscription_update_service.py | 2ad074096594ec023a3a69ae85325a03922d0c5f | subscription-update inbox and fenced application |
| sqlite_payment_capabilities.py | 453051a722053ef47c912ca121c6153322699671 | concrete SQLite Payment and USER_DATA capability builder |
| sqlite_user_data_capabilities.py | 4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4 | concrete SQLite user-data and lifecycle capabilities |
| transaction_uow.py | 3a3e417fcc79e1b6a903679839a2e17c51df3426 | purpose and capability Protocols |
| transaction_manager.py | ef934fd8fc6e466353b9788d2d3de1381ff8b031 | purpose-bound UoW composition |
| sqlite_transaction_session.py | 769bae2b7c0806917f346b78f807817c8a8647fc | SQLite one-connection transaction lifecycle |
| postgres_transaction_session.py | b1a713353d8bea847523b85c6d75e9037fa5b3a5 | PostgreSQL session lifecycle with injected capability builder |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | external AI provider call |

GenerationRepository, ProductRepository and ReminderQueueRepository remain Protocol-only contracts without concrete runtime adapters in the active source tree.

## 3. AI request and consent paths

### 3.1 Consent grant and revoke

- /ai_consent uses USER_DATA UoW, locks Authorization Fence first, then writes AI consent.
- /ai_revoke uses USER_DATA UoW, locks Authorization Fence first, then removes AI consent.
- /revoke_privacy calls revoke_privacy_consent(), which uses USER_DATA UoW and the lifecycle capability.

The first-lock behavior for these current consent handlers matches O203-05 at source level.

### 3.2 /ask live path

Current sequence in commercial.py:
1. Read privacy consent, AI consent, paid entitlement and completed profile in USER_DATA UoW after locking the fence.
2. Compute summary, estimate reserve and configured limits.
3. Reserve request through uow.ai_consent.reserve_ai_request() in USER_DATA UoW after locking the fence.
4. Reopen USER_DATA UoW, lock fence and call authorize_ai_dispatch().
5. Call external provider through answer_financial_question() outside the transaction.
6. Settle through settle_ai_request_by_id(), a legacy storage helper outside USER_DATA UoW and without Authorization Fence.
7. Reopen USER_DATA UoW, lock fence and call authorize_ai_answer_delivery().
8. Send Telegram answer outside the transaction.

Findings:
- Separate fence checks do not replace a durable invocation-start marker.
- authorize_ai_dispatch() returns a boolean after checking a reserved request; it does not persist RUNNING or a lease/fencing token.
- A revoke/close after the dispatch check but before provider call has no durable marker distinguishing not-started from potentially billable.
- Provider settlement does not acquire the fence first and is not composed atomically with ExternalOperation or project accounting.
- Delivery authorization is separate and happens after settlement, but answer delivery has no durable intent/receipt; Telegram send is direct.
- Current reserve combines user quota and project global limits in ai_usage, which is user-owned and deleted by lifecycle cleanup.

Required target:
- Move T1/T2 to AI_DISPATCH.
- Use canonical AI ExternalOperation and commit RUNNING before provider I/O.
- Move T3 to AI_EVIDENCE with exact operation evidence and project-owned accounting.
- Move T4 to AI_DELIVERY with durable delivery intent/receipt only if payload retention is separately approved.

### 3.3 Admin AI reconciliation

prepare_ai_request_reconciliation(), claim_ai_request_reconciliation() and reconcile_ai_request() open their own storage transactions.

No Authorization Fence-first USER_DATA/AI_EVIDENCE UoW is used in the reviewed admin reconciliation path. The row-local order was improved by G181/G198, but that does not make the path lifecycle-fenced.

Required target:
- admin authentication in handler before service entry;
- purpose-bound AI_EVIDENCE transaction;
- fence first, then exact request → confirmation → ExternalOperation → accounting resources;
- provider-verified evidence and operator attestation remain distinct types;
- blocked fence allows only exact evidence completion, not dispatch, consent or answer delivery.

## 4. Privacy revoke and account close

### 4.1 Privacy revoke

/revoke_privacy calls revoke_privacy_consent(), which opens USER_DATA UoW and transitions the fence through the lifecycle capability.

The current lifecycle deletion allowlist includes ai_consents, ai_usage and ai_requests. It deletes matching AI reconciliation confirmation rows before deleting the listed user tables. This is not sufficient for O203-03/G214: a request that crossed an invocation marker may still be billable and its minimum evidence must survive until resolved under the approved retention policy.

### 4.2 Account close

The active /delete_me handler:
1. Calls begin_account_close(), which commits ACCOUNT_CLOSE through USER_DATA UoW and the user fence.
2. Reads the exact active subscription and provider-chain state.
3. Performs any required Telegram cancellation through the fenced subscription-cancellation service, with provider I/O outside the transaction.
4. Calls finalize_account_close(), which re-locks the fence and invokes the lifecycle close capability with an exact cancellation receipt.

This sequencing correctly commits the blocked account-close fence before external Telegram cancellation.

Remaining gaps:
- Close lifecycle table allowlist still deletes ai_usage and ai_requests; it must first perform the approved minimal AI evidence handoff.
- The close subscription snapshot is a separate read after the fence commit. This is acceptable only as a read/revalidation input; payment mutations must continue to be blocked by the same fence.
- Older delete_account_data() remains in commercial_storage.py and directly deletes AI rows and updates subscription state through get_db() without first locking Authorization Fence or payment scope. The active /delete_me handler inspected here uses begin_account_close()/finalize_account_close(), not that legacy helper. Keep the helper until complete caller and test inventory proves it can be removed or fenced.

## 5. Payment and subscription mutation paths

### 5.1 Paths that follow fence-first in current service code

| Runtime service | Current order | Assessment |
|---|---|---|
| Payment confirmation application | Authorization Fence → payment scope → settlement | Matches O203-05 direction |
| Payment intent reserve/checkout | Authorization Fence → payment scope → intent capability | Matches O203-05 direction |
| Refund | Authorization Fence → payment scope → refund/ExternalOperation capability | Matches O203-05 direction |
| Subscription cancellation | Authorization Fence → payment scope → cancellation/ExternalOperation capability | Matches O203-05 direction |
| Subscription update application | Authorization Fence → payment scope → subscription update application | Matches O203-05 direction |
| Payment recovery | Dedicated fenced recovery UoW | Fence-first contract already approved and implemented source-only |

### 5.2 Receipt-only inbox paths

Payment event receive and Telegram subscription-update receive deliberately record minimal incoming evidence without entitlement mutation or payment activation. They do not need to acquire the user fence at receipt time; later application/finalization must acquire fence then payment scope and revalidate the event.

Do not add a fence to a receipt-only inbox merely for symmetry if doing so would prevent retaining delayed provider evidence after close.

### 5.3 Residual legacy payment paths

commercial_storage.py still contains older direct storage helpers that acquire payment_user_locks and mutate payment/subscription rows without a common Authorization Fence-first transaction. The new service modules use composed UoWs, but this audit has not established that every older helper is unreachable from all handlers, tests, scheduled jobs and maintenance scripts.

Complete exact callsite mapping for every direct helper before removal or behavior changes. Do not blanket-delete legacy helpers or modify payment paths in this documentation package.

## 6. Product, diagnostic and paid follow-up paths

Current USER_DATA UoW paths in bot.py and commercial.py generally:
- open one USER_DATA transaction;
- lock Authorization Fence first;
- use a typed capability for diagnostic progress, financial history, paid follow-up, expense breakdown or reminder settings;
- commit before formatting and Telegram delivery.

Examples observed include diagnostic progress reads/writes, /last_result, /cancel, paid plan/calendar/task mutations, progress snapshots, expense-related state and reminder settings.

This is consistent with the first-lock direction for those concrete SQLite capabilities.

Limitations:
- several legacy direct storage helpers remain defined and need complete caller mapping;
- generation/product repository modules are Protocol-only; their contracts are not evidence of live adapters;
- post-commit delivery helpers recheck consent in another UoW, but not every output has a durable delivery receipt;
- PostgreSQL USER_DATA capability construction is not implemented and fails closed.

## 7. Reminder worker

Reminder preferences:
- get_reminder_settings_uow() and update_reminder_settings_uow() use USER_DATA UoW and lock the fence first.

Active worker:
1. Reads due reminder IDs through direct get_db() helpers.
2. Calls authorize_paid_followup_delivery(), the current fenced authorization check.
3. Re-checks due state through separate direct read helpers.
4. Sends Telegram message outside a transaction.
5. Advances schedule through direct get_db() helper.
6. On send exception, it also advances/backoffs rather than recording a durable UNKNOWN receipt.

Task reminder flow similarly checks eligibility, obtains a consent-fenced snapshot, sends Telegram and advances schedule; after a send attempt error it advances/backoffs.

Findings:
- no durable occurrence claim/lease/fencing version is used by the active worker;
- no durable delivery intent or Telegram receipt/UNKNOWN state is recorded;
- due checks and schedule advancement are separate transactions from authorization and send;
- an ambiguous send is not recorded as UNKNOWN, so operators cannot distinguish confirmed delivery from uncertain delivery;
- current backoff reduces immediate duplicate attempts but is not a substitute for approved O203-04 state model.

ReminderQueueRepository is Protocol-only; no concrete runtime adapter was found in the active tree. Keep existing worker behavior unchanged until the reminder work package receives its own implementation approval.

## 8. Backend and transaction-manager adoption

### SQLite

- One private connection per UoW.
- Write UoWs use BEGIN IMMEDIATE; read-only UoWs use query_only.
- USER_DATA and Payment capability sets are concrete.
- The lock-order helper currently tracks only fence and payment user scope.
- Current USER_DATA AI capability still combines consent, legacy reserve, dispatch check and delivery authorization.

### PostgreSQL

- A PostgreSQL session lifecycle adapter exists and owns begin/commit/rollback/close.
- It receives an injected capability builder.
- No concrete PostgreSQL builder implementing the AI/UoW capabilities was found in the active source tree.
- The commercial storage helper explicitly fails closed for PostgreSQL USER_DATA lifecycle operations because that adapter is not implemented.
- Fake builder or session tests do not establish PostgreSQL domain adapter or lock-order parity.

## 9. Caller closure matrix

| Domain/path | Fence first now? | Same UoW for full domain mutation? | Remaining issue |
|---|---|---|---|
| AI consent grant/revoke | Yes | Yes for consent row | Consent methods remain bundled with legacy AI dispatch methods |
| AI reserve | Yes in current SQLite USER_DATA path | Partially | No project budget ledger or canonical ExternalOperation |
| AI invocation start | Fence checked | No durable marker | Dispatch authorization is only a boolean; provider call may be ambiguous |
| AI settlement | No | No | Legacy helper bypasses fence and canonical AI operation |
| AI admin reconciliation | No | Legacy transaction only | Needs AI_EVIDENCE purpose and exact fenced evidence |
| AI answer delivery | Yes for authorization | No durable delivery UoW | Direct Telegram send, no intent/receipt |
| Privacy revoke | Yes | Yes for current lifecycle deletion | Deletes unresolved AI evidence |
| Account close initiation | Yes | Yes | Correct fence-before-Telegram sequencing |
| Account close finalization | Yes | Yes | Deletes AI evidence; needs evidence handoff |
| Payment inbox receive | Not applicable | Receipt-only | Keep receive-only and entitlement application separate |
| Payment activation/intent | Yes in reviewed service paths | Yes | Legacy direct helper callsite closure remains |
| Refund/cancellation/recovery | Yes in reviewed service paths | Yes | PostgreSQL adapters/parity and complete legacy caller inventory remain |
| Product/diagnostic/paid follow-up | Yes in reviewed UoW paths | Yes for concrete SQLite capability paths | Protocol-only generation/product modules and legacy helpers remain |
| Reminder settings | Yes in UoW paths | Yes for settings | Worker delivery path is still legacy |
| Reminder send/advance | Fenced pre-send check only | No | No durable occurrence lease/receipt/UNKNOWN |

## 10. Required next work

1. G466 — exact legacy helper caller closure: enumerate every callsite of direct AI, payment, account deletion, product and reminder storage helpers across runtime modules, tests, scripts and scheduled jobs. Classify live, test-only, dead or uncertain. Do not remove anything.
2. G467 — AI legacy settlement/reconciliation migration boundary: specify how current /ask and admin reconciliation move to AI_DISPATCH/AI_EVIDENCE without losing unresolved rows; no code.
3. G468 — reminder worker adapter boundary: map current due-list/check/send/advance calls to O203-04 and identify minimum occurrence lease/receipt capabilities; no code.

After inventories, prepare separate source implementation approvals. No source/test/schema/DB work is authorized by this audit.

## 11. Non-actions

No application source or tests changed. No tests, compile, lint or Actions were run. No SQLite/PostgreSQL/Neon database was opened. No AI provider or Telegram API was called. No production, service, PR, merge or deployment action was performed.

**Conclusion:** active payment and user-data service paths have a useful fence-first foundation, but AI settlement/reconciliation, in-flight evidence retention and reminder delivery remain outside target UoW boundaries. The next step is exact legacy caller closure before any migration or cleanup.
