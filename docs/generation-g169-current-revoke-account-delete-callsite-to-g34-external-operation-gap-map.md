# G169 — current revoke/account-delete callsites mapped to G34 and ExternalOperation

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only static source audit; no implementation authorized.

## 1. Scope and inspected source snapshot

Inspected exact branch files:
- `bot.py` — blob SHA `e1e035661546697cdfb589c70104fbf21d64ebe9`
- `commercial_storage.py` — blob SHA `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`
- `commercial.py` — blob SHA `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `generation_models.py` — blob SHA `d81ae490e2e7f8b9386bd45042cf7b33520f96e4`
- `generation_repository.py` — blob SHA `65d1228e717fc8f022f6c6a636aa6e601a45f9fc`

Read-only callsite inspection covered:
- `cmd_revoke_privacy` and `confirm_privacy_revoke` in bot.py;
- `cmd_delete_me` and `confirm_delete_me` in bot.py;
- `revoke_privacy_consent` and `delete_account_data` in commercial_storage.py;
- `mark_subscription_cancelled` in commercial_storage.py;
- subscription cancellation and subscription update paths in commercial.py.

No source or test file was changed. No DB, Telegram API, compile, Actions, production, deployment, merge or PR workflow action was performed.

## 2. Current /revoke_privacy path

### Handler behavior in bot.py

1. `/revoke_privacy` clears the current FSM state and asks for explicit confirmation.
2. Confirmation accepts the explicit words “ОТКАЗ” / “ОТОЗВАТЬ”; cancel leaves data unchanged.
3. `confirm_privacy_revoke` calls `revoke_privacy_consent(user_id)`.
4. On storage exception, the handler reports that completion is not confirmed.
5. On success, the handler reports deletion of product/financial/AI data while retaining payment history/events/reconciliation and subscription; subscription is not cancelled.

### Storage behavior in commercial_storage.py

`revoke_privacy_consent(user_id)` opens its own `get_db()` connection and performs one local transaction:
- deletes AI reconciliation confirmation rows associated with the user's AI requests;
- deletes privacy_acceptances, user_answers, diagnostic_progress, financial_snapshots, plan/task/reminder/product data, AI consent/usage/requests, expense breakdowns, payment_intents and payment_recovery_confirmations;
- commits.

It explicitly does not delete payment ledger or subscription records. It does not call Telegram or cancel auto-renew.

### G34 comparison

G34 `privacy_revoke.v1` requires:
1. prepare close intent and generation ACTIVE→CLOSING in the same commit;
2. invalidate exact local drafts;
3. append deterministic deletion event;
4. verify exact deletion-ledger receipt;
5. perform bounded generation-scoped cleanup;
6. verify product postconditions;
7. finalize generation CLOSED + COMPLETED and notification intent atomically.

Current source path does not implement this aggregate operation, generation close fence, immutable procedure version, step records, external deletion-ledger append/receipt, bounded cleanup checkpoints, or finalization postconditions.

Finding G169-PRV-01 — HIGH:
- Current revoke is a direct delete transaction, not the G34 close saga.
- It can remove user data without a durable deletion intent/ledger receipt.
- It is not generation-scoped and does not serialize with a generation lifecycle fence.
- Payment/subscription retention is deliberate in the current helper, but the eventual G34/legal policy for residual payment/evidence records remains open.

Safe conclusion: current revoke behavior must not be described as G34-compliant lifecycle deletion. No source change is authorized by this audit.

## 3. Current /delete_me path

### Handler behavior in bot.py

1. `/delete_me` clears the FSM and asks for explicit confirmation.
2. Confirmation accepts “УДАЛИТЬ”; cancel does not change data.
3. `confirm_delete_me` reads `get_subscription_for_cancellation(user_id)`.
4. If a cancellable subscription exists, it calls Telegram `edit_user_star_subscription(..., is_canceled=True)`.
5. If Telegram does not confirm or raises, it stops before local account deletion.
6. On provider confirmation, it calls `mark_subscription_cancelled(user_id, exact_charge_id)`.
7. If exact local sync fails, it stops before `delete_account_data`.
8. Only after subscription cancellation/sync does it call `delete_account_data(user_id)`.
9. On any failure, the user is told Telegram may already have disabled auto-renew and to verify state before retrying.
10. On success, payment history/events/reconciliation, chain records, cancellation confirmations and payment lock rows are retained; subscription row is marked cancelled.

### Storage behavior

`delete_account_data(user_id)` opens and commits its own `get_db()` transaction:
- deletes AI reconciliation confirmation rows for the user's requests;
- deletes product/diagnostic/plan/task/reminder/AI data, terms/privacy acceptance, expense breakdowns, payment intents/recovery confirmations, financial snapshots, diagnostic progress and user answers;
- updates all user's subscription rows to status='cancelled', auto_renew=0;
- intentionally retains the payment ledger.

`mark_subscription_cancelled` is a separate connection/transaction:
- validates exact user and Telegram charge;
- acquires `payment_user_locks` and PostgreSQL row lock where applicable;
- verifies matching shadow chain existence;
- updates exact active subscription and, when present, exact chain row;
- commits separately and preserves expiry.

### G34 comparison

G34 `account_delete.v1` requires:
1. close intent + generation close fence;
2. invalidate drafts;
3. inspect exact subscription;
4. conditional Telegram cancellation through a recoverable external step;
5. reconcile uncertain Telegram cancellation without blind retry;
6. sync exact subscription/chain;
7. append deletion event;
8. verify ledger receipt;
9. bounded generation-scoped cleanup;
10. verify product and payment postconditions;
11. finalize CLOSED + COMPLETED and notification intent.

Current source does not persist a G34 aggregate operation/step graph or canonical ExternalOperation invocation attempt before the Telegram call. The Telegram effect and local subscription sync are followed by account deletion in a later, separate DB transaction. There is no single transaction spanning local subscription/chain sync plus operation state/audit because no concrete ExternalOperation adapter/UoW exists.

Finding G169-DEL-01 — HIGH:
- A process crash/timeout after Telegram accepts cancellation but before local sync has no canonical durable invocation record or fence; the handler only gives a manual warning.
- If local sync succeeds but account deletion fails, a later retry may observe auto-renew already disabled and proceed to deletion; however, this is not represented as a durable G34 step or auditable saga checkpoint.
- If account deletion succeeds but user-facing acknowledgement fails, no durable G34 completion receipt exists to restore the result.
- Current account deletion does not append or verify the mandatory G34 deletion-ledger event/receipt before cleanup.

Finding G169-DEL-02 — HIGH:
- `mark_subscription_cancelled` and `delete_account_data` are separate transactions; the first can commit while the second fails.
- This partial progress is not inherently unsafe if retried carefully, but the durable workflow state and recovery ownership are absent.
- Existing payment lock protects exact subscription sync only; it does not serialize the entire account-delete saga with generation closure or deletion-ledger progression.

## 4. Inbound subscription update interaction

`commercial.py::subscription_updated`:
- ignores state='failed' as failed renewal, not cancellation;
- accepts only 'canceled' or 'active';
- calls `sync_subscription_auto_renew(payload,user_id,enabled)`;
- storage locks the user payment mutex and resolves exact active subscription/payment identity.

This is an inbound provider update path. It must remain distinct from an outbound ExternalOperation cancellation attempt. A later inbound event can corroborate/update exact provider state, but it must not be mistaken for proof that a particular outbound invocation attempt caused the state.

## 5. Existing P0/ExternalOperation boundary

P0 ExternalOperation contracts exist, but current source audit confirms:
- no concrete SQLite/PostgreSQL ExternalOperation adapter;
- no shared concrete TransactionManager/UoW;
- no durable provider invocation-attempt ledger;
- no trusted Telegram provider verifier/proof issuer;
- no G34 lifecycle aggregate/step repository or worker.

Therefore current revoke/delete handlers cannot yet call the proposed canonical services without new approved source and schema work.

## 6. Required integration ownership model

Future implementation should preserve distinct authorities:

| Concern | Authoritative owner |
|---|---|
| User confirmation and request authorization | bot handler/application authorization |
| Generation close state, procedure version, step progression and deletion-ledger receipt | G34 lifecycle aggregate/step context |
| Exact Telegram cancellation effect, invocation attempt, lease/fence and provider evidence | ExternalOperation PAYMENT context |
| Exact subscription and chain state | Payment repository |
| Product cleanup batches and generation-scoped postconditions | Product/lifecycle repository |
| User notification intent and delivery state | G34 lifecycle outbox, subject to G34-O4 |

For account_delete, the G34 Telegram step should reference the one canonical SUBSCRIPTION_AUTO_RENEW_CANCEL operation. The G34 worker must not call Telegram independently if the ExternalOperation gateway owns the provider boundary. Conversely, an ExternalOperation SUCCEEDED status alone must not mark the entire account deletion completed.

For privacy_revoke, no subscription cancellation should be added implicitly: current semantics retain subscription/payment records and say cancellation is separate. Any future change to that product/legal behavior requires explicit owner decision and user-facing disclosure.

## 7. Minimal future interface seams (illustrative, not approved API)

- `AccountDeletionApplication.request_close(user_id, request_context)`
- `LifecycleRepository.prepare_operation_in(conn, ...)`
- `LifecycleRepository.claim_next_step_in(conn, ...)`
- `ExternalOperationCoordinator.prepare_or_get_in(payment_uow, cancellation_envelope)`
- `ExternalOperationGateway.dispatch(operation_id, lease_token, fencing_version)`
- `PaymentRepository.sync_cancelled_subscription_in(conn, exact_subscription_identity)`
- `LifecycleRepository.append_deletion_event_in(conn, deterministic_event_id, ...)`
- `LifecycleRepository.verify_deletion_receipt(...)`
- `LifecycleRepository.cleanup_generation_batch_in(conn, generation_id, checkpoint, ...)`
- `LifecycleRepository.finalize_closed_generation_in(conn, ...)`

Names are illustrative only. Do not treat them as an approved API or implement them without a separate exact source/schema approval. Payment user lock must be acquired before payment rows and ExternalOperation rows. No network I/O occurs inside the shared UoW.

## 8. Required acceptance cases derived from current gaps

### Privacy revoke
- G169-T01 explicit confirmation is required; cancellation leaves all records unchanged.
- G169-T02 failure to append/verify deletion-ledger receipt prevents cleanup.
- G169-T03 generation close fence and lifecycle operation intent commit atomically.
- G169-T04 revoke/read authorization serialize; no new authorization after revoke commit.
- G169-T05 cleanup is bounded, idempotent and checkpointed.
- G169-T06 partial/unknown cleanup remains nonterminal and recoverable.
- G169-T07 payment/subscription retention follows explicit approved policy; revoke does not silently cancel subscription.
- G169-T08 final receipt and CLOSED state require all postconditions.

### Account delete
- G169-T09 exact subscription read failure does not become “no subscription”.
- G169-T10 Telegram cancellation has durable invocation marker before dispatch.
- G169-T11 crash after marker becomes UNKNOWN and does not blindly repeat cancellation.
- G169-T12 local exact subscription/chain sync plus ExternalOperation terminal state/audit are atomic.
- G169-T13 deletion-ledger event/receipt precedes cleanup.
- G169-T14 crash after cancellation but before cleanup resumes from durable step state without repeating Telegram effect.
- G169-T15 payment rows retained/deleted according to approved O-113/D-04/D-10 policy.
- G169-T16 cleanup and finalization are generation-scoped and postcondition-checked.
- G169-T17 failed notification delivery does not rerun cancellation or cleanup.
- G169-T18 SQLite/PostgreSQL parity and failure injection prove rollback/recovery.
- G169-T19 account deletion does not shorten paid-through expiry.
- G169-T20 user acknowledgement failure can be recovered from durable completed state.

### Cross-flow
- G169-T21 inbound subscription update does not forge outbound invocation evidence.
- G169-T22 one provider cancellation effect has one canonical ExternalOperation identity across user/admin/account-delete actors.
- G169-T23 a privacy revoke does not implicitly cancel subscription.
- G169-T24 stale lifecycle or payment fence cannot finalize or clean up.

No tests were authored or run in this generation.

## 9. Priority and approval gates

Recommended order:
1. Close G34-O1..O5 and required D decisions, with D-01/D-02/D-04/D-09/D-10 and O-113 legal/retention consequences resolved.
2. Approve lifecycle aggregate/step model and exact source/schema boundaries.
3. Approve a concrete shared transaction/adapter slice and migration design.
4. Implement durable ExternalOperation invocation boundary and provider evidence services.
5. Implement G34 lifecycle repository/worker and external-step reference contract.
6. Integrate account_delete Telegram cancellation through the canonical ExternalOperation service.
7. Integrate deletion-ledger append/receipt and bounded cleanup.
8. Implement privacy_revoke using the same lifecycle framework but without implicit subscription cancellation.
9. Add isolated tests and failure injection under separate test permissions.
10. Request test-account/production approvals separately.

No current permission exists for any source/test/schema implementation step in this list.

## 10. Current state

- Existing /revoke_privacy and /delete_me flows: implemented in the legacy direct-handler/direct-storage form described above.
- G34 lifecycle state machine/registry: proposal only, not owner-approved or implemented.
- ExternalOperation P0 contracts: implemented; seven isolated contract test files passed 64/64 in the authorized run.
- Concrete adapters/shared UoW: not implemented.
- Provider gateway/verifier/invocation ledger: not implemented.
- Deletion ledger receipt integration: not implemented in the inspected handlers.
- G34/O-113/D-01/D-02/D-04/D-09/D-10: unresolved.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, DB, Telegram, production, deployment, compile, Actions, merge or PR workflow changes were made.
