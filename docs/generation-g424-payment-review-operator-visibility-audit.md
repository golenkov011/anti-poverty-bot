# G424 — operator review queue visibility and recovery-path audit

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 0ca203ababbd060f40d9115d409f9d484c240170
Scope: source/test static audit and operator visibility findings. Documentation only.

## 1. Executive result

The review workflow has more recovery coverage than the previous G423 runbook first suggested: the active branch contains two distinct two-step recovery paths:
- first recurring payment recovery: `/payment_recover` then `/confirm_payment_recover`;
- recurring renewal recovery: `/payment_renewal_recover` then `/confirm_payment_renewal_recover`.

Both require admin authorization, a preparation step that does not change entitlement, and a second explicit confirmation of the observed Telegram auto-renew state. Both re-check evidence before applying a transactional recovery. The renewal path preserves the original subscription-chain identity and only accepts a renewal whose Telegram expiry extends the current subscription expiry.

The main operator-visibility gap is not absence of a renewal recovery command. It is that `/payment_review` is a compact, read-only queue summary, not a complete case dossier. It shows charge ID, Telegram user ID, first/renewal classification, amount/currency, Telegram expiry and reason. It does not show all corroborating local records, current subscription/chain state, or an evidence checklist in one view. The operator must use separate read-only commands and source records to cross-check.

## 2. Source inspection

### Review queue

`commercial.py::admin_payment_review`:
- admin-only via numeric `ADMIN_TELEGRAM_ID`;
- calls `list_confirmed_payment_reviews(limit=100)`;
- read-only response;
- shows at most 20 records and truncates the final message to 3900 characters;
- exposes charge ID, Telegram user ID, first/renewal type, amount/currency, expiry and reason;
- does not mutate statuses or access.

`commercial_storage.py::list_confirmed_payment_reviews`:
- validates limit 1..500;
- returns rows with payload, recurring flags, reason, status and created_at;
- filters to `needs_review`;
- orders by `created_at`, without a secondary stable ordering key.

### Separate event inbox and review promotion

`/payment_events` shows durable Telegram event records and their received/needs_review state.
`/payment_event_review CHARGE_ID` moves one exact durable event into the review queue through the fenced typed service; it does not activate access or call Telegram.
The command handles not found, already refunded, already processed, already in review and recorded outcomes distinctly.

### Existing-entitlement reconciliation

`/payment_event_reconcile CHARGE_ID` is bookkeeping-only. It can mark the inbox processed only if exact already-existing paid entitlement evidence is verified. It cannot create a payment, subscription or access grant. Missing evidence remains not reconcilable; contradictory evidence remains conflict.

### First recurring payment recovery

`/payment_recover CHARGE_ID` and `/confirm_payment_recover CHARGE_ID enabled|disabled` form a two-step admin workflow.
Preparation requires exact first-recurring event and intent data. If the local payment row is missing, complete Telegram Stars history evidence is required for exact charge, user, payload and amount. The second step explicitly captures the operator-observed auto-renew state and uses a one-shot, short-lived confirmation. Recovery atomically reconciles payment/subscription/chain/review/inbox/confirmation records.

### Recurring renewal recovery

`/payment_renewal_recover CHARGE_ID` and `/confirm_payment_renewal_recover CHARGE_ID enabled|disabled` are separately implemented.
The source checks exact recurring renewal event, payment, paid intent, owner, payload, currency, amount and plan; the current active subscription; exact original and latest paid payment; and zero or one matching subscription chain. The renewal must not be the initial or current latest charge and its Telegram expiry must be later than the current expiry. Existing chain identity, latest charge, plan, amount, expiry, state and auto-renew must match the subscription. The second step rechecks under a user lock and atomically updates subscription expiry/latest charge, chain, review, inbox and confirmation. It does not change the original chain ID.

## 3. Test inventory found (authored, not executed)

Static search found:
- `tests/test_commercial_handlers.py::test_payment_review_queue_is_admin_only_and_read_only`;
- `tests/test_commercial_handlers.py::test_payment_renewal_recovery_commands_are_two_step_admin_only`;
- `tests/test_commercial_handlers.py::test_payment_renewal_recovery_requires_explicit_auto_renew`;
- `tests/test_commercial_storage.py::test_confirmed_renewal_recovery_extends_exact_chain_atomically`;
- `tests/test_commercial_storage.py::test_renewal_recovery_rejects_non_extending_expiry`;
- `tests/test_commercial_storage.py::test_renewal_recovery_rejects_multiple_chains_for_same_payload`.

These tests exist in source. They were not run in this audit. Their presence does not establish passing behavior.

## 4. Operator usability and safety gaps

1. **No consolidated case dossier.** The review list omits current payment/intent status, active subscription snapshot, chain snapshot, refund/cancellation state, and a structured reason category. Those must be assembled from separate commands/records.
2. **No explicit age/priority indicator.** The queue is ordered by `created_at`, but does not show age or urgency; same-time ordering is not deterministic.
3. **Output truncation risk.** The handler displays at most 20 rows and truncates to 3900 characters without an explicit cursor/page argument. An operator must not assume every listed item was shown. The function itself fetches up to 100.
4. **No general manual grant.** This is intentional and should remain so. Review promotion is a holding state; reconciliation is bookkeeping-only; recovery is constrained to exact first payments or renewals.
5. **No second-person approval.** Current two-step flows require the same configured admin identity, not an independent reviewer. This is a governance improvement candidate, not an authorization to change code.
6. **Review queue is not a full resolution workflow.** It does not provide a general “approve/reject” command. The only resolution paths are exact-entitlement reconciliation or the narrow, evidence-based recovery flows. Unsupported cases must remain pending and be escalated rather than manually overridden.
7. **PostgreSQL adapter coverage remains incomplete.** These payment review/recovery flows are not evidence of full PostgreSQL readiness. No backend switch is authorized.

## 5. Ponytail assessment

Do not add another service layer merely to display the queue. A future improvement should first establish one compact read-only case snapshot API with typed fields and a single operator formatter, reusing existing repositories/capabilities. Avoid duplicating payment verification logic in the Telegram handler.

Before implementing any operator dossier:
- define the exact minimum evidence fields;
- redact invoice payload and raw identifiers that are not necessary for the decision;
- ensure the view is read-only and fence-consistent;
- include explicit “unknown/not checked” rather than guessing;
- provide stable pagination and deterministic ordering;
- add tests for admin-only access, truncation/pagination, conflicting records, and absence of mutation.

## 6. Next safe engineering step

Prepare a design packet for a read-only payment review case snapshot, not an implementation. The snapshot should correlate:
- durable Telegram inbox event;
- confirmed review row;
- payment and intent;
- subscription and subscription chain;
- refund/cancellation ExternalOperations;
- existing entitlement proof status;
- review age and exact conflict reasons.

It must not create/repair records, call Telegram, infer successful cancellation/refund from absence, or grant access. PostgreSQL implementation remains separately gated.

## 7. Verification boundary

Files inspected on the active integration branch:
- `commercial.py`;
- `commercial_storage.py`;
- `payment_confirmation_service.py`;
- `admin_payment_event_review_service.py`;
- `payment_entitlement_evidence.py`;
- `tests/test_commercial_handlers.py`;
- `tests/test_commercial_storage.py`.

Documentation only: no source/tests/SQL/DB/Neon/Telegram/production configuration/CI/PR/merge/deployment changed. No tests were run.
