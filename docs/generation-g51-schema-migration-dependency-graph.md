# G51 — schema migration dependency graph and recovery ordering

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static dependency proposal only. No DDL, DB access, migration, test or deployment executed.

## 1. Purpose

G51 connects:
- current schema and 22 PK nullability parity risks from G49/G50;
- current additive migrations/backfills in `storage.py` and `commercial_storage.py`;
- proposed generation ownership/key strategies in G25;
- lifecycle/AI/payment dependencies from G29–G45.

The graph is a semantic migration order, not a physical FK graph. Current DDL declares few/no FK constraints for these business relations, so dependencies below come from code paths, key strategy proposals and data semantics. All edges must be revalidated during implementation.

## 2. Hard prerequisite layer — no table migration before decisions

| Gate | Required outcome | Dependent work |
|---|---|---|
| G34 | Approved lifecycle aggregate, states, immutable procedure registry, close/replay semantics | Generation foundation DDL/adapters |
| D-01 | External deletion ledger/tombstone authority and restore replay | Account deletion/backup recovery |
| D-02 | Global provider budget, UNKNOWN exposure and accounting ownership | AI accounting and quota split |
| D-03 | Immutable consent evidence, policy version and evidence semantics | Consent ledger and AI consent migration |
| D-04 | Subscription/entitlement bounded-context ownership | Payment projection and product feature gate |
| D-05 | In-flight AI/revoke/delete serialization | AI request lifecycle and AI table split |
| D-07 | Generation identity, legacy mapping/backfill and no-inference rules | Product table key migration |
| D-08 | Retention/access/deletion rules | Product and consent migration/deletion |
| D-09 | Provider correlation/evidence/reconciliation | External operation and payment/AI evidence |
| D-10 | Delivery fencing, admin authority and audit | Reminder/AI delivery and notifications |

The G25 statuses `confirmed` are proposal classification labels, not evidence that these gates have been approved by the owner.

## 3. Logical dependency graph

```mermaid
flowchart TD
  A[Owner decisions G34 / D-01..D-10] --> B[Schema registry + read-only preflight]
  B --> C[Backup and source inventory]
  C --> D[Backend expand migrations]
  D --> E[Operational generation foundation]
  E --> F[Consent evidence and deletion ledger]
  E --> G[Payment bounded context stays separate]
  F --> H[Product generation backfill]
  G --> I[Verified entitlement projection]
  F --> J[AI request/accounting split]
  J --> K[AI provider/delivery fences]
  H --> L[Shadow validation]
  I --> L
  K --> L
  L --> M[Switch + postconditions]
  M --> N[Contract migrations after compatibility window]
```

This diagram shows sequencing only. Payment data does not receive generation_id. PRODUCT rows become generation-scoped only under the approved G25/G34 design. PAYMENT and OPERATIONAL rows retain their separate bounded contexts.

## 4. Current additive migration dependency matrix

| Current operation | Target | Prerequisite | Dependent operation | Risk / treatment |
|---|---|---|---|---|
| SQLite legacy ruble→kopeck rebuild | `user_answers` via `user_answers_v2` | Explicit opt-in; exact legacy column set; no custom indexes/triggers/non-PK indexes | Generation backfill for profile | Existing rebuild is destructive swap; staging leftovers mean PARTIAL_MIGRATION; do not auto-clean |
| PostgreSQL money conversion | `user_answers` | Exact legacy columns and value validation; explicit opt-in | Generation backfill for profile | In-place rename/type/default/nullability updates; must be versioned and checksum-bound |
| Create `task_reminders` and backfill open tasks | `task_reminders` from `action_tasks` | `action_tasks` exists; due_at/status/user_id are valid | Task reminder generation scope | Preserve idempotency; reminder delivery still needs generation fence |
| Add `action_tasks.schedule_locked` | `action_tasks` | Table exists | Scheduling behavior | Additive, default 0; validate existing rows |
| Add `action_tasks.plan_id` | `action_tasks` | Table exists; legacy plan grouping rule approved | Backfill legacy plan_id | Current code derives from user_id + created_at; ambiguous grouping must be quarantined if not deterministic |
| Add `action_tasks.supersedes_task_id` | `action_tasks` | Table exists | Create unique partial `idx_action_tasks_supersedes` | Index must be created only after duplicate check |
| Backfill `action_tasks.plan_id` | `action_tasks` | Column exists; exact stable grouping evidence | Plan/task generation mapping | Do not use timestamp heuristic if collisions or ambiguity exist |
| Add reminder preference columns | `user_reminders` | Table exists | Timezone/daily schedule behavior | Defaults must be explicit; validate timezone names and time values separately |
| Add `payment_recovery_confirmations.user_id` and `auto_renew` | Recovery confirmation | Table exists; source charge/admin evidence | Recovery review | Nullable fields currently reflect incomplete legacy evidence; no invented values |
| Add checkout claim fields | `payment_intents` | Table exists | Checkout claim/lease protocol | Keep exact invoice/query identity; no blind retries |
| Add subscription renewal fields | `subscriptions` | Table exists | Entitlement projection | Depends on payment chain semantics and D-04 |
| Add `payments.status` | `payments` | Table exists; legacy default 'paid' explicitly reviewed | Backfill subscription last charge | Verify that default is historically correct before any migration |
| Backfill `subscriptions.last_payment_charge_id` | `subscriptions` from `payments` | `payments.status` exists and paid rows are authoritative | Recurring billing cancellation/reconciliation | Preserve original `telegram_charge_id`; never replace it with latest charge |
| Add token/cost fields | `ai_usage` | Existing table | AI request accounting | MIXED_QUARANTINE; do not run as an independent future migration until D-02/D-05 approve split |

Current source runs some CREATE/ALTER/backfill operations inside `init_commercial_db()`. G46/G49/G50 require moving them into explicit migration IDs before a safe release gate can be claimed. G51 does not change this code.

## 5. Proposed generation foundation dependencies

### 5.1 Control plane first

1. `user_data_generations` — canonical user generation state; exact key and state transitions depend on G34.
2. `generation_user_locks` — per-user serialization; depends on lock ordering/transaction semantics.
3. `generation_operations` — lifecycle operation parent; unique unresolved operation semantics.
4. `generation_operation_steps` — depends on operation parent; durable checkpoint/recovery.
5. `generation_operation_audit` — immutable event identity; retention/access decision.
6. `generation_notification_outbox` — durable notification intent, not proof of business completion.
7. `external_operations` — independent external side-effect journal with domain-specific scope.
8. `external_operation_audit` and `external_operation_notifications` — depend on external operation identity.
9. `external_deletion_ledger_or_tombstones` — D-01 and restore/replay design; must be effective before workers resume after restore.
10. `immutable_consent_evidence_ledger` — D-03, D-02 key custody and retention decision.

No concrete adapters/DDL until G34 and relevant D decisions are approved.

### 5.2 PRODUCT generation backfill

The G25 proposal expects composite generation ownership keys:

| Product object | Proposed key / ownership | Semantic dependency |
|---|---|---|
| `user_answers` | (user_id, generation_id) | Generation parent; money schema must be known first |
| `diagnostic_progress` | (user_id, generation_id) | Generation parent; payload remains separately versioned |
| `financial_snapshots` | (user_id, generation_id, snapshot_id) | Completed profile/diagnostic snapshot |
| `action_plan_revisions` | (user_id, generation_id, plan_id) | Parent plan identity |
| `action_tasks` | (user_id, generation_id, task_id) | Plan revision; preserve supersedes relationship |
| `plan_diagnostic_links` | Composite generation owner FK | Depends on both plan revision and financial snapshot |
| `task_schedule_events` | Composite generation owner FK | Depends on owning task identity |
| `task_reminders` | (user_id, generation_id, task_id) | Depends on task and schedule; pre-send fence required |
| `user_reminders` | (user_id, generation_id) | Generation-scoped preferences; worker must carry generation |
| `expense_breakdowns` | (user_id, generation_id) | Report retention and expiry policy |

This table is proposal data from G25, not an approved schema. `plan_diagnostic_links` and `task_schedule_events` need exact composite FK shape before DDL.

Product ordering:
- create/activate generation and control-plane fences;
- validate/normalize legacy profile money representation;
- create immutable mapping from legacy user-owned rows to exactly one generation only where evidence is unambiguous;
- backfill parent entities before dependent rows (snapshots/plans/tasks before links/events/reminders);
- validate counts, uniqueness, owner references and no cross-generation joins;
- dual-read/shadow compare before cutover;
- retain source evidence and rollback route until approved contract phase.

No inference of generation from timestamp, current consent, subscription or most recent profile is permitted.

## 6. PAYMENT dependency graph — separate from generation

Payment tables remain PAYMENT bounded context and must not receive product `generation_id`:

- `payment_intents` → `telegram_payment_events` (event receipt/reconciliation by exact payload/charge evidence);
- `payments` → `telegram_subscription_chains` (initial and recurring charge evidence);
- `telegram_subscription_chains` → `subscription_cancel_confirmations` (exact chain cancellation review);
- `telegram_subscription_chains` / `payments` → `subscriptions` (entitlement projection, D-04);
- `payment_recovery_confirmations` and `confirmed_payment_reviews` reference exact payment charge and admin review evidence;
- `payment_user_locks` serializes checkout; its retention and cleanup policy require review.

These are semantic links, not current declared foreign keys. D-01/D-04/D-09 and legal retention policy must be closed before payment data migration/cleanup. Account deletion must not erase required payment evidence.

## 7. AI and consent dependencies — quarantine boundary

1. `ai_consents`, `privacy_acceptances`, `terms_acceptances` are current mutable projections; first define immutable evidence and policy-version semantics under D-03.
2. `ai_requests` must be correlated to external operation identity and provider accounting event under G41–G44.
3. `ai_usage` must be split into generation-scoped user quota and global provider spend under G42/D-02.
4. `ai_request_reconciliation_confirmations` must preserve unresolved review evidence and exact request/accounting identity.
5. AI request provider call, settlement, UNKNOWN reconciliation and final Telegram delivery fence depend on G44 + G34 + D-02/D-03/D-05/D-08/D-09/D-10.
6. No AI table backfill or deletion-ledger coupling before these decisions. No generic PK repair may bypass quarantine.

## 8. Required order for the 22 PK parity corrections

The 22 corrections from G50 cannot be applied as one blind batch.

- **Product keys** (financial snapshots, tasks, plans, links, schedule events, reminders, expense report): coordinate with G25 generation composite key design. Adding explicit NOT NULL to current user_id/natural keys may be necessary, but current single-column PK may be replaced/expanded. Decide final PK first, then preflight, then one controlled migration group.
- **Payment keys** (intents, payments, chains, cancel/recovery/review/event tables, subscriptions, payment locks): preserve payment bounded context and exact charge/payload identity; correct explicit nullability only after read-only preflight and D-01/D-04/D-09.
- **Consent keys** (AI/privacy/terms projections): defer until immutable consent evidence migration approved under D-03.
- **AI keys** (requests and reconciliation): remain blocked under D-02/D-05/D-08/D-09.
- **ai_usage** is not one of the 22 nullability mismatches, but remains blocked for ownership/accounting split.

No table should be rebuilt before final PK/FK/unique-key shape is approved. Avoid doing a one-column NOT NULL migration followed immediately by a second destructive composite-key migration.

## 9. Recovery and rollout sequencing

1. Read-only preflight and approved backup/recovery rehearsal.
2. Schema registry baseline with immutable migration IDs/checksums.
3. Expand-only additive schema phase.
4. Control-plane tables and adapters behind disabled feature flags.
5. Consent/deletion evidence foundations.
6. Payment bounded-context validation without generation transfer.
7. Product parent-first backfill and dependent child backfill.
8. AI accounting/external-operation split after all decisions.
9. Shadow reads and parity checks.
10. Explicit owner approval to switch writers/readers.
11. Runtime regression and fault-injection tests.
12. Contract/cleanup phase only after compatibility window, deletion replay and rollback evidence.

Any partial/unknown outcome => PARTIAL_MIGRATION / NEEDS_REVIEW; no automatic retry of non-idempotent steps and no destructive rollback.

## 10. Next step — G52

Prepare a static migration decision register that lists each object group, final key shape required, owner decision(s), evidence prerequisite, migration strategy, rollback/recovery requirement and release gate. It must distinguish what can be designed now from what remains blocked by owner approval.

## 11. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
