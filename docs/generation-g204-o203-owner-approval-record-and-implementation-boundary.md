# G204 — O203-01..06 Owner Approval Record and Implementation Boundary

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** owner decisions approved; documentation-only record.  
**Approval source:** explicit owner response: «Утверждаю все шесть».  
**Related:** G202, G203, G148, G150–G152, G170–G175, G194–G201.  

## 1. Approval record

The project owner approves all six decisions O203-01 through O203-06 in the recommended wording presented in G203. No amendments or alternative selections were supplied.

| Decision | Approved direction | Qualification / boundary |
|---|---|---|
| O203-01 — Authorization fence placement | One per-user authorization/close fence is the first lock/CAS point for user-scoped operations that authorize, revoke, close or mutate user-owned state. | Dedicated table versus G34 lifecycle aggregate placement remains a schema/design choice to be resolved in the detailed source/schema map; approval does not authorize either schema change. |
| O203-02 — Close versus payment event precedence | First committed fence transition wins. A delayed paid Telegram event after close begins is retained as payment evidence and does not automatically grant entitlement; it enters review/reconciliation. If activation committed first, close reconciles entitlement and auto-renew cancellation. | Exact handling/refund policy and provider evidence remain subject to payment/legal gates. |
| O203-03 — AI revoke after invocation marker | Before durable invocation marker, revoke prevents provider dispatch; reservation release requires durable not-started proof. After marker, treat request as potentially billable, retain minimum approved evidence, settle/reconcile, and independently re-check AI consent before answer delivery. | Does not approve AI payload, provider, pricing, evidence retention duration or schema. |
| O203-04 — Reminder send authorization boundary | Delivery authorization under the user fence is the linearization point. Revoke/disable/close committed first prevents send. Authorization committed first permits one attempt; ambiguous outcome becomes UNKNOWN and is not automatically resent. | Exact receipt retention and confirmed-unsent proof policy remain to be designed and approved where required. |
| O203-05 — Lock hierarchy | Approve G203 section 3 provisional hierarchy as the design direction, conditional on complete caller/adapter proof. | Not a claim that the global order is already implemented or proven. Resolve payment UoW's no-generation-lock restriction versus G34 close handoff before implementation. |
| O203-06 — AI request quota semantics | Adopt G203 recommended direction only to the extent it specifies the decision packet's recommended policy. | G203 intentionally marks quota counting semantics as still open and asks for a product decision; owner approval of all six does not select an unprovided quota policy. This must not be inferred. |

## 2. Important interpretation of O203-06

G203-06 was listed among owner decisions but did not contain a complete recommended selection between attempted provider calls, billable calls, completed provider responses or delivered answers. It states that this remains open and affects refund/retry and outbox design.

Therefore the general approval «Утверждаю все шесть» is recorded faithfully, but it cannot resolve a choice that was not actually specified in the recommendation. AI quota semantics remain OPEN and require a concrete proposal before implementation.

## 3. What this approval authorizes

- Treat O203-01..05 as approved architecture/design directions, subject to their written qualifications.
- Use those decisions in further static caller inventories, transaction/resource graphs, API contract refinement and implementation work-package planning.
- Prepare a detailed impact map identifying every current caller that must join the user fence and every current SQL lock order that must change.
- Continue documentation and read-only source analysis on this branch.

## 4. What this approval does not authorize

This decision approval alone does not authorize:
- any source-code change, including the P0 ExternalOperation files or `commercial_storage.py`;
- any test-file edit or test execution;
- compile, lint or GitHub Actions execution;
- schema, DDL, migration, backup, restore or data inspection/mutation;
- Neon/DB connection or branch operations;
- Telegram or AI provider API calls;
- Infrlo, production environment, process restart, service creation or deployment;
- PR creation/editing, merge, retargeting or other PR workflow changes;
- any paid service, plan or billing change.

Those actions require their own explicit approval and the outstanding legal/schema/provider gates.

## 5. Previously approved decisions remain unchanged

G148 Option A and O150-01..08 remain approved as previously recorded. D-03 Model C direction, A2 and B3 remain approved within their original boundaries. This record neither expands nor narrows those approvals.

## 6. Open prerequisites

- G34-O1..O5 and D-01/D-02/D-04/D-05/D-08/D-09/D-10;
- O-113-01..10 legal/retention decisions;
- detailed user-fence placement and concrete lock-order proof;
- reconciliation of payment UoW's no-generation-lock rule with G34 close sequencing;
- exact AI quota semantics (O203-06 unresolved at the detail level);
- AI provider usage evidence, price/tariff identity, payload/consent alignment and answer-delivery policy;
- Telegram refund amount/identity semantics and payment reconciliation evidence;
- reminder occurrence evidence, UNKNOWN review and retention policy.

## 7. Next safe work package

Proceed with a source-backed, documentation-only impact inventory: enumerate every user-scoped write/authorization path in `commercial_storage.py`, `commercial.py`, `bot.py`, AI paths, payment paths, account close, product and reminder workers; map current transaction boundaries and required fence participation; distinguish direct SQL from Protocol-only surfaces; identify paths where lock order cannot yet be proven.

Then prepare a focused implementation approval packet split into independent work packages (AI deadlock/fence, payment-close handoff, reminder delivery, concrete TransactionManager/adapters). No implementation begins without a separate scope-specific approval.

**Conclusion:** O203-01..05 are approved as conditional design directions. O203-06 is recorded as approved only to the extent actually specified; the missing quota-policy selection remains open. No source, tests, schema, database or production actions were performed.