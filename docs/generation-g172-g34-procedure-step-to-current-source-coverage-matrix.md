# G172 — G34 procedure-step to current source coverage matrix

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: static traceability matrix; documentation only; no implementation authorized.

## 1. Purpose and evidence base

G172 maps every step in the proposed G34 privacy_revoke.v1 and account_delete.v1 procedures to the current branch source evidence already inspected in G169 and G171.

It answers:
- which existing handler/storage behavior partially overlaps a proposed step;
- whether that behavior is durable, generation-scoped and recoverable;
- what is wholly missing;
- what must not be conflated with an ExternalOperation or payment state.

Source snapshot:
- `bot.py`: `cmd_revoke_privacy`, `confirm_privacy_revoke`, `cmd_delete_me`, `confirm_delete_me`;
- `commercial_storage.py`: `revoke_privacy_consent`, `delete_account_data`, `mark_subscription_cancelled`;
- `commercial.py`: `subscription_updated`, Telegram cancellation call path;
- pure contracts in `generation_models.py` and `generation_repository.py`.

This document relies on the static findings recorded in G169/G171; it does not claim runtime behavior was tested.

## 2. privacy_revoke.v1 coverage

| G34 step | Existing source overlap | Coverage | Gap / required future behavior |
|---|---|---|---|
| 1. prepare_close_and_create_intent | No generation operation handler in bot.py; repository Protocol has insert/CAS signatures only | MISSING | Atomic operation intent + exact generation ACTIVE→CLOSING close fence; idempotency and audit |
| 2. invalidate_local_drafts | Handler clears FSM state before confirmation; storage removes selected diagnostic/product progress | PARTIAL / NOT GENERATION-SCOPED | Must invalidate exact generation-owned drafts in a bounded transaction; FSM clear is not durable lifecycle checkpoint |
| 3. append_deletion_event | No ledger append call in revoke path | MISSING | Deterministic event identity and durable external ledger append with trusted result |
| 4. verify_ledger_receipt | No receipt verifier in revoke path | MISSING | Verify exact subject, generation, sequence, integrity and operation binding |
| 5. cleanup_product_batch | revoke_privacy_consent performs one direct delete transaction over selected user-scoped records | PARTIAL / NOT BATCHED | Generation-scoped bounded batches, checkpoint atomically with deletion, retry-safe progress |
| 6. verify_product_postconditions | No complete postcondition inventory/check in handler | MISSING | Verify all approved product tables, drafts, leases and generation ownership |
| 7. finalize_generation | No lifecycle finalize handler or generation notification outbox | MISSING | Atomic CLOSED + COMPLETED + audit + notification intent after all required steps |

Important existing behavior:
- privacy revoke explicitly retains payment ledger and subscription records.
- It does not cancel Telegram auto-renew.
- Do not silently add subscription cancellation to privacy_revoke.v1.
- The current success message does not establish a durable G34 receipt.

## 3. account_delete.v1 coverage

| G34 step | Existing source overlap | Coverage | Gap / required future behavior |
|---|---|---|---|
| 1. prepare_close_and_create_intent | No generation lifecycle operation creation in /delete_me | MISSING | Durable close fence + operation intent in one UoW |
| 2. invalidate_local_drafts | Handler clears FSM; storage deletes selected draft/progress records | PARTIAL / NOT GENERATION-SCOPED | Durable exact-generation invalidation and checkpoint |
| 3. inspect_exact_subscription | get_subscription_for_cancellation reads current cancellable subscription | PARTIAL | Must be tied to lifecycle operation and exact immutable snapshot; DB failure must fail closed |
| 4. telegram_cancel_exact_subscription | confirm_delete_me invokes edit_user_star_subscription when a cancellable subscription exists | PARTIAL / NOT DURABLE | ExternalOperation prepare/claim/attempt marker before dispatch; canonical identity shared with user/admin cancellation |
| 5. reconcile_telegram_cancellation | Handler reports possible prior Telegram change and asks user to verify before retry | PARTIAL / MANUAL ONLY | Trusted provider evidence and durable reconciliation; no blind retry |
| 6. sync_exact_subscription_and_chain | mark_subscription_cancelled validates exact charge, locks payment user and updates subscription/chain | PARTIAL | Must share transaction with ExternalOperation terminal state/audit and lifecycle step outcome |
| 7. append_deletion_event | No account-delete ledger append in inspected handler | MISSING | Required external idempotent deletion event after cancellation step |
| 8. verify_ledger_receipt | No receipt verifier in inspected handler | MISSING | Exact subject/generation/sequence/integrity evidence |
| 9. cleanup_product_batch | delete_account_data deletes selected user data in one transaction | PARTIAL / NOT BATCHED | Generation-scoped bounded cleanup with checkpoints after receipt |
| 10. verify_product_and_payment_postconditions | No full lifecycle postcondition verifier | MISSING | Verify product inventory, payment sync, preserved expiry and absence of active leases |
| 11. finalize_generation | No G34 CLOSED/COMPLETED finalizer or notification intent | MISSING | Atomic final state, audit and notification intent |

Important existing behavior:
- delete_account_data retains payment ledger and cancellation/reconciliation records; it marks subscriptions cancelled and auto_renew=0.
- Telegram cancellation and local subscription sync happen before delete_account_data, in separate operations/transactions.
- The exact paid-through expiry is preserved by subscription cancellation sync.
- A failure after Telegram acceptance but before local sync has no canonical durable invocation record in the inspected code.
- A failure after local subscription sync but before account data deletion leaves partial progress without a durable lifecycle step record.

## 4. Cross-cutting components

| Component | Current source evidence | G34 requirement | Status |
|---|---|---|---|
| Generation identity/context | UserDataContext and GenerationRecord DTOs | Exact immutable context for each operation/step | Partial foundation |
| Aggregate CAS | GenerationUnitOfWork Protocol signature | Concrete CAS on state + row_version + operation ID | Protocol only |
| Procedure registry | None in inspected root source | Immutable procedure/version graph | Missing |
| Step records | None in inspected root source | Durable status, attempt, lease/fence, skip reason and dependencies | Missing |
| Audit events | No generation audit DTO/repository method | Append in same UoW as transition | Missing |
| Deletion ledger | Exception type only; no client/adapter | Append + exact receipt verification | Missing |
| Cleanup checkpoint | No generation-scoped cleanup repository | Bounded batch + checkpoint atomic | Missing |
| Notification outbox | No generation notification model/repository/worker | Separate delivery state; no rerun of side effects | Missing |
| Legacy APPLIED quarantine | Legacy row classifier only | Explicit operation-level quarantine/review | Missing |
| SQLite/PostgreSQL adapters | GenerationRepository Protocol only | Parity, rollback, locks and recovery | Missing |

## 5. Critical sequencing invariants

1. No cleanup before verified deletion-ledger receipt.
2. No Telegram call before durable ExternalOperation invocation marker.
3. No lifecycle progress from an UNKNOWN Telegram cancellation.
4. No duplicate cancellation from lifecycle worker and payment worker; ExternalOperation gateway is the only provider dispatcher.
5. Exact subscription/chain sync, ExternalOperation terminal transition/audit and lifecycle step success should share one local transaction where supported by the approved UoW.
6. No payment or ExternalOperation generation_id assignment; G34 step holds only an opaque correlation reference.
7. User/admin/account-delete cancellation for one provider effect uses one canonical ExternalOperation identity.
8. privacy_revoke does not implicitly cancel subscription.
9. Cleanup is bounded, generation-scoped and checkpointed.
10. Notification timeout/retry never replays Telegram cancellation, ledger append or cleanup.

## 6. Owner decision dependencies

The implementation matrix is not executable until the normative decisions are closed:
- G34-O1..O5;
- D-01, D-02, D-04, D-09 and D-10 as formal payment/account-delete dependencies in G71;
- D-08 before any DB/runtime test target is used;
- O-113-01..10 after qualified legal review;
- Telegram Bot API cancellation-reference semantics and refund evidence policy.

D-03 model C, A2/B3 and O150-01..08 remain approved only within their exact stated scopes.

## 7. Next safe action

The next documentation-only action is to turn G34-O1..O5 and the still-open D decisions into a compact owner response sheet, with the exact consequence of approve/reject/defer and no implied operational permission.

Implementation permissions will be requested only after the owner has the full decision packet. Until then, do not edit source/tests/schema, create migrations, inspect or mutate DB/Neon, call Telegram, run compile/Actions, deploy, merge or change PR workflow.

## 8. Current readiness

G34 procedure steps are not implemented end-to-end. Current handler overlap is partial and non-generation-scoped. Concrete adapters, procedure registry, step repository, deletion ledger, receipt verifier, cleanup worker, notification outbox and ExternalOperation integration are absent from the inspected source snapshot.

Production/payment readiness: NOT ESTABLISHED.
