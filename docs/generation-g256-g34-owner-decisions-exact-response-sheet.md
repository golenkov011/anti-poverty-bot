# G256 — G34 Owner Decisions: Exact Response Sheet

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only owner decision aid; source wording reconciled with G173.

## 1. Purpose and approval boundary

G256 surfaces the five G34 lifecycle decisions that remain OPEN and are on the critical path for privacy revoke/account deletion, payment handoff and UserAuthorizationFence integration.

Source authority: G173 and docs/generation-g34-lifecycle-state-machine-and-procedure-registry.md. G256 preserves the recommendations and does not silently alter the normative proposals.

Approval of any G34 decision is architecture/contract approval only. It does not authorize source edits, tests, schema/migrations, database/Neon operations, Telegram/provider calls, compile, GitHub Actions, production changes, deployment, merge or PR workflow changes.

Previously approved O246-01..05 remain approved. They do not settle G34-O1..O5.

## 2. G34-O1 — Canonical aggregate state vocabulary

**Recommendation: APPROVE as written.**

Proposed states:
- requested;
- closing;
- external_pending;
- ledger_pending;
- cleanup_pending;
- needs_review;
- completed;
- failed_terminal.

No transition to cleanup without a verified deletion-ledger receipt for privacy_revoke.v1/account_delete.v1.

Reason: lifecycle workers and close orchestration need one explicit state vocabulary and a durable gate before destructive cleanup. Existing GenerationState/GenerationOperationStatus DTOs must be reconciled before implementation.

If deferred/rejected: lifecycle adapters, workers and migration remain blocked; current legacy direct-delete handlers remain unchanged.

## 3. G34-O2 — Retry representation

**Recommendation: APPROVE as written.**

Do not add an aggregate failed_retryable state. Safe retry belongs to the exact step state retryable_failure plus retry_after, with proof that the side effect did not occur or is safely idempotent.

Reason: retries belong to the exact side effect/step, not the whole close operation. An ambiguous non-idempotent Telegram effect must never be blindly repeated.

If deferred/rejected: operation state model and recovery worker remain blocked. No automatic retry of non-idempotent Telegram effects.

## 4. G34-O3 — Immutable procedure graphs and skip semantics

**Recommendation: APPROVE the two graphs in G34 sections 6–7 as the baseline, with the account_delete Telegram cancellation step routed through the canonical ExternalOperation mechanism under G170; no independent lifecycle Telegram dispatcher.**

Each procedure graph must define dependencies, required/conditional steps and explicit skip reason codes. Conditional absence is not an implicit skip. Procedure versions are immutable; changes create a new version rather than reinterpreting an in-flight operation.

Reason: recovery must use the exact procedure definition under which the close operation started. The Telegram effect must remain owned by the one generic ExternalOperation mechanism approved in G148/O246.

If amended: state exact step additions/removals/order and skip codes. Do not silently reinterpret an existing procedure version.

If deferred/rejected: no lifecycle worker or handler integration.

## 5. G34-O4 — Notification worker boundary

**Recommendation: APPROVE a separate operational worker.**

Lifecycle completion atomically writes notification intent. Notification delivery state/retry is independent and can never rerun cancellation, ledger append or cleanup.

Reason: network delivery must not occur inside lifecycle transactions, and a notification retry must not replay destructive close steps.

If deferred/rejected: lifecycle completion may write intent only; no notification worker is implemented.

## 6. G34-O5 — Ambiguous legacy APPLIED records

**Recommendation: APPROVE as written.**

Ambiguous legacy APPLIED defaults to quarantine/review, never guessed mapping.

Reason: an old status without authoritative provider evidence cannot be treated as proof that an external effect completed. This prevents accidental duplicate cancellation/refund or premature cleanup.

If deferred/rejected: no APPLIED migration/backfill or automatic resume; records remain isolated pending explicit evidence.

## 7. Owner response format

For each item choose:
- APPROVE — accept the exact recommendation above;
- REJECT — do not adopt; affected lifecycle work remains blocked pending an alternative;
- AMEND — provide exact replacement wording;
- DEFER — keep OPEN.

A single response “Утверждаю все пять решений G34-O1–O5 в рекомендованной формулировке” means all five recommendations above are approved unchanged.

Approval does not authorize implementation.

## 8. Separate blockers that remain after G34 approval

- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10 remain OPEN.
- D-03 Model C is approved; legal notice/retention details remain OPEN.
- A2 and B3 directions remain approved; their implementation/retention constraints remain separate.
- O-113-01..10 remain OPEN pending qualified legal review.
- Reminder product choices R241-D01..D07 remain OPEN.
- O203-06 detailed AI quota semantics remain OPEN.
- Global lock order remains NOT PROVEN.
- Exact source, test, schema, DB and production permissions remain NOT GRANTED.

## 9. Non-actions

G256 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.