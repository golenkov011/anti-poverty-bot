# G512 — commercial launch readiness delta (2027-01-02)

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Baseline: G491 (2026-12-31)  
Reviewed source increments: G506, G507, G510, G511  
Scope: documentation-only release-evidence delta. No sales flags, production configuration, database, provider, legal document, tests, Actions, merge or deployment changed.

## 1. Release decision

**NO-GO remains in force for enabling real sales on the evidence available in this review.**

G506 and G507 add narrow PostgreSQL source adapters. G510 and G511 add PostgreSQL mapping/parity documentation. These are engineering increments, not production payment evidence. They do not close the critical launch blockers recorded in G491.

This decision does not remove planned functionality or declare that the SQLite payment flow is absent. It means the required legal, provider, production-storage, end-to-end and operational evidence has not been demonstrated.

## 2. Delta against G491

| G491 gate | Evidence added since G491 | Current result |
|---|---|---|
| Legal seller/operator identity, full terms/offer, privacy policy, refund procedure, support details and qualified 152-ФЗ review | None in G506/G507/G510/G511 | OPEN · P0 |
| Final Telegram Stars prices and seller operating/refund model | None | OPEN · P0 |
| Production sales gates and seller/support configuration | No production configuration inspected or changed | UNVERIFIED · P0 |
| Isolated end-to-end first purchase, pre-checkout, duplicate/conflict, renewal, cancellation, delayed update, refund and recovery tests | Fake-driver tests authored for narrow PostgreSQL adapters; not executed. No full Telegram E2E evidence. | OPEN · P0 |
| Manual Stars refund/support runbook and payment journal restart/restore durability | No new evidence | OPEN · P0 |
| AI provider account/model/region/current pricing and non-zero budget limits | No new evidence | OPEN · P0 |
| AI dispatch/evidence/delivery lifecycle and provider-outcome verification | No new evidence closing G491's AI evidence gap | OPEN · P0 |
| Infrlo durable storage mode, backup/restore, data region, deployed commit and single worker count | No production inspection or restore test | UNVERIFIED · P0 |
| Full pytest/compile/static verification on exact candidate HEAD | No tests or compile run; Actions not started | OPEN · P0 |
| PostgreSQL adapter parity | Narrow source slices G506/G507 plus mapping G510 and audit G511; no complete builder, physical schema artifact or PG17 integration evidence | OPEN · not a production prerequisite while SQLite remains the runtime |

## 3. What the new increments actually establish

- G506: source code for payment-intent reservation, checkout claim and definitive pending-intent failure; fake-driver tests authored but not executed.
- G507: source code for the review-only Telegram payment-event transition; fake-driver tests authored but not executed.
- G510: logical mapping for the three task/reminder revision columns and their writer semantics.
- G511: source audit confirming that full PostgreSQL payment settlement, subscription activation and capability composition remain incomplete.

None of these increments proves a real Telegram Stars charge, subscription activation, refund, recovery, durable production storage, legal readiness or sales configuration.

## 4. Important distinction: PostgreSQL work vs launch path

The documented production deployment is the Infrlo background worker using the currently supported SQLite path. PostgreSQL work must remain fail-closed and must not be enabled merely because narrow adapters exist.

The immediate commercial release decision therefore depends on verifying the actual deployed SQLite/Telegram Stars journey and the G491 legal, provider, AI, storage, operations and release gates. Completing PostgreSQL adapters is a separate architecture/parity workstream; it does not replace those production checks.

No production environment was inspected in this review. The exact deployed backend, flags, database durability, data region and worker count remain unverified.

## 5. Release controls

Until the P0 gates have evidence:
- keep real sales disabled;
- do not change `PAYMENTS_ENABLED`, `PAYMENTS_TERMS_APPROVED`, `ADMIN_TELEGRAM_ID`, `SUPPORT_CONTACT`, AI budget limits or provider credentials;
- do not switch production to PostgreSQL;
- do not run migration or modify the live SQLite database;
- do not accept authored fake-driver tests as passed tests;
- do not describe the service as commercially ready or accepting real payments.

## 6. Next execution order

1. Obtain and verify the full seller/operator, legal-document, data-processing and support/refund decisions.
2. Verify the actual Telegram Stars configuration and all sales gates without changing them.
3. Obtain explicit permission for focused tests and then the full test suite on the exact candidate commit; recheck Actions quota first.
4. Perform isolated end-to-end purchase, renewal, cancellation, delayed-update, refund and recovery tests.
5. Verify production storage durability, backup/restore, data region, worker count and deployed commit under a separately approved read-only/backup procedure.
6. Verify AI provider contract/pricing/region, approved spend limits and the full evidence lifecycle.
7. Reassess the complete G491 gate list. Only then request separate approval to enable sales and deploy.

## 7. Non-actions

No production system or sales flag was inspected or changed. No Telegram/provider/AI account was contacted. No legal document was published. No database or migration was touched. No tests, compile, GitHub Actions, merge or deployment were performed.

## 8. Verdict

As of 2027-01-02, the evidence still supports **NO-GO for real sales**. G491 remains the governing release gate; this delta does not weaken or waive any requirement.
