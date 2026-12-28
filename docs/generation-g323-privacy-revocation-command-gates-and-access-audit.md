# G323 — Privacy-revocation command gates and post-revocation access audit

**Date:** 2026-12-28  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Branch HEAD before this document:** `799138c7f6bfd5b3fbba7223732005e24a1274b8`  
**Type:** documentation-only, static source review.

## 1. Scope and source fingerprints

Reviewed the current implementations of:
- `commercial_storage.revoke_privacy_consent`;
- `commercial_storage.delete_account_data`;
- `commercial.py::_require_paid_followup`;
- plan, progress, calendar, task and reminder handlers;
- `commercial.py::ask_ai`;
- `commercial.py::reminder_worker`;
- `bot.py::require_current_privacy_consent` and account-deletion confirmation.

Source blob fingerprints:
- `commercial_storage.py`: `209d2aaf2858d81439527bbad030ef3b50dc667`;
- `commercial.py`: `948ea988934975843c8b161efb2c98e0650be6ab`;
- `bot.py`: `18057f282779b09f4dee41a8a7f896c329f1f01d`;
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`.

## 2. Confirmed deletion behavior

`revoke_privacy_consent(user_id)` runs one database transaction and deletes:
- privacy acceptance;
- diagnostic profile and unfinished progress;
- financial snapshots and plan-diagnostic links;
- tasks, task schedule history, plan revisions and reminders;
- AI consent, usage, requests and request-reconciliation confirmations;
- saved expense breakdown;
- payment intents and payment-recovery confirmations.

It intentionally retains payment ledger and subscription records. It does not cancel the subscription. Telegram chat history and external platform logs are outside this database operation.

`delete_account_data(user_id)` additionally deletes terms acceptance and updates the retained subscription row to `status='cancelled', auto_renew=0`. It also retains the payment ledger and other operational/accounting records described to the user.

The delete command first calls the unified subscription cancellation service and proceeds with local deletion only after `SUCCEEDED` or `ALREADY_DISABLED`. This is a useful fail-closed boundary: an uncertain external cancellation prevents local account-data deletion.

## 3. Confirmed command-gate inconsistency after privacy revocation

The shared helper `_require_paid_followup` checks only whether `get_subscription(user_id)` returns a subscription. It does not check current privacy consent.

Handlers relying on that helper include, among others:
- `/calendar`;
- `/plan_history`;
- `/plan_archive`;
- `/done`;
- `/reschedule`;
- `/progress`;
- reminder enablement and reminder schedule changes.

Separately, `/plan` directly reads `list_tasks(user_id)` without either the paid-follow-up helper or a privacy-consent check.

The reminder worker itself rechecks privacy consent and paid entitlement before delivery. If privacy consent is absent, it disables reminders and skips sending. Thus the current source does **not** show that a reminder is sent after the worker observes a revoked consent. However, the user-facing command can still write reminder settings after revocation; the worker subsequently disables them.

AI access is more strictly gated: `/ask` checks current privacy consent, active subscription, and separate AI consent before creating an AI request.

### Interpretation

This is a confirmed inconsistency in handler authorization policy, but it is not by itself proof of a post-revocation disclosure: the revocation transaction deletes the corresponding product data. The unresolved higher-risk case remains a concurrent writer that passed its consent check before revocation and commits after the deletion transaction, because no generation close / durable dispatch fence is wired into these legacy storage paths.

Before changing behavior, product/legal policy must decide whether withdrawal of financial-data consent should:
1. block every financial-product read and write immediately, even when paid entitlement remains active; or
2. permit a defined subset of non-processing actions while blocking new financial processing.

Do not infer that privacy revocation cancels the subscription; current code intentionally keeps these as separate actions.

## 4. Additional exact lifecycle observations

- Diagnostic answer handlers call `require_current_privacy_consent` before accepting each answer, not only at diagnostic start.
- Savings and debt-plan wizards check current privacy consent at each step.
- Expense-analysis collection checks current privacy consent.
- AI checks current privacy consent and separate AI consent immediately before request preparation, but a revocation during an already in-flight provider call is not fenced by the reviewed handler.
- The task-reminder worker tracks `delivery_attempted` and advances the schedule after a Telegram send attempt, not after a pre-send failure.
- The daily summary reminder worker still advances its schedule in the broad exception handler even when an exception may have occurred before `send_message` was attempted. This is the previously identified reminder retry/backoff defect; it remains unresolved.

## 5. Required follow-up

1. Obtain owner/product policy for post-revocation access to plan history, progress, task mutation and reminder settings.
2. Keep the durable authorization-fence / generation-close implementation as a prerequisite for safely activating PostgreSQL and for eliminating the in-flight writer race.
3. When that work is separately approved, add tests for:
   - every financial handler after consent revocation;
   - concurrent diagnostic finalization versus revocation;
   - AI provider completion after revocation;
   - daily reminder failure before versus after provider-send attempt;
   - reminder enablement after revocation and worker behavior.
4. Keep privacy revocation separate from subscription cancellation unless the owner explicitly changes that product contract.

## 6. Permission boundary and non-actions

This packet is documentation-only:
- no runtime source or tests changed;
- no tests, compile, lint or AST validator were run;
- no manifest was regenerated;
- no schema, DDL, migration, database, Neon or production operation was performed;
- no Telegram/provider API was called;
- no Infrlo, deployment, restart, merge or PR workflow operation was performed.

It does not grant permission to change consent gates, alter deletion policy, implement generation runtime, run migrations, or activate PostgreSQL.
