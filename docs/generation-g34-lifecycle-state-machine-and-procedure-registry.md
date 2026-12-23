# G34 — lifecycle aggregate state machine and versioned procedure registry

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: normative design proposal for owner review; no Python model, adapter, DDL, database or runtime test changed.

## 1. Purpose

G34 resolves the mismatch between:
- G0/G1 GenerationOperationStatus: PREPARED, CLOSING, LEDGER_PENDING, APPLIED, COMPLETED, NEEDS_REVIEW;
- G4/G5 close coordinator state vocabulary: requested, closing, external_pending, ledger_pending, cleanup_pending, completed, needs_review, failed_retryable, failed_terminal;
- G5 separate step state machine.

Operation aggregate state and step state are distinct. A step may be UNKNOWN while the operation is LEDGER_PENDING or EXTERNAL_PENDING. An operation is never marked completed merely because an individual step succeeded.

## 2. Canonical aggregate state vocabulary proposal

The coordinator contract vocabulary is retained and normalized as the canonical proposal:

| State | Meaning | Automatic work |
|---|---|---|
| requested | Exact close intent and generation CLOSING fence committed atomically | Start procedure at first required step |
| closing | Pre-external close work and local invalidation are in progress | Run next dependency-ready step |
| external_pending | Required Telegram subscription action is unresolved or awaiting reconciliation (account_delete only) | Reconcile exact action; never blind retry |
| ledger_pending | Deletion event append/receipt is unresolved | Verify exact event/receipt; append only with same deterministic event ID |
| cleanup_pending | Ledger receipt confirmed; generation-scoped cleanup/postconditions remain | Run bounded cleanup and verification |
| needs_review | Ambiguous or unsafe outcome; automated advancement stopped | No automatic side effect; operator/evidence gate |
| failed_retryable | A specific step is proven not to have completed and retry is safe | Retry only after retry_after and exact step eligibility |
| completed | All mandatory steps/postconditions passed; generation CLOSED | Terminal |
| failed_terminal | Procedure cannot safely continue under this operation; requires a new owner/user decision | Terminal |

requested means the close fence is already durable. It does not mean merely that a user clicked a confirmation button. The generation must already be CLOSING in the same commit that inserts the operation.

## 3. Mapping from the legacy G1 enum

No automatic status migration is allowed until a real data inventory and owner-approved migration policy exist.

| Current G1 enum | Proposed treatment |
|---|---|
| PREPARED | Rename to requested only after proving the operation already committed the generation close fence; otherwise classify for review |
| CLOSING | Map to closing only when exact procedure/step evidence confirms it |
| LEDGER_PENDING | Map to ledger_pending only when exact ledger event identity and unresolved receipt state are proven |
| APPLIED | Ambiguous; no direct mapping. It may mean cleanup applied, external action applied, or a legacy terminal step. Quarantine/review until exact evidence defines it |
| COMPLETED | Map only when generation is CLOSED and all required postconditions/receipts are verified |
| NEEDS_REVIEW | Map to needs_review; preserve reason/evidence references |

The new proposal adds external_pending, cleanup_pending, failed_retryable and failed_terminal. They cannot be represented losslessly by the current enum.

## 4. Aggregate transition matrix

Every transition is a compare-and-set over operation_id + expected state + expected row_version, and is committed with its audit event and any associated step/outbox changes.

| From | To | Required condition |
|---|---|---|
| requested | closing | close fence is committed; first required step can proceed |
| requested | needs_review | fingerprint, consent/context, generation or procedure integrity check fails |
| closing | external_pending | account_delete requires exact Telegram cancellation or authoritative reconciliation |
| closing | ledger_pending | all required pre-ledger steps succeeded or were explicitly skipped |
| closing | cleanup_pending | allowed only for a separately approved procedure where ledger is not required; not allowed for privacy_revoke/account_delete v1 |
| closing | needs_review | unsafe/unknown step or integrity/policy conflict |
| external_pending | ledger_pending | exact cancellation is confirmed and local exact subscription/chain sync is committed, or verified not_required |
| external_pending | needs_review | Telegram outcome remains unknown or conflicting |
| ledger_pending | cleanup_pending | exact ledger receipt, subject token, generation, sequence/checkpoint and integrity are verified |
| ledger_pending | needs_review | receipt/event mismatch, key/version unavailable, sequence gap or unknown outcome |
| cleanup_pending | completed | all cleanup batches/checkpoints and postconditions pass; generation CLOSED; notification intent inserted atomically |
| cleanup_pending | needs_review | inventory mismatch, orphan rows, active lease remains, or postcondition fails |
| needs_review | closing/external_pending/ledger_pending/cleanup_pending | only with verified evidence, explicit authorized decision, compatible procedure version and audit event |
| needs_review | failed_terminal | explicit owner decision that this operation cannot safely continue; close fence remains until a separate safe resolution policy is applied |
| failed_retryable | resume_state | retry_after reached and exact failed step is proven safe to retry; attempt/lease policy permits it |
| any nonterminal | needs_review | integrity/policy gate, expired non-idempotent lease, unknown external outcome |
| completed | — | terminal; no outgoing transition |
| failed_terminal | — | terminal; no outgoing transition |

For privacy_revoke.v1 and account_delete.v1, the transition closing -> cleanup_pending is forbidden: a verified deletion-ledger receipt is mandatory before cleanup. This restriction prevents a generic no-ledger shortcut from weakening the privacy guarantee.

## 5. failed_retryable resume semantics

The current coordinator contract says failed_retryable returns to the "original working state", but does not persist that target. G34 makes this an explicit blocker.

Before implementation choose one of two equivalent representations:
A. add resume_state to generation_operations, constrained to closing/external_pending/ledger_pending/cleanup_pending and required iff state=failed_retryable; or
B. do not use failed_retryable as an aggregate state: keep the operation in its current phase and represent the safe retry exclusively on the exact step (retryable_failure, retry_after).

Recommendation: option B is simpler and avoids duplicating phase state. Operation state remains the current phase; step state carries retry eligibility. Do not add failed_retryable to the Python aggregate enum unless option A is explicitly selected.

## 6. Versioned procedure registry proposal

Procedure definitions are immutable once used by an operation. Existing operations always recover with their stored procedure_version. New code may support old versions through explicit compatibility handlers; it must never silently reinterpret an old operation using the latest graph.

### privacy_revoke.v1

| Order | Step name | Side-effect class | Required / skip rule |
|---:|---|---|---|
| 1 | prepare_close_and_create_intent | local_transaction | required; operation insert + generation ACTIVE→CLOSING in one UoW |
| 2 | invalidate_local_drafts | local_transaction | required; exact generation only; idempotent |
| 3 | append_deletion_event | external_idempotent | required; deterministic event ID derived from operation_id; same ID on retry |
| 4 | verify_ledger_receipt | read_only | required; exact receipt/subject/generation/sequence/integrity |
| 5 | cleanup_product_batch | local_transaction | required; bounded batch and checkpoint atomic |
| 6 | verify_product_postconditions | read_only | required; full approved inventory and no active product leases |
| 7 | finalize_generation | local_transaction | required; CLOSED + COMPLETED + notification intent in one UoW |

### account_delete.v1

| Order | Step name | Side-effect class | Required / skip rule |
|---:|---|---|---|
| 1 | prepare_close_and_create_intent | local_transaction | required; operation insert + generation ACTIVE→CLOSING |
| 2 | invalidate_local_drafts | local_transaction | required; exact generation only |
| 3 | inspect_exact_subscription | read_only | required; protected payment storage; DB error is not "no subscription" |
| 4 | telegram_cancel_exact_subscription | external_non_idempotent | conditional; exact original charge only; skipped only after verified not_required |
| 5 | reconcile_telegram_cancellation | read_only | conditional; required after unknown outcome; never triggers blind cancel retry |
| 6 | sync_exact_subscription_and_chain | local_transaction | conditional; exact payment lock/charge/chain; preserve paid-through expiry |
| 7 | append_deletion_event | external_idempotent | required; stable event ID derived from operation_id |
| 8 | verify_ledger_receipt | read_only | required; exact receipt/subject/generation/sequence/integrity |
| 9 | cleanup_product_batch | local_transaction | required; bounded and generation-scoped |
| 10 | verify_product_and_payment_postconditions | read_only | required; product inventory and exact payment sync verified |
| 11 | finalize_generation | local_transaction | required; CLOSED + COMPLETED + notification intent in one UoW |

For a conditional step, absence of a row is not a skip reason. The procedure must persist an explicit skipped outcome and safe reason code such as not_required_verified. Step dependencies must declare whether a skipped parent is acceptable.

## 7. Step graph and progression rules

- Step names and side_effect_class are immutable per procedure version.
- Each procedure version contains a finite allowlist, dependency graph, required/conditional flag, allowed skip reason codes and recovery policy.
- current_step is only a projection. The authoritative source is the persisted step records plus the immutable procedure graph.
- A step advances only when every dependency has succeeded or has an explicitly allowed skipped outcome.
- One claim executes at most one side-effect step. Read-only reconciliation is bounded by page/time limits and persists its cursor.
- external_non_idempotent lease expiry becomes UNKNOWN; never auto-retry.
- external_idempotent retry requires provider guarantee and exact same idempotency key.
- Batch cleanup and its checkpoint are committed in the same local transaction.
- Notification delivery is outside the procedure after finalize; only the notification intent is inserted atomically with CLOSED/COMPLETED.

## 8. Notification boundary

generation_notification_outbox is the authoritative user-notification delivery queue for lifecycle completion. It has its own lease/fencing state and does not change aggregate operation state after completion.

The external_operation_notifications table is only a durable notification-intent ledger under the current DTO/UoW. It is not a substitute for lifecycle outbox and has no delivery worker contract yet.

A send timeout transitions lifecycle notification to DELIVERY_UNKNOWN. The worker must reconcile or follow an explicitly approved duplicate-safe resend policy. It must never rerun cleanup, Telegram subscription cancellation or ledger append.

## 9. Required typed implementation after review

The following pure domain types/functions must be added before adapters:
- GenerationOperationState (or an explicitly approved replacement enum);
- GenerationProcedureDefinition / GenerationStepDefinition immutable records;
- validated versioned registries for privacy_revoke.v1 and account_delete.v1;
- GenerationOperationRecord fields aligned to G31/G32;
- GenerationOperationStepRecord, GenerationOperationAuditEvent, GenerationNotificationRecord;
- pure validate_operation_transition, validate_step_transition, next_ready_steps, validate_skip_reason;
- canonical stable step idempotency key builder that contains no sensitive input;
- strict validators for aware UTC timestamps, positive IDs, digest formats, row versions and allowed state/step codes.

No database adapters or application handlers should import a draft registry until the owner has reviewed the state semantics and D-01..D-10 dependencies.

## 10. Owner review items

1. Confirm coordinator vocabulary as canonical, including no-ledger transitions forbidden for privacy_revoke/account_delete v1.
2. Select failed_retryable option B (recommended) or A.
3. Confirm privacy_revoke.v1 and account_delete.v1 step graphs and exact skip semantics.
4. Confirm whether notification outbox worker is considered part of the lifecycle implementation or a separate operational worker with its own recovery SLO.
5. Approve migration treatment for ambiguous legacy APPLIED records (default: quarantine/review, never guess).

## 11. Verification status

Static design only. No Python source, tests, SQL, database, migrations, runtime workers, Telegram/ledger calls, GitHub Actions, production, Infrlo, Neon or PR workflow changed.
