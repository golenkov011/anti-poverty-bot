# G200 — AI Cost, Consent Revocation and Account-Deletion Consequence Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Source baseline:** commercial.py `7b5fdc0f84917926f5acb73321ba3a35fba60907`; commercial_storage.py `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`; ai_assistant.py `09dde00bc9ecdabc917d8b17958996670fce72e0`; bot.py `e1e035661546697cdfb589c70104fbf21d64ebe9`  
**Related:** G184, G186, G191, G192, G193, G194, G199  
**Scope:** static trace of AI request accounting, AI-consent revoke, full privacy revoke and account deletion. No source, test, schema or runtime changes.

## 1. Executive conclusion

The current code has an important data-integrity conflict: full privacy revoke and account deletion delete `ai_requests`, `ai_usage` and AI reconciliation rows in the same local transaction, while an external provider request may still be in flight or may already have incurred cost. The provider call is outside the database transaction. If the provider later returns, local settlement can no longer find the reservation; if the request times out after provider acceptance, the local evidence needed for reconciliation has already been erased.

Separately, `/ai_revoke` removes the AI consent row but does not serialize with an already-started `/ask` request. The in-flight handler may continue to the provider and may send the answer after revocation. This is a consent/dispatch race, not a confirmed incident.

Account deletion also has a two-system boundary: Telegram auto-renew cancellation is attempted and locally synchronized before application data deletion. This ordering avoids deleting local records before the provider-side action is confirmed, but a crash or local synchronization failure after Telegram confirms cancellation leaves an incomplete operation that requires reconciliation. G170/G34 lifecycle controls are not yet implemented.

## 2. Source-derived current behavior

### 2.1 AI request and accounting

- `/ask` checks privacy consent, active subscription and separate AI consent before creating a reservation.
- It builds a summary containing exact income, essential expenses, discretionary expenses, debt payment and monthly balance in rubles, plus debt ratio, reserve, overdue, income stability and risk level.
- It calls `begin_ai_request()` before invoking the external provider.
- `begin_ai_request()` atomically increments the per-user and global request counters and adds the estimated cost reservation to `ai_usage`; it inserts an `ai_requests` row with status `reserved`.
- The external provider call runs after the reservation transaction has committed.
- A provider exception leaves the request reserved for manual review; the handler tells the user not to retry immediately.
- A provider success is followed by `settle_ai_request_by_id()`. That function locks the request, replaces the reserved cost with actual local cost, updates token counters and marks the request terminal.
- The answer is sent to Telegram only after settlement. No durable answer-delivery record was found in the inspected `/ask` path (G199).

### 2.2 AI-only consent revoke

`revoke_ai_consent(user_id)` deletes only the user's row from `ai_consents` and commits. It does not inspect or cancel an in-flight AI request, mark a dispatch as revoked, preserve a delivery decision, or serialize against `/ask`.

`/ai_revoke` calls this function and immediately reports that consent has been withdrawn. The handler does not wait for, cancel or reconcile an already-running provider call.

### 2.3 Full privacy revoke

`revoke_privacy_consent(user_id)` uses one local DB transaction. It first deletes reconciliation confirmation rows belonging to the user's `ai_requests`, then deletes (among other data) `ai_consents`, `ai_usage` and `ai_requests`. It intentionally retains payment ledger/subscription records and does not cancel the subscription. The user-facing confirmation says Telegram chat history and external platform logs are not deleted.

Because the provider call is outside this transaction, deleting the reservation and accounting aggregate does not establish that the external provider call stopped or was not billed.

### 2.4 Account deletion

`delete_account_data(user_id)` similarly deletes AI reconciliation confirmation rows, `ai_consents`, `ai_usage` and `ai_requests`, plus other user product data. It retains payment ledger records, and marks local subscription rows cancelled with auto-renew disabled.

The `/delete_me` handler first reads the subscription. If one exists, it calls Telegram `edit_user_star_subscription(..., is_canceled=True)`, then synchronizes local cancellation against the exact Telegram charge. Only after that succeeds does it call `delete_account_data()`.

This sequence does not yet have a durable G34 lifecycle close fence, step ledger or generic ExternalOperation recovery record. A process interruption between Telegram confirmation and local sync/deletion can leave the user-facing operation incomplete and requires exact reconciliation rather than blind repetition.

## 3. Findings

### G200-F01 — Privacy revoke/account deletion erase potentially billable in-flight AI evidence

**Severity:** CRITICAL.

Both full privacy revoke and account deletion delete the `ai_requests` reservation, the `ai_usage` aggregate containing reserved/settled cost and the operator reconciliation row. An external provider call can be in flight or already accepted when this deletion commits. A later successful response cannot settle against the deleted request; an uncertain provider outcome cannot be reconciled using the deleted local request. The local accounting trail can therefore lose evidence of a potentially incurred cost.

This is a source-level race analysis, not evidence that a specific user's data or a real provider charge was lost.

**Required design:** a durable close/revoke fence must prevent new AI dispatch, while preserving the minimum in-flight cost/operation evidence needed to settle or reconcile requests already dispatched. Product-data erasure and legally required accounting evidence must be classified separately. Do not solve this by retaining all user financial data indefinitely.

### G200-F02 — AI-only revoke does not stop or fence an in-flight request

**Severity:** HIGH.

`/ai_revoke` deletes consent but has no transaction shared with reservation/dispatch and no post-provider authorization check before `message.answer(answer)`. A request that passed the earlier consent check can continue after revoke and its answer can be delivered afterward.

**Required design:** serialize consent version/revoke with request reservation and a durable dispatch authorization marker; define the exact point after which provider invocation is considered started; recheck authorization before delivering the response. If invocation has already started, retain cost evidence while suppressing delivery when current consent requires it.

### G200-F03 — Full privacy revoke and account deletion have different payment semantics

**Severity:** HIGH for lifecycle correctness and user expectations.

Privacy revoke deliberately preserves subscription and payment records and does not cancel auto-renew. Account deletion attempts Telegram cancellation, syncs the exact charge locally, then deletes product data and marks subscription rows cancelled. These differences are stated in the current command copy and should remain explicit in any unified lifecycle implementation. A generic close workflow must not silently make privacy revoke cancel a paid subscription.

### G200-F04 — External subscription cancellation is not yet a durable lifecycle step

**Severity:** HIGH.

The account-delete handler performs Telegram cancellation and local sync as sequential operations, then performs account-data deletion. If Telegram confirms but local sync fails or the process stops, the external effect has happened while the local lifecycle is incomplete. The handler warns that auto-renew may already have been disabled, but there is no G34 close ledger/checkpoint or integrated ExternalOperation receipt in this path.

**Required design:** use the approved generic ExternalOperation mechanism for the Telegram effect and a separate G34 lifecycle step for account closure. Persist intent/authorization before external invocation; unknown outcomes block cleanup; provider evidence and local subscription synchronization must be recoverable and idempotent.

### G200-F05 — AI reconciliation schema is not relationally tied to the request

**Severity:** MEDIUM/HIGH; previously identified in G183/G184.

The current DDL defines `ai_request_reconciliation_confirmations.request_id` as a primary key but does not define a foreign key to `ai_requests`. The application manually deletes confirmation rows before deleting request rows. The DDL also lacks the previously documented status/value integrity checks. This does not prove existing data is corrupt, but it makes integrity depend on application ordering and leaves more room for orphan/inconsistent states.

### G200-F06 — The consent notice and actual external data boundaries need final alignment

**Severity:** HIGH; previously identified in G178/G179/G186.

The `/ai_consent` message says anonymized budget indicators are sent, while `/ask` sends exact financial amounts in the profile summary. The current notice also says Telegram ID/name are not sent and that chat history is not stored in the application's database; however, provider-side processing/log retention and Telegram chat history are separate boundaries. Final wording, provider configuration and retention must be reviewed together. No legal conclusion is made here.

### G200-F07 — No durable answer-delivery state exists in the inspected AI path

**Severity:** HIGH; carried forward from G199.

After accounting settlement, the answer exists only in handler memory until `message.answer(answer)` completes. A process crash or Telegram send failure can lose the paid answer while leaving the quota and cost settled. Account deletion/revoke also has no durable delivery record to suppress or clean up consistently.

**Required design:** decide whether answer text may be persisted; if yes, define encryption, access, retention, deletion and revocation behavior before adding an outbox. If not, explicitly accept the weaker delivery guarantee and define whether quota is charged for an undelivered answer.

## 4. Required cross-context lifecycle contract

The following boundaries should remain separate but coordinated:

1. **Consent subsystem:** records the current privacy/AI consent version and revocation state.
2. **AI accounting subsystem:** owns reservation, provider outcome evidence, usage and cost settlement.
3. **ExternalOperation subsystem:** owns durable provider invocation, uncertainty and evidence-based reconciliation where supported.
4. **G34 lifecycle subsystem:** owns privacy revoke/account-delete close fence, ordered cleanup steps, checkpoints and final close receipt.
5. **Answer-delivery subsystem:** owns pending/delivered/unknown delivery state if durable answer delivery is approved.

Required invariants:
- No new AI reservation or provider dispatch after the close/revoke fence has committed.
- A provider call already started is not assumed cancelled merely because local consent or account rows were deleted.
- Potentially billable in-flight evidence is not erased before it is reconciled or transferred to an approved minimal accounting record.
- Revocation may suppress answer delivery without pretending the provider incurred no cost.
- Privacy revoke does not cancel a subscription; account deletion follows its separately approved cancellation flow.
- UNKNOWN provider or Telegram outcomes block destructive cleanup steps that depend on those outcomes.
- Product/financial data is deleted according to the approved lifecycle policy; accounting evidence is retained only under an approved legal purpose and retention window.
- No automatic provider retry or refund-like compensation is inferred from missing local records.

## 5. Acceptance cases for future approved implementation

- G200-A01: revoke commits before reservation; `/ask` cannot create a reservation or dispatch.
- G200-A02: reservation exists but dispatch marker has not committed; revoke safely prevents provider invocation and releases only under a proven not-started rule.
- G200-A03: dispatch marker committed and provider call is in flight; revoke blocks new work but preserves minimal cost/reconciliation evidence.
- G200-A04: provider succeeds after AI-only revoke; answer is not delivered if the approved delivery authorization is no longer valid, while cost is settled.
- G200-A05: provider times out after possible acceptance and full privacy revoke begins; request evidence survives in an approved restricted ledger until reconciliation.
- G200-A06: account deletion begins during AI provider call; cleanup waits for required in-flight evidence resolution or an explicitly approved close policy.
- G200-A07: duplicate revoke/delete command and worker retry are idempotent.
- G200-A08: Telegram auto-renew cancellation succeeds but local sync fails; no account cleanup occurs and recovery uses the exact charge identity.
- G200-A09: privacy revoke preserves subscription/payment history and does not invoke Telegram cancellation.
- G200-A10: account deletion retains only the explicitly approved accounting/payment evidence and removes product data.
- G200-A11: answer delivery fails after settlement; no second AI provider call is made automatically.
- G200-A12: answer delivery is pending when consent is revoked or account deletion starts; delivery is suppressed/closed according to the approved policy.
- G200-A13: schema migration handles legacy orphan confirmation rows before adding any future FK/check constraints.
- G200-A14: SQLite and PostgreSQL concurrent tests prove the same close/dispatch serialization and rollback behavior.

## 6. Decisions and gates still open

Implementation must wait for the applicable owner/legal decisions already tracked in G34, G71, G168, G173 and O-113. In particular:
- exact lifecycle procedure/state vocabulary and step retry/unknown rules;
- legal basis and retention window for minimal AI cost/provider evidence after revoke or account deletion;
- consent evidence and version/hash requirements;
- exact AI payload minimization and consent wording;
- whether answer text may be persisted and for how long;
- quota definition: attempts, provider-accepted calls, completed responses or delivered answers;
- provider-specific authoritative usage/request evidence and Telegram cancellation recovery evidence;
- account-deletion postconditions, backup/restore and replay behavior.

Previously approved decisions remain unchanged: G148 Option A; O150-01..08; D-03 Model C direction; A2 and B3. Those approvals do not close G34/O-113 legal/retention gates and do not authorize this implementation.

## 7. Explicit non-actions

No source or test files changed. No tests or compile ran. No schema/DDL/migration, DB/Neon, provider API, Telegram API, GitHub Actions, production, deployment, merge or PR workflow was touched.

**Conclusion:** the most serious unresolved issue is the deletion of AI cost/reconciliation evidence while an external request may still be billable. The next implementation should be designed around a shared per-user close/dispatch fence and minimal evidence retention, not by simply preserving all AI rows or deleting them earlier.