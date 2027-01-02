# G126 — owner decision brief for the critical path

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** OWNER DECISION PACKET / NO DECISIONS ASSUMED / NO SOURCE CHANGES  
**Целевой срок:** 2027-01-02  
**Основание:** G109–G125; approved D-03 model C and A2/B3.

## 1. Purpose

This brief isolates the owner inputs that block the next implementation stage. It distinguishes:
- decisions already explicitly approved;
- architecture proposals that are recommended but still need approval;
- legal/provider facts that cannot be decided by architecture alone;
- implementation actions that remain separately permission-gated.

A response of “Продолжай” is not treated as approval of any pending decision below.

## 2. Already approved — do not ask again

| Decision | Recorded approval | Scope |
|---|---|---|
| D-03 model C | explicitly approved | user/account-scoped consent evidence; generation-scoped operation authorization; shared lifecycle fence |
| A2 | explicitly approved | quarantine legacy financial snapshots without generation_id; no heuristic assignment to a new generation; later disposition under approved retention |
| B3 | explicitly approved | minimal append-only accept/revoke consent events plus separate minimal deletion receipt |
| readiness_contracts.py | explicitly approved | exact pure source module only |
| application_ports.py | explicitly approved | exact pure source module only |

These approvals do not authorize DDL, database inspection, migrations, other source modules, runtime tests or production rollout.

## 3. Critical owner decisions

### DEC-126-01 — G34 lifecycle close/revoke procedure

**Why needed:** all generation-bound reads, writes and external authorizations need one authoritative lifecycle state machine and resumable close/revoke procedure.

**Recommended architecture:** versioned close saga with:
- immutable procedure_version and operation_id;
- explicit PREPARED/CLOSING/step checkpoints/COMPLETED/NEEDS_REVIEW semantics;
- D-03 shared lifecycle fence before cleanup;
- bounded idempotent steps;
- UNKNOWN/reconciliation for uncertain external ledger results;
- receipt only after verified postconditions.

**Consequence if left open:** generation close/revoke cannot safely be implemented or declared complete.

**Approval required:** approve the G34 lifecycle model as the architectural baseline, or request a specific revision. This is not permission to implement it.

### DEC-126-02 — generation ownership of product data (D-07/D-08)

**Why needed:** the current product schema is user_id-keyed and cannot distinguish successive generations.

**Recommended architecture:**
- every new generation-owned product row has a non-null generation_id;
- owner keys and repository methods validate exact user_id + generation_id;
- no fallback to legacy user_id-only getters;
- A2 legacy snapshots are isolated and never assigned a generation heuristically;
- new product history only reads generation-owned rows.

**Consequence if left open:** no safe product backfill or full caller migration.

**Approval required:** approve the G112 generation-key and A2 quarantine direction as the target schema contract, with any exceptions listed explicitly.

### DEC-126-03 — AI accounting split (D-05/D-02)

**Why needed:** existing AI usage/request/reconciliation records combine several ownership purposes.

**Recommended architecture:**
- global provider spend ledger;
- separate per-user/per-generation quota;
- separate AI request lifecycle;
- separate operator reconciliation evidence;
- AI provider consent distinct from general privacy consent;
- prompts and responses excluded from general operation journals.

**Consequence if left open:** AI must remain disabled; no safe quota, spend, retention or deletion implementation.

**Approval required:** approve the ownership split as the design target. This does not select a provider, budget or price.

### DEC-126-04 — retention and deletion policy

**Why needed:** A2/B3 identify what must be isolated or evidenced, but no retention durations or legal basis have been approved.

**Recommended default:** do not invent a duration; obtain qualified legal review and approve a trigger + duration + exception + backup treatment for each category R1–R6 in G113.

**Consequence if left open:** no purge scheduler, no retention promises and no final legal privacy notice.

**Approval required:** complete O-113-01 through O-113-10 after legal review. Do not approve arbitrary generic durations as a shortcut.

### DEC-126-05 — paid wizard draft policy

**Why needed:** expenses/debt/savings drafts currently live only in MemoryStorage and are lost on process restart.

**Options:**
- A. Keep drafts ephemeral; explicitly warn users, preserve no draft after restart, and provide safe restart UX.
- B. Persist protected drafts with exact generation context, encryption/access controls, expiry and deletion semantics; requires legal/owner retention approval and new schema.

**Recommended interim architecture:** A, unless durable resume is a mandatory paid-product requirement. This recommendation does not remove any completed paid feature; it only defines draft recovery behavior.

**Consequence if left open:** implementation cannot choose whether to add persistent sensitive draft storage.

### DEC-126-06 — AI provider, model and spending ceiling

**Why needed:** AI calls create external costs and transfer a minimized financial summary to a provider.

**Required owner inputs:**
- provider and model;
- verified current price source and billing unit;
- maximum monthly spend in RUB;
- maximum requests/tokens per tariff and global limit;
- provider data handling/retention approval;
- user-facing AI consent wording.

**Recommended default:** AI stays disabled until every value is explicitly approved and provider cost is verified. Do not infer the earlier candidate prices or budget as approved.

**Consequence if left open:** AI product feature cannot be activated commercially, even if adapter code is ready.

### DEC-126-07 — tariffs and payment launch configuration

**Why needed:** 299 ₽ and 499 ₽ are historical price hypotheses, not approved prices.

**Required owner inputs:**
- final tariff price and feature matrix;
- 30-day renewal terms and cancellation explanation;
- support contact and refund-responsible operator;
- payment acceptance/legal review;
- final confirmation that Telegram Stars is the selected payment method.

**Recommended default:** retain payment processing in a non-selling state until these inputs and the legal/operator gate are closed.

**Consequence if left open:** real sales remain NO-GO.

### DEC-126-08 — operator, jurisdiction and legal readiness

**Why needed:** a commercial launch requires a known responsible operator, lawful purposes, notices, legal basis, user rights and retention rules. The project context alone does not establish a final legal form or jurisdictional analysis.

**Required owner/legal inputs:**
- responsible operator and contact;
- jurisdiction and applicable rules;
- legal form/tax position;
- lawful basis and purposes for each data category;
- final privacy notice/terms and complaint/refund contact;
- qualified review of payment and subscription disclosures.

**Recommended default:** do not accept real payments or publish a final legal privacy policy until reviewed and approved.

**Consequence if left open:** commercial launch remains NO-GO.

## 4. Decision dependency map

| Decision | Unblocks |
|---|---|
| DEC-126-01 G34 | lifecycle repository, close saga, revoke fencing, external-operation lifecycle |
| DEC-126-02 D-07/D-08 | product DDL, migration/backfill, ProductRepository adapters, caller migration |
| DEC-126-03 D-05/D-02 | AI ledger schema, request lifecycle, quota/spend settlement, operator reconciliation |
| DEC-126-04 O-113 legal retention | A2 archive purge design, B3 event retention, deletion receipts, payment/audit retention |
| DEC-126-05 wizard drafts | FSM recovery implementation and draft storage scope |
| DEC-126-06 AI configuration | provider activation and paid AI launch |
| DEC-126-07 tariffs/payment | real checkout and sales enablement |
| DEC-126-08 operator/legal | legal notices and commercial release |

## 5. Separate execution permissions — still not granted

Even after an architecture decision is approved, the following actions still require separate permission:
- creating/modifying source files beyond the two already approved modules;
- changing SQL/DDL, schema, database or stored records;
- running tests/compile/Actions under the existing timing/approval restriction;
- inspecting or changing production/test DB data;
- changing Infrlo/Neon service configuration, restarting or deploying;
- merging/retargeting/closing PRs or changing Draft state;
- incurring paid provider/billing/plan charges;
- calling Telegram subscription cancellation/refund APIs for real users.

Approval of a design is not approval of implementation or execution.

## 6. Critical path after decisions

1. Approve DEC-126-01 through DEC-126-03 target architecture.
2. Complete legal review and DEC-126-04/08.
3. Decide DEC-126-05/06/07.
4. Freeze canonical schema, migration order and rollback plan.
5. Obtain explicit source/DDL implementation approval.
6. Implement repositories/UoWs and caller migrations.
7. Wire AI, reminder, payment and deletion external operations.
8. Obtain test execution approval when permitted; run full acceptance matrix.
9. Complete independent legal/payment/security go/no-go.
10. Obtain explicit production deployment approval and verify the live result.

## 7. Deadline assessment

As of 2026-12-23, the target date 2027-01-02 is only ten calendar days away. The architecture documentation is substantially consolidated, but G34, multiple D decisions, legal retention, provider configuration, tariff approval, schema/source permissions and runtime verification remain open.

**Risk remains HIGH.** The date is not a guarantee. If a mandatory decision, test or release gate remains open, the correct status is blocked/no-go, not a reduced-scope launch or an unsupported readiness claim.

## 8. Execution record

- Consolidated pending decisions from G113 and G125 without re-opening approved D-03/A2/B3.
- Recommendations are clearly marked as recommendations, not owner approvals.
- No source code, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
