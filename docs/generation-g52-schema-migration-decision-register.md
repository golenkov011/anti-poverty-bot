# G52 — schema migration decision register and release dependencies

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: consolidated decision register; no owner decisions recorded, no DDL/migration/DB/test/Actions/production activity.

## 1. Purpose and evidence

G52 converts G25/G34/G36/G46–G51 into an object-group decision register. It distinguishes:
- source facts already established statically;
- proposed logical key shapes;
- owner decisions still open;
- evidence required before migration;
- safe migration/recovery strategy;
- release gates.

The word `confirmed` in G25 remains an internal classification status, not owner approval. All generation composite keys below remain proposals until D-07/G34 and explicit owner approval.

## 2. Decision register by object group

| Group | Objects | Proposed final ownership/key | Decisions required | Current gate |
|---|---|---|---|---|
| S0 — schema control | schema_migrations, manifests, checker (new design) | OPERATIONAL; migration_id + sequence + immutable checksum | G46 contract approval; exact bootstrap/baseline policy; D-08 test DB identity for isolated validation | DESIGN only |
| P1 — core profile/progress | user_answers, diagnostic_progress; user_answers_v2 transient | PRODUCT; (user_id,generation_id) | G34, D-07, D-08, D-02 key integrity, D-08 retention/access | Blocked before generation backfill |
| P2 — snapshots/plans/tasks | financial_snapshots, action_plan_revisions, action_tasks, plan_diagnostic_links, task_schedule_events | PRODUCT; proposed composite owner keys incl generation_id | G34, D-07, D-08; exact parent/child key and uniqueness design | Blocked pending exact FK/key contract |
| P3 — reminders | user_reminders, task_reminders | PRODUCT; generation-scoped preferences/occurrences | G34, D-06 unknown-send/in-flight policy, D-07, D-08, D-10 delivery/audit | Blocked for generation-aware workers |
| P4 — expense report | expense_breakdowns | PRODUCT; (user_id,generation_id) | G34, D-07, D-08 retention and expiry semantics | Blocked for backfill |
| C1 — consent projections | ai_consents, privacy_acceptances, terms_acceptances | CONSENT_EVIDENCE; replace mutable projection with immutable event ledger | D-02 key custody, D-03 evidence/policy version/retention/access, D-08 deletion/retention | MIXED/legacy review; no automatic backfill |
| PAY1 — payment evidence | payments, payment_intents, telegram_payment_events, telegram_subscription_chains, confirmed_payment_reviews, payment_recovery_confirmations, subscription_cancel_confirmations | PAYMENT; exact charge/payload/event keys, no generation_id | D-01 deletion ledger boundary, D-04 payment retention/entitlement, D-09 provider evidence/reconciliation, D-10 legal/operator authority | Keep separate; migration requires payment review |
| PAY2 — entitlement/lock | subscriptions, payment_user_locks | PAYMENT; source subscription state and lock identity | D-04 entitlement projection, D-01/D-09 recovery, D-10 access authority | G25 subscriptions = review; lock retention review |
| AI1 — AI request and reconciliation | ai_requests, ai_request_reconciliation_confirmations | MIXED_QUARANTINE until request/external operation/accounting identity split | D-02 global accounting/UNKNOWN exposure, D-05 in-flight revoke/delete, D-08 retention, D-09 provider evidence, D-10 admin authority | BLOCKED |
| AI2 — AI quota/provider spend | ai_usage | Split into generation-scoped user quota and global provider accounting ledger | D-02, D-05, D-08, D-09; G42 accounting design | BLOCKED; never migrate as one table |
| OPS1 — generation lifecycle | user_data_generations, generation_user_locks, generation_operations, generation_operation_steps, generation_operation_audit, generation_notification_outbox | OPERATIONAL; generation aggregate and durable operation journal | G34, D-01, D-02, D-03, D-08, D-09, D-10 | DESIGN only; no DDL |
| OPS2 — external operations | external_operations, external_operation_audit, external_operation_notifications | OPERATIONAL with strict PRODUCT/PAYMENT/OPERATIONAL domain checks | G34, D-02, D-03, D-05, D-08, D-09, D-10 | DESIGN only; adapters absent |
| OPS3 — deletion ledger | external_deletion_ledger_or_tombstones | OPERATIONAL; opaque subject reference + integrity proof | D-01 provider/region/failure domain, D-02 key custody, D-08 retention, D-09 restore replay | BLOCKED before delete/restore activation |
| C2 — immutable consent ledger | immutable_consent_evidence_ledger | CONSENT_EVIDENCE; event_id + policy/version + subject/generation reference | D-02 key custody, D-03 consent semantics, D-08 retention/deletion | BLOCKED before AI/consent lifecycle |

## 3. D-01 through D-10 owner decision register

| Decision | Required decision (from G28) | Evidence needed before implementation | Current status |
|---|---|---|---|
| D-01 | Deletion ledger provider, region and independent failure domain | Provider/region choice, durability/failure-domain evidence, API contract, replay/restore proof | OPEN |
| D-02 | HMAC/integrity key custody, rotation and recovery | Key custody owner, versioning, rotation/recovery runbook, access log and compromise response | OPEN |
| D-03 | Consent evidence lifecycle, retention and access | Consent event model, policy versions, grant/revoke semantics, access matrix and retention review | OPEN |
| D-04 | Payment retention and pending checkout treatment | Payment/charge/refund/recurring retention policy, pending/unknown handling, entitlement source of truth | OPEN |
| D-05 | AI in-flight data/cost/provider timeout policy | Provider success/timeout/unknown scenarios, accounting reservation/reconciliation and revoke/delete race policy | OPEN |
| D-06 | Telegram reminder unknown-send and in-flight revoke policy | Send timeout/duplicate semantics, deterministic occurrence identity, no-blind-resend policy and user revocation race | OPEN |
| D-07 | Legacy mapping versus quarantine | Exact source-to-generation mapping rules, ambiguity cases, synthetic dry-run and aggregate source evidence | OPEN |
| D-08 | Test DB identity and permission | Exact disposable DB/branch identity, isolation proof, allowed operations and separate written permission; runtime test window | OPEN |
| D-09 | Backup/restore ownership and deletion replay | Backup owner/provider/region, restore sequence, tombstone replay proof and post-restore worker gate | OPEN |
| D-10 | Legal, tax, consumer and operator/data-controller review | Actual operator model, jurisdictions, privacy/terms/refund/consumer wording, records and payment handling | OPEN |

No D decision is assumed from silence, historical technical defaults, a draft document or a G25 classification.

## 4. PK nullability remediation decision register

G50 identifies 22 columns. Their final migration grouping must follow ownership and final key design, not just SQL type:

### Product generation-key group
- `financial_snapshots.snapshot_id`
- `action_tasks.task_id`
- `task_schedule_events.event_id`
- `action_plan_revisions.plan_id`
- `plan_diagnostic_links.plan_id`
- `user_reminders.user_id`
- `task_reminders.task_id`
- `expense_breakdowns.user_id`

Final key strategy may change to composite generation keys. Approve final shape first (G34/D-07), then profile NULL/duplicate counts, then design one parent-first expand/backfill/switch sequence. Do not first migrate a single-column PK only to rebuild it again for generation scope.

### Payment group
- `payment_intents.payload`
- `payment_user_locks.user_id`
- `payments.charge_id`
- `telegram_subscription_chains.initial_charge_id`
- `subscription_cancel_confirmations.initial_charge_id`
- `confirmed_payment_reviews.charge_id`
- `telegram_payment_events.charge_id`
- `payment_recovery_confirmations.charge_id`
- `subscriptions.user_id`

Payment identifiers must remain exact and independent of product generation. Preflight null/duplicate groups and review charge/intent reconciliation; never synthesize or merge identifiers.

### Consent group
- `ai_consents.user_id`
- `privacy_acceptances.user_id`
- `terms_acceptances.user_id`

These projections must be replaced/related to approved immutable evidence semantics; D-03 before backfill. Do not infer historical grants or policy acceptance.

### AI quarantine group
- `ai_request_reconciliation_confirmations.request_id`
- `ai_requests.request_id`

Remain blocked until D-02/D-05/D-08/D-09. Correlate to external operation and provider accounting identity before final PK/FK design.

### Explicitly not a PK parity migration target
- `ai_usage` composite PK fields are explicitly NOT NULL in current source; however the table remains quarantined for accounting/ownership split.
- `user_answers.user_id` and `diagnostic_progress.user_id` use SQLite INTEGER PRIMARY KEY and PostgreSQL BIGINT PRIMARY KEY. Their future key changes are governed by generation migration, not the 22-column nullability batch.

## 5. Existing additive migration dependency register

| Migration candidate | Exact prerequisite | Recovery/rollback rule |
|---|---|---|
| Core money conversion | explicit opt-in, exact legacy schema, validated kopeck conversion, source backup | stop on custom object/unknown columns; preserve source and quarantine partial staging |
| action_tasks columns + plan backfill | exact table shape; deterministic plan mapping; duplicate check before unique index | checkpoint each additive column/backfill/index; no timestamp grouping if ambiguous |
| user_reminders columns | exact existing columns and default semantics | additive only; no rollback by dropping a column after new code writes it |
| payment_recovery_confirmations columns | exact charge/admin evidence; nullable legacy semantics reviewed | preserve unresolved rows; never invent missing user/auto-renew |
| payment_intents checkout columns | invoice intent identity and checkout lease semantics | exact payload/query ID; unknown external result reconciled, not blind retry |
| payments.status | prove legacy default 'paid' is historically valid | no mass default assumption without source evidence |
| subscriptions renewal/last charge | payments.status and latest authoritative paid charge available | preserve original Telegram cancellation charge separately from latest entitlement charge |
| ai_usage token/cost fields | D-02 split plan and global accounting design | blocked; no additive update/backfill while MIXED_QUARANTINE unresolved |
| task_reminders backfill | valid open task IDs, due_at, owner and existing opt-in gate | idempotent insert; no notification send during migration |

Current code performs several of these operations inside startup initializer. Migration candidates must be extracted into versioned steps only after approval. No code change is made by this register.

## 6. Required migration evidence package

Each future migration group must have:
1. immutable migration ID, source/manifest checksum and backend-specific SQL artifact checksum;
2. exact source DB identity and permission record;
3. read-only schema/data profile with aggregate counts only;
4. source backup and restore rehearsal;
5. explicit row disposition and quarantine report;
6. parent/child and unique-key dependency map;
7. expand/backfill/shadow/switch/contract steps;
8. crash-point recovery table and idempotency proof;
9. SQLite/PostgreSQL contract evidence;
10. test and reviewer sign-off;
11. postcondition report and registry receipt;
12. owner Go/No-Go.

## 7. Release gate mapping

| Gate | Required state before release |
|---|---|
| Schema versioning/readiness | G46 implemented, isolated tests passed, live schema manifest reconciled |
| Table ownership | G25 decisions approved; G48/G49 exact manifest completed |
| PK parity | All 22 risks remediated or explicitly shown not applicable by final key contract; backend parity tests pass |
| Generation lifecycle | G34 approved; SQLite/PostgreSQL adapters and operation recovery tests pass |
| Product migration | D-07 approved; no ambiguous row auto-mapped; cross-generation tests pass |
| Consent/privacy | D-03/D-08 approved; consent evidence and deletion tests pass |
| AI | D-02/D-05/D-09/D-10 approved; provider accounting/UNKNOWN/delivery reconciliation passes |
| Payments | D-01/D-04/D-09/D-10 approved; payment evidence preserved and entitlement consistency passes |
| Reminders | D-06/D-10 approved; no blind resend, revoke race and generation fences pass |
| Backup/restore | D-01/D-02/D-09 approved; deletion replay before worker startup verified |
| Commercial/legal | D-10 owner/legal review and terms/privacy/refund approval complete |

## 8. What may proceed without owner decisions

- Static source audits and manifest reconciliation.
- Pure state-machine and protocol refinement.
- Synthetic fixture design (not execution where test gate forbids it).
- Documentation of migration IDs/checkpoints/recovery states.
- Readback verification of repository artifacts.
- Static dependency analysis.

No implementation may convert a blocked owner decision into a default.

## 9. Next step — G53

Perform a static schema-to-runtime contract review: compare every declared column/index and proposed final key with the production storage APIs/callers, identify fields used in WHERE/JOIN/UPSERT/DELETE/worker scheduling, and highlight columns that require composite generation propagation. Do not implement or test.

## 10. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
