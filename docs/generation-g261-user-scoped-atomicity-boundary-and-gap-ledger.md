# G261 — User-Scoped Atomicity Boundary and Split-Transaction Gap Ledger

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: read-only static transaction-boundary audit; no implementation authorization.

## 1. Purpose

G261 records, for each major user-scoped workflow, which state changes are currently committed together, which effects are separated across transactions/network calls, and which target changes are required by the approved UserAuthorizationFence / G34 / ExternalOperation architecture.

This document is a source-based gap ledger, not a claim that the target transactions exist. The current source remains the exact baseline recorded in G257/G259/G260.

## 2. Governing invariants

- UserAuthorizationFence is the first serialization point for user-scoped mutation or new provider dispatch.
- The fence version/state change commits atomically with the consent, opt-in or close transition it protects.
- A provider call is permitted only after a durable ExternalOperation RUNNING marker and its authorization evidence have committed.
- No network call occurs while a database transaction/lock is held.
- Once RUNNING has committed, later revoke/close does not erase the minimum evidence required to settle/reconcile that in-flight effect.
- One generic ExternalOperation owns provider identity, lease/fencing, invocation marker, provider outcome and audit.
- G34 owns lifecycle steps, ledger receipt, cleanup checkpoints and final close state.
- Outcome settlement is not a new dispatch authorization. A blocked current fence prevents new effects but must not erase or strand an already-started operation.
- Existing legacy storage functions own their own transactions and cannot be nested inside a composed UoW.

## 3. Workflow atomicity matrix

| Workflow | Current committed unit(s) | Current split / gap | Required target atomicity |
|---|---|---|---|
| Privacy consent acceptance | accept_privacy_consent writes privacy acceptance in its own storage transaction | No UserAuthorizationFence version increment is coupled to consent acceptance | Fence version + consent record + minimal audit in one transaction |
| Privacy revoke | revoke_privacy_consent performs user-data cleanup in a storage transaction | No prior durable fence/close intent; cleanup is not gated by G34 ledger receipt; in-flight AI evidence may be deleted | Fence block/version + G34 close intent first; preserve required in-flight evidence; ledger receipt before bounded cleanup |
| AI consent grant/revoke | set_ai_consent / revoke_ai_consent write consent row independently | No common fence with /ask reservation, provider invocation or answer delivery | Fence version + AI consent mutation atomically; /ask revalidates under same fence at reservation and invocation marker |
| AI request reservation | begin_ai_request updates ai_usage and inserts ai_requests within its storage transaction | No durable invocation-start marker; no UserAuthorizationFence; project-wide budget is derived from user-owned usage rows | Fence + AI period/accounting serialization + reservation/request record; separate durable invocation marker before provider call |
| AI provider invocation | Provider is called after reservation transaction | Reservation does not prove provider call began; all provider exceptions treated as ambiguous in current path | Commit ExternalOperation/AI invocation marker and exact authorization evidence; then call provider outside transaction |
| AI provider settlement | settle_ai_request_by_id / failure/reconciliation updates request and usage in storage transactions | Separate from consent revoke/delete; user data deletion can remove unresolved evidence; answer delivery has no durable state | Preserve original request/invocation evidence; settle exact outcome in new transaction; independent answer-delivery state and fresh authorization |
| Payment invoice creation | payment intent created/claimed before Telegram create_invoice_link; intent state updated on known failure | Telegram invoice-link creation is not owned by canonical ExternalOperation in current runtime; timeout ambiguity is handled as pending, not unified operation receipt | Fence + payment intent + canonical ExternalOperation prepare/marker before invoice API; API outside transaction; outcome persisted/reconciled |
| successful_payment | inbound event is recorded; activation/payment/intent/subscription/chain writes occur through payment storage transaction(s); inbox finalization follows activation | Payment entitlement and event processed state are not one shared transaction; delayed paid event after account close has no fence precedence | Fence + exact payment activation + ExternalOperation/inbox evidence as designed; delayed post-close event becomes evidence/review, not automatic entitlement |
| User auto-renew cancellation | read exact subscription; Telegram edit; then local mark_subscription_cancelled transaction | Provider effect and local synchronization are separated; no durable RUNNING ExternalOperation marker | Fence + exact payment identity + ExternalOperation RUNNING commit; Telegram outside; verified result + subscription/chain sync + operation outcome atomically |
| Admin chain cancellation | confirmation claim; Telegram edit; local chain/subscription update and confirmation finish | Provider operation and local confirmation state can split; no single canonical ExternalOperation gateway | Same provider-effect identity as user/account-delete cancellation; one marker and evidence-based reconciliation |
| Refund | refund_pending and related local state; optional auto-renew cancellation; Telegram refund; final local mark refunded | Multi-step saga spans transactions and provider calls; cancellation/refund require distinct effects; uncertain result must not be repeated | Two correlated ExternalOperations under one workflow; reserve identities before first provider effect; each RUNNING marker and outcome separately durable; no blind retry |
| Account deletion | Telegram auto-renew cancellation → local cancellation sync → delete_account_data cleanup | No G34 close intent, shared fence, deletion-ledger receipt, cleanup checkpoint or ExternalOperation correlation; payment update path does not share the close boundary | Fence + G34 close operation first; ExternalOperation cancellation handoff; verified ledger receipt; bounded cleanup/checkpoint; postconditions and final CLOSED |
| Diagnostic progress | save_progress / delete_progress each own storage transaction | Progress writes and finalization are not serialized against close/revoke by a common fence | Fence + generation-scoped progress transaction; reject stale context after close |
| Diagnostic finalization | finalize_diagnostic commits profile/snapshot/task replacement/reminder changes/plan revision/link together | Good domain atomicity, but no UserAuthorizationFence/G34 generation check shared with progress and close | Fence first + immutable generation context + existing atomic product finalization in one UoW |
| Task completion | complete_task changes task state and disables task reminder in one transaction | No fence; concurrent reminder worker can pass earlier eligibility read and send stale occurrence | Fence + task state/revision + occurrence invalidation in one transaction |
| Task reschedule/rebalance | task due date, schedule event and reminder next_at are updated transactionally | No fence; worker outcome can race and overwrite newer schedule without occurrence revision CAS | Fence + task revision + occurrence revision CAS; provider outcome may update only the exact old occurrence |
| Carry-forward archived task | successor task and task_reminders row inserted in one transaction; partial unique index prevents duplicate successor in source DDL | No fence/close serialization; two-session winner/loser and orphan-reminder behavior unverified | Fence + source task ownership/state + unique successor + reminder row in one transaction; race-tested |
| Reminder opt-in/off and settings | parent user_reminders settings are updated in storage transactions | No fence version increment; worker may act on a prior settings read | Fence version + opt-in/disable/settings change atomically; dispatch rechecks exact version |
| Reminder delivery | due read → consent/subscription check → Telegram send → schedule advance | No durable occurrence lease, no ExternalOperation RUNNING marker, no shared fence; timeout and process crash are ambiguous | Fence + consent/entitlement/opt-in/task/occurrence validation + RUNNING marker atomically; Telegram outside; outcome receipt/UNKNOWN and schedule CAS in a later transaction |

## 4. Important distinction: current atomicity vs target atomicity

Some current domain operations are already locally atomic:
- diagnostic finalization groups profile, snapshot, task replacement, reminder rows and plan revision;
- task completion groups task status and task-reminder disable;
- task reschedule groups due-date update, schedule event and reminder timing;
- task carry-forward groups successor task and reminder insertion;
- payment activation groups the relevant payment/intent/subscription/chain writes under payment serialization;
- AI request reservation groups its usage reservation and request row.

These local transactions are positive controls. They do not establish cross-context authorization safety because the UserAuthorizationFence is not part of them and they do not share one transaction with a competing revoke/close/dispatch path.

Do not break these local atomic units when introducing the fence. Extend/combine them through explicit connection-accepting repositories and a purpose-scoped UoW, rather than wrapping legacy functions that independently open and commit.

## 5. Provider-boundary requirements

### Telegram cancellation/refund
- Prepare canonical operation identity and durable intent.
- Commit RUNNING plus exact authorization/fencing evidence.
- Call Telegram outside transaction.
- Persist confirmed outcome or UNKNOWN.
- If local outcome commit fails after Telegram may have accepted, reconcile exact provider evidence; never blindly repeat.
- Cancellation and refund are distinct provider effects and must remain distinct ExternalOperations correlated by workflow_id.

### AI provider
- Reserve quota/cost separately from proving invocation began.
- Commit invocation marker and exact authorization version before provider call.
- Call provider outside transaction.
- Preserve ambiguous result and minimum accounting evidence after revoke/delete.
- Settle provider accounting independently from Telegram answer delivery.
- A later revoke suppresses new provider dispatch and answer delivery as applicable; it does not erase an already-started potentially billable operation.

### Reminder delivery
- Candidate due scan is read-only and non-authoritative.
- Final dispatch transaction revalidates current fence, consent, entitlement, opt-in, task revision and occurrence revision.
- RUNNING marker and authorization evidence commit together.
- Telegram call occurs after commit.
- Ambiguous result is UNKNOWN and never blindly resent.
- Receipt for an old occurrence must not overwrite a newer schedule revision.

## 6. Cross-context atomicity requirements

### 6.1 Fence and domain state
Every authorization mutation must increment the monotonic fence version in the same transaction as the consent/opt-in/close state change. A separate commit before/after the domain mutation would create a gap in which a dispatcher could observe inconsistent authorization.

### 6.2 Close and lifecycle
G34 close initiation must atomically:
- lock UserAuthorizationFence first;
- set dispatch blocked / increment authorization version;
- create immutable lifecycle operation and initial step;
- change generation ACTIVE→CLOSING;
- write the required audit evidence.

No destructive cleanup is permitted until the exact deletion-ledger receipt is verified under the approved procedure.

### 6.3 Provider invocation and evidence
The transaction that commits ExternalOperation RUNNING must also bind the current authorization version and the exact domain identity (payment effect, AI request or reminder occurrence). The provider call happens only after commit.

### 6.4 Outcome after invalidation
If revoke/close wins before RUNNING, no provider call occurs. If RUNNING wins first, the operation must remain reconcilable after revoke/close. The current blocked fence does not authorize another send, but it cannot erase or prevent evidence settlement for the existing operation.

## 7. Lock-order and transaction proof still required

The matrix does not prove a global lock order. Before implementation:
- enumerate every SQL row, advisory lock, payment mutex, unique-index conflict and transaction boundary;
- prove UserAuthorizationFence is acquired first wherever required;
- reconcile G34 lifecycle row and Payment UoW composition;
- preserve AI request → confirmation → usage order where applicable;
- ensure no reverse acquisition exists in deletion, settlement, task and reminder writers;
- verify exact order with independent PostgreSQL sessions;
- test SQLite parity separately;
- verify crash and rollback after every durable marker.

The earlier G170 payment-first candidate order is superseded by approved O246 fence-first precedence, but the complete replacement order remains NOT PROVEN.

## 8. G261 findings

- G261-F01 HIGH: current workflows contain locally atomic domain transactions but no shared UserAuthorizationFence boundary.
- G261-F02 HIGH: account deletion is not a durable G34 close saga and can race with payment activation/cancellation.
- G261-F03 HIGH: AI consent/revoke, reservation, provider invocation and answer delivery are separate lifecycle concerns without a common durable fence/marker.
- G261-F04 HIGH: reminder dispatch has no durable occurrence/provider marker and can race with task/revoke/close mutations.
- G261-F05 HIGH: payment provider effects and local finalization are not yet integrated with the canonical ExternalOperation adapter.
- G261-F06 MEDIUM: invoice-link creation and refund/cancellation are distinct provider effects with different ambiguity/recovery needs; one generic mechanism must support both without collapsing identities.
- G261-F07 MEDIUM: current task/product local atomicity should be preserved during migration, not replaced by a series of smaller commits.
- G261-F08 MEDIUM: the callsite manifest remains unvalidated against current commercial.py; this ledger is bounded by the fetched source set.

## 9. Next documentation-only step

G262 should convert G258-G261 into one dependency-ordered transaction implementation backlog with:
- atomicity slices and exact participating source modules;
- required connection-accepting repository methods;
- adapter/schema dependencies;
- test and failure-injection evidence;
- separate owner/source/schema/test/DB/runtime permission gates.

No source or test edits are implied.

## 10. Non-actions and permission boundary

G261 is documentation-only:
- no source/test file changed or authored;
- no tests or compile run;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241 reminder product decisions and detailed O203-06 quota semantics remain open. Exact source, test, schema, database and production permissions remain not granted.
