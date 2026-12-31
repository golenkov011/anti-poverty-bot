# G491 — consolidated commercial launch blocker checklist

Date: 2026-12-31
Repository: `golenkov011/anti-poverty-bot`
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Reviewed HEAD: `a26c91531606f46ebb898592ad5bce7446ab3ff2`
PR: #8, open and Draft; base `fix/diagnostic-consistency-2026-12-20`

## 1. Release decision

**NO-GO for enabling real sales on the evidence currently available.**

This is an evidence-based release gate, not a statement that every feature is absent. The source branch contains substantial payment, subscription, privacy, AI, reminder and admin functionality, but the necessary legal, provider, storage, end-to-end test and production evidence is not present.

The target date of 2027-01-02 is at high risk. The checklist does not reduce the planned product scope or reclassify unfinished features as optional.

## 2. Critical blockers

### P0 — legal operator and user-facing documents

- [ ] Confirm the actual seller/data-operator identity, legal form, jurisdiction, tax status and contact details for the service.
- [ ] Complete and publish full Terms/offer, Privacy Policy, seller/operator information, refund procedure and support contact.
- [ ] Obtain qualified legal review of the actual processing model: applicable 152-ФЗ requirements, primary collection/localization, cross-border transfers, processor contracts, AI-provider processing and user rights.
- [ ] Approve the data-category purpose, lawful basis, minimum fields, access and retention schedule. Do not invent retention periods or rely on indefinite retention.
- [ ] Update user-facing notices and data inventory to reflect the actual deployed infrastructure and current Telegram subscription receipt/conflict records.

Evidence: the current in-bot short terms explicitly state that they do not replace full legal documents and that real sales must remain disabled until those documents are published. G369 and the retention worksheet also leave legal and provider evidence unverified; G487 records unresolved purpose/duration for subscription receipt and conflict records.

### P0 — payment provider and commercial controls

- [ ] Confirm the final Telegram Stars prices for both plans. The 299/499 RUB business-plan figures remain hypotheses, not approved prices.
- [ ] Confirm the seller's Telegram Stars operating model, support process and customer-facing refund/cancellation wording.
- [ ] Verify all sales gates in the actual host environment: `PAYMENTS_ENABLED`, `PAYMENTS_TERMS_APPROVED`, numeric `ADMIN_TELEGRAM_ID`, and `SUPPORT_CONTACT`. Do not enable them as part of this source-only work.
- [ ] Complete isolated end-to-end tests for first purchase, pre-checkout, duplicate delivery, conflicting charge identity, renewal, cancellation, delayed/ambiguous Telegram updates, refund and recovery.
- [ ] Establish and rehearse a manual Stars refund/support runbook. Automated Stars refund is not implemented in the reviewed commercial documentation; `/paysupport` is an instruction path, not proof of an automated refund workflow.
- [ ] Verify payment journal durability across restart and restore before accepting real payments.

Evidence: G369 confirms source-level guards and the two-stage receipt/settlement structure, but also records that real Stars flows, restart recovery, provider tests and production settings were not verified.

### P0 — AI cost and evidence safety

- [ ] Verify the actual AI provider account, contract, processing region, credentials, model and current price schedule outside Git. Do not rely on historical price assumptions.
- [ ] Approve non-zero `AI_MONTHLY_GLOBAL_LIMIT` and `AI_MONTHLY_BUDGET_RUB` only after a cost model and spend limit are agreed. Both default to zero, which keeps paid AI use fail-closed.
- [ ] Complete the target AI_DISPATCH → provider → AI_EVIDENCE → AI_DELIVERY lifecycle before treating uncertain provider outcomes as fully automated and provider-verified.
- [ ] Keep legacy `reserved` AI requests unresolved until exact evidence or explicit operator attestation is recorded. Do not automatically release a reserve after timeout/restart.
- [ ] Add the required fence-first AI_EVIDENCE transaction and race tests before relying on legacy AI reconciliation after privacy revoke/account close.
- [ ] Validate actual token/cost accounting, provider timeout handling, user consent, no-repeat dispatch and suppression of answer delivery after revoke.

Evidence: G467 documents that legacy `reserved` rows cannot reveal whether provider invocation started or completed. The current legacy admin reconciliation remains an operator-attestation path; its UI now says so and disclaims an independent provider receipt. It is not the final AI evidence architecture.

### P0 — persistent storage, backup and deployment

- [ ] Confirm the actual Infrlo storage mode and whether the production SQLite file is on durable persistent storage.
- [ ] Perform a documented backup and restore test against an isolated copy; verify the payment journal and operational evidence survive restart/restore.
- [ ] Confirm the actual data region and provider terms for Infrlo. Do not move production data to the existing Frankfurt Neon project without separate legal and owner approval.
- [ ] Keep the payment/subscription services on the currently supported SQLite backend until their required PostgreSQL adapters and independent-connection parity tests are complete. Do not switch production to PostgreSQL based on partial adapter coverage.
- [ ] Verify one and only one production reminder worker and test restart, duplicate suppression, delayed send and unknown Telegram outcomes.
- [ ] Verify that the deployed runtime commit and environment match the reviewed release commit.

Evidence: current source and documentation do not establish production storage durability, backup/restore success, actual region, live worker count or deployed commit. No production inspection was performed in this work.

## 3. P1 — operational and product validation

- [ ] Run the complete paid-user journeys in an isolated Telegram test environment, including expenses, debt planning, savings, 30/90-day plan, calendar, rescheduling, history, progress and reminders.
- [ ] Validate the user-facing tariff descriptions, subscription expiration, cancellation, paid-through access and re-purchase.
- [ ] Confirm support response ownership, response time, incident escalation and manual payment reconciliation responsibilities.
- [ ] Run a closed pilot and measure onboarding completion, diagnostic usefulness, paid conversion, retention and support load. No paid customers or revenue are evidenced by this source audit.
- [ ] Validate accessibility/usability of the Telegram command and inline-keyboard journeys with real test users.

The checklist preserves the planned product scope. These checks are not a proposal to remove or defer planned functions; they are evidence required before calling the full service commercially ready.

## 4. Test and release evidence

- [ ] After the GitHub Actions quota reset, recheck quota and obtain explicit permission before starting Actions.
- [ ] Run the repository's full pytest suite and compile/static checks on the exact candidate HEAD.
- [ ] Run PostgreSQL integration tests only against a separately approved isolated test database and only after adapter coverage is complete.
- [ ] Resolve every failing test and review the complete test report; do not treat authored tests as passed tests.
- [ ] Review the final diff and PR checks; obtain separate approval for PR base/merge and production deployment.

Current facts:
- The integration branch is at `a26c91531606f46ebb898592ad5bce7446ab3ff2`.
- PR #8 is open and Draft; its base remains `fix/diagnostic-consistency-2026-12-20`.
- `main` was verified separately and was not moved by this work.
- Tests and compile were not run.
- GitHub Actions was not started; quota was not rechecked.
- No production database, Neon, Infrlo, Telegram or AI/payment provider was accessed or changed.
- No merge, migration or deployment was performed.

## 5. Source-level corrections completed in this review

- Removed raw invoice payload from the `/payment_events` storage projection; exact payment evidence lookup remains unchanged (G489).
- Replaced `SELECT *` in the subscription-chain list with the fields required for diagnostics, excluding invoice payload and internal review reason.
- Bounded `/payment_recovery_pending` output to 3,900 characters and added a regression test.
- Removed undefined `bot_identity` and unused keyring access from first-payment and renewal recovery preparation. Provider identity and HMAC evidence remain required at claim/recovery stages, behind the existing Authorization Fence.
- Labeled legacy AI reconciliation as operator attestation rather than independent provider verification.
- Added/updated regression tests for these expectations. They remain unexecuted.

## 6. Next execution order

1. Preserve sales-disabled state and close the legal/operator and data-location decisions.
2. Recheck GitHub Actions quota after 2027-01-01 and, after explicit approval, run the focused tests first, then the full suite.
3. Close the AI evidence/fence gap and complete payment/Stars end-to-end testing in isolation.
4. Verify durable storage, backup/restore, worker count and production configuration without changing it.
5. Approve prices, publish full legal/support/refund information and run the closed pilot.
6. Only after all gates have evidence, request separate approval to change production sales flags and deploy.

**This checklist is a NO-GO record, not a release authorization.**
