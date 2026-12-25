# G125 — dependency-ordered implementation and approval packet

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** CONSOLIDATED PLAN / APPROVAL GATES OPEN / NO SOURCE CHANGES  
**Целевой срок:** 2027-01-02  
**Основание:** G98–G124, D-03 model C, approved A2/B3, current owner decision register.

## 1. Purpose

G125 consolidates the static architecture and source audits into one dependency-ordered implementation plan. It identifies:
- source and schema work packages;
- exact prerequisites and owner decisions;
- work that can proceed in parallel;
- acceptance evidence required to close each package;
- release-critical dependencies;
- the conditional path to 2027-01-02.

The target date is a planning constraint, not permission to bypass legal, owner, security, payment, testing or production gates. No product feature is removed or deferred by this plan.

## 2. Current baseline

The current branch contains:
- substantial legacy product, payment, AI, reminder and paid-wizard functionality;
- pure generation models, readiness contracts and application ports;
- pure Product/Generation/ExternalOperation/Reminder contracts and coordinator design;
- extensive architecture/source inventories G98–G124.

However, the live runtime still uses user_id-keyed storage for major product flows, MemoryStorage for FSM, legacy reminder worker paths, and AI provider calls without generation-bound provider/response authorization. The external-operation and reminder Protocols are not yet wired to concrete runtime adapters.

**No end-to-end generation-scoped implementation has been proven.** Existing contracts and documentation are not runtime readiness evidence.

## 3. Approval register: what is already approved

| Decision | Approved scope | Explicit limit |
|---|---|---|
| D-03 model C | account-scoped consent evidence; generation-scoped authorization; shared lifecycle fence | does not approve source/schema/DB/tests/deploy |
| A2 | isolate legacy snapshots without generation_id; no heuristic reassignment; later retention-governed deletion | does not approve archive DDL, data migration or retention duration |
| B3 | minimal append-only consent events and separate minimal deletion receipt | does not approve event DDL, legal basis or retention duration |
| Create readiness_contracts.py | exact new pure source file | no other new source module implicitly approved |
| Create application_ports.py | exact new pure source file | no other new source module implicitly approved |

## 4. Approval register: blocking decisions and inputs

| Gate | Decision/input needed | Why it blocks | Current state |
|---|---|---|---|
| G34 | lifecycle state machine, procedure registry, close/revoke saga and recovery semantics | generation open/close and external operation fencing | OWNER REVIEW PENDING |
| D-01 | exact lifecycle/generation ownership decision | source/schema scope | PENDING |
| D-02 | operator reconciliation evidence ownership and retention | AI/payment/lifecycle review records | PENDING |
| D-05 | split global AI spend, per-user quota, request lifecycle and operator evidence | AI accounting and deletion scope | PENDING |
| D-07 | generation ownership for product tables and exact keys/FKs | product schema/backfill | PENDING |
| D-08 | legacy data mapping/quarantine and progress recovery policy | migration correctness | PENDING |
| O-113-01..10 | retention categories, purpose, triggers, duration, exceptions and backup treatment | archive, consent and deletion DDL/purge design | PENDING |
| AI decision | provider, verified model price, max budget, quota, provider data handling | AI can be enabled safely only after cost/consent gates | PENDING |
| tariff decision | final prices/features/renewal terms and support/refund operator | payment sales configuration | PENDING |
| legal/operator | responsible operator, jurisdiction, legal form, notices, legal basis and retention review | commercial launch gate | PENDING |
| wizard policy | whether expense/debt/savings drafts stay ephemeral or become protected durable drafts | storage and retention scope | PENDING |

The approved D-03/A2/B3 principles must not be re-opened as if unapproved. Their implementation details and legal/owner dependencies remain open.

## 5. Work-package dependency graph

```text
Owner decisions + legal inputs
          |
          v
G34 lifecycle + D-01/D-02/D-05/D-07/D-08 closure
          |
          v
Canonical schema + migration matrix + rollback plan
          |
          v
Composed UoW + repositories/adapters + readiness gate
          |
          +---------------------+---------------------+
          |                     |                     |
          v                     v                     v
Product generation       Consent/deletion       Payment isolation
and caller migration     event/lifecycle        + payment operations
          |                     |                     |
          +---------------------+---------------------+
                                |
                                v
                    External side-effect wiring
                    AI / reminders / Telegram
                                |
                                v
                    Acceptance and failure tests
                                |
                                v
                  release review / explicit approval
                                |
                                v
                 controlled deployment and smoke test
```

This graph is dependency order, not a claim that the stages have been completed.

## 6. Work packages

### WP-01 — owner decisions and legal inputs

**Scope**
- close G34 and required D-01/D-02/D-05/D-07/D-08 decisions;
- complete O-113 retention register with qualified legal review;
- approve AI provider/budget/data handling;
- approve final tariff and support/refund responsibility;
- decide paid wizard draft persistence.

**Outputs**
- versioned owner decision record;
- legal review notes and approved user-facing notices;
- explicit scope for schema/source changes.

**Blocking:** all state-changing implementation in dependent areas.

### WP-02 — canonical schema and migration plan

**Scope**
- generation tables and exact composite owner keys;
- A2 archive isolated from normal ProductRepository and generic cleanup;
- B3 consent events, projection and deletion receipt;
- mixed AI tables split per D-05/D-02;
- lifecycle journal and external-operation journal;
- payment tables remain payment-owned;
- foreign keys, unique indexes, delete rules, transaction boundaries;
- SQLite/PostgreSQL parity and migration/rollback contract.

**Inputs:** WP-01, G112–G119, D-07/D-08.  
**Outputs:** approved DDL specification, migration ordering, backfill/quarantine and rollback packet.

### WP-03 — composed transaction and repository adapters

**Scope**
- one physical connection/transaction for each composed use case;
- transaction-bound capability views;
- SQLite and PostgreSQL adapters;
- generation/consent/product/payment repository boundaries;
- schema readiness and fail-closed behavior.

**Inputs:** WP-02, G105–G107.  
**Outputs:** adapter implementation plan, source changes after explicit approval, contract parity tests.

### WP-04 — product generation and caller migration

**Scope**
- profile/progress/diagnostic finalization;
- financial snapshots and history;
- plans, tasks, schedule history and reminders;
- paid expense reports;
- immutable UserDataContext at scenario entry and through every caller;
- no user_id-only fallback for generation-owned reads/writes.

**Inputs:** WP-02/WP-03, G108, G119–G121.  
**Outputs:** closed PRODUCT caller rows, generation-scoped repository operations and acceptance evidence.

### WP-05 — consent, revoke and deletion lifecycle

**Scope**
- B3 accepted/revoked event stream and current projection;
- D-03 authorization fence;
- G34 versioned close saga and checkpoints;
- A2 archive exclusions from ordinary cleanup;
- separate minimal deletion receipt;
- legal retention and backup treatment;
- resumable unknown/review states.

**Inputs:** WP-01/WP-02/WP-03.  
**Outputs:** verified lifecycle implementation and deletion/revoke acceptance evidence.

### WP-06 — payment isolation and external payment operations

**Scope**
- keep payment identity independent from generation identity;
- exact Telegram charge, invoice payload, amount/currency and chain matching;
- checkout/activation/renewal/cancellation/refund reconciliation;
- external-operation envelope in PAYMENT domain;
- separate product follow-up operation after verified payment;
- payment record retention only as approved by WP-01.

**Inputs:** WP-01, WP-02/WP-03, existing payment integrity work.  
**Outputs:** payment operation adapter and payment acceptance evidence.

### WP-07 — AI accounting, provider and delivery

**Scope**
- separate global provider spend, per-user quota, request lifecycle and operator evidence;
- explicit AI consent;
- provider-call authorization and separate response-delivery authorization;
- minimized/redacted payload;
- provider UNKNOWN and settlement reconciliation;
- no response delivery after revoke/close authorization denial;
- preserve incurred cost even when delivery is denied.

**Inputs:** WP-01 D-05/D-02 and AI decision, WP-02/WP-03, G122–G124.  
**Outputs:** AI runtime wiring and cost/consent/failure acceptance evidence.

### WP-08 — reminder queue and delivery

**Scope**
- occurrence identity bound to UserDataContext;
- durable lease and fencing version;
- short-lived delivery authorization;
- exact generation/task ownership;
- Telegram delivered/unknown receipt;
- no automatic resend after ambiguous send;
- worker restart and multi-instance behavior according to approved topology.

**Inputs:** WP-01/WP-02/WP-03, D-03, G122–G124.  
**Outputs:** reminder adapter/worker and delivery-race acceptance evidence.

### WP-09 — Telegram state carriers and recovery

**Scope**
- FSM context and wizard restart behavior;
- diagnostic progress generation binding;
- update/callback idempotency and stale event rejection;
- user-facing messaging aligned with authoritative operation state;
- explicit policy for ephemeral vs durable paid drafts.

**Inputs:** WP-01, WP-03–WP-08.  
**Outputs:** state-carrier implementation and replay/restart acceptance evidence.

### WP-10 — release verification

**Scope**
- static checks, unit tests, integration tests, SQLite/PostgreSQL parity;
- concurrency, duplicate, stale context, revoke race, provider timeout, payment unknown, Telegram unknown and deletion replay;
- security/privacy review;
- payment/legal readiness;
- controlled deploy and smoke test only after explicit approval.

**Inputs:** WP-01–WP-09.  
**Outputs:** complete evidence bundle and owner go/no-go.

## 7. Parallelizable work

The following streams can be developed independently after their own approvals:
- PAYMENT domain schema/adapter and reconciliation;
- PRODUCT schema/repositories/caller migration;
- CONSENT/lifecycle event and close saga;
- AI accounting/provider adapter;
- reminder queue/worker adapter;
- Telegram FSM/update envelope.

Shared dependencies that cannot be parallelized independently:
- canonical lock order;
- physical schema and ownership classification;
- G34 close/revoke semantics;
- D-05 AI accounting split;
- test contracts and release readiness model.

Do not create competing definitions of UserDataContext, payment identity, operation envelope, consent evidence or lock order in parallel branches.

## 8. Conditional schedule to 2027-01-02

| Window | Intended work | Critical condition |
|---|---|---|
| 23–24 Dec | close static architecture, G125–G127 packets, owner decision requests | no implementation claims |
| 24–26 Dec | owner/legal decisions and approved schema/source scope | required owner/legal responses arrive |
| 26–29 Dec | implement schema/adapters and independent product/payment/lifecycle workstreams | explicit source/DDL approval |
| 29–31 Dec | integrate AI/reminders/FSM and close caller inventory | architecture and schema gates closed |
| 01 Jan | run permitted tests/Actions after quota reset; fix critical failures | Actions quota restored; runtime test gate lifted |
| 02 Jan | full acceptance review and controlled launch decision | all critical acceptance/legal/payment gates pass and deployment separately approved |

**Schedule risk: HIGH / conditional.** The current date is 2026-12-23 and multiple owner/legal decisions plus source/DDL implementation remain open. The 2027-01-02 date is not presently evidenced as achievable. No feature is removed to create an artificial green status. If a mandatory gate remains open, launch must be blocked rather than misrepresented as ready.

## 9. Explicit permissions still required

The following actions require separate explicit user approval under the existing project restrictions:
1. creation/modification of any source module beyond the two already approved files;
2. DDL/schema changes, migrations, data backfill or database inspection;
3. runtime tests/compile/Actions before 2027-01-01;
4. any tests/Actions after 2027-01-01 if the existing test-run gate still requires a separate approval;
5. production or test DB writes, service configuration, restart or deployment;
6. PR merge/retarget/close/draft-state changes;
7. paid provider, billing or plan changes;
8. Telegram API operations involving real subscriptions/refunds.

A broad “Продолжай” does not override these specific permission boundaries.

## 10. Critical path and owner action list

The critical path is:

1. G34 and required D decisions;
2. legal/retention and AI/payment owner inputs;
3. approved schema + migration/rollback packet;
4. composed UoW and adapters;
5. generation-scoped product and consent/lifecycle implementation;
6. payment/AI/reminder external-operation wiring;
7. acceptance evidence and release review.

Until steps 1–3 close, source implementation that depends on their semantics risks rework or unsafe migration. Static audit/documentation can continue without those approvals.

## 11. Proposed acceptance gates (not created or run)

- **PLAN-01** every source module has an approved work package and dependency.
- **PLAN-02** every schema object has one owner or explicit mixed quarantine status.
- **PLAN-03** all 140 G54 caller rows close with evidence or remain explicitly open.
- **PLAN-04** A2 archive cannot be reached by ordinary product reads or generic cleanup.
- **PLAN-05** B3 event stream and current projection preserve accepted/revoked order.
- **PLAN-06** D-03 fence blocks new authorizations after close/revoke commit.
- **PLAN-07** PAYMENT operations remain independent of product generation.
- **PLAN-08** AI spend, quota, request and operator evidence are separate.
- **PLAN-09** reminders and AI response delivery require fresh authorization.
- **PLAN-10** UNKNOWN outcomes are reconciled and never blindly retried.
- **PLAN-11** all SQLite/PostgreSQL contract and concurrency tests pass.
- **PLAN-12** legal/payment/security go/no-go is signed before real sales.
- **PLAN-13** deployment and production smoke test have explicit approval and evidence.

These are proposed gates only. No tests were added or run.

## 12. Current go/no-go

**Architecture preparation:** CONTINUING  
**Implementation readiness:** BLOCKED BY OWNER/LEGAL/SCHEMA APPROVALS  
**Runtime verification:** NOT COMPLETE  
**Real payments:** NO-GO  
**Commercial launch:** NO-GO until all required gates pass  
**Target date:** 2027-01-02, HIGH RISK / CONDITIONAL

## 13. Next documentation-only step

Prepare G126: a compact owner decision packet listing only the concrete decisions that unblock the critical path, with exact proposed defaults, consequences of each option, and explicit separation between architecture decisions already approved and decisions that still require the user's approval. Do not silently fill pending decisions.

## 14. Execution record

- G125 consolidates G119–G124 findings and G106 lock-order baseline.
- Existing approved decisions A2/B3/D-03 are preserved within their stated scope.
- Pending owner/legal decisions are not inferred from “Продолжай”.
- No source code, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
