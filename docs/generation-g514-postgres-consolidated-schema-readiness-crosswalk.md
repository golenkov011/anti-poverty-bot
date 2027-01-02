# G514 — consolidated PostgreSQL schema readiness crosswalk

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Inputs: G372, G372-A, G374, G376, G395, G425, G426, G427, G485, G510, G511, G513.  
Scope: documentation-only crosswalk of approved logical decisions and missing physical schema evidence. No DDL, migration, manifest, database, test, Actions, runtime, merge or deployment changed.

## 1. Executive result

The repository has several separate PostgreSQL design packets and source-only adapters, but no single complete PostgreSQL commercial schema artifact that can support the complete payment settlement and USER_DATA capability set.

The existing packets must not be mistaken for an installable schema:
- G372 maps USER_DATA tables and records gaps.
- G372-A contains approved logical design decisions for the Authorization Fence/bootstrap, but explicitly does not authorize physical DDL, migration, target access or adapter implementation.
- G426 maps payment/subscription tables, but explicitly records that the commercial payment/subscription PostgreSQL schema artifact is missing.
- G425 maps the dedicated payment-user lock table, but is a proposal only.
- G510 maps three USER_DATA revision columns, but is a proposal only.
- G427/G506/G507 are source adapters and fake-driver tests, not PG17 schema or integration evidence.

**Verdict: schema readiness remains NOT READY.** No PostgreSQL settlement builder or runtime path may be enabled.

## 2. Logical schema crosswalk

| Schema family | Source of truth / mapping packet | Logical objects | Physical PostgreSQL status |
|---|---|---|---|
| Base diagnostic storage | `storage.py`, G372 | `user_answers`, `diagnostic_progress` | PostgreSQL DDL declared in source; live installation not verified |
| Authorization Fence | SQLite migration/domain contract, G372-A, G374 | `user_authorization_fences` | G372-A logical decisions approved; PostgreSQL physical artifact/runner/bootstrap not verified as complete |
| Migration receipts | G376 and migration-ledger decisions | `schema_migrations` and immutable receipts | Design/source artifacts exist; complete target install/readiness evidence not established |
| ExternalOperation | G395 and existing operation contracts | operation identity, aliases, audit and leases | Schema source artifact exists; live installation not verified |
| Payment scope lock | G425 | `payment_user_locks` | Logical mapping only; no approved/executed PG migration |
| Payment and subscription core | G426 | `payment_intents`, `payments`, `subscriptions`, `telegram_subscription_chains`, `confirmed_payment_reviews`, `telegram_payment_events`, refund/recovery evidence and confirmations | Mapping proposal only; G426 states the nine commercial table PostgreSQL schema artifact is absent |
| Payment inbox receipt | G427 | `telegram_payment_events` | Adapter source exists; schema still depends on G426 and PG17 tests |
| Subscription-update inbox | G485 SQLite migration + G426 mapping | `telegram_subscription_update_inbox`, `telegram_subscription_update_conflicts` | SQLite source schema and PostgreSQL mapping exist; separate PostgreSQL migration absent |
| USER_DATA revisions | G510 | `action_tasks.task_revision`, `task_reminders.schedule_revision`, `user_reminders.schedule_revision` | Logical mapping proposal only; no physical migration |
| Other USER_DATA | G372 | Privacy, AI, tasks, reminders, financial history, expense breakdowns, plans, snapshots and diagnostic links | Shared commercial DDL exists in source for many tables; schema constraints, fence and complete migration/readiness remain incomplete |

The word “declared” above refers to repository source artifacts only. It is not evidence that a specific database has these objects installed.

## 3. Payment table inventory that must be covered together

The complete settlement state machine reads or writes these table families in one caller-owned transaction:

- `telegram_payment_events`: durable event receipt and state;
- `payment_intents`: invoice identity, lifecycle and recurring-consent evidence;
- `payments`: immutable charge and paid/refunded status;
- `subscriptions`: active entitlement, initial charge, latest charge and expiry;
- `telegram_subscription_chains`: recurring chain identity, latest charge, expiry, provider state and tri-state auto-renew;
- `confirmed_payment_reviews`: immutable event review evidence and resolution state;
- `payment_user_locks`: per-user payment serialization;
- `payment_recovery_confirmations` and related recovery evidence: recovery proof and idempotency.

The subscription-update inbox/conflict tables are a separate state machine and must not be conflated with `telegram_payment_events`. Refund and cancellation ExternalOperation state remains owned by the approved ExternalOperation model, not by an invented parallel payment journal.

## 4. Per-column representation decisions already recorded

Preserve the following mappings rather than relying on driver coercion:

- PostgreSQL native BOOLEAN: `telegram_payment_events.is_recurring`, nullable `is_first_recurring`; base `user_answers` booleans; Authorization Fence `dispatch_blocked`.
- INTEGER 0/1 flags in existing commercial mapping: review flags, subscription auto-renew and reminder/task flags where the source DDL declares integers.
- TEXT tri-state `telegram_subscription_chains.auto_renew`: values such as enabled/disabled/unknown remain distinct from integer and boolean flags.
- BIGINT identifiers/counters/monetary values where G372/G426/G510 declare them; reject invalid bounds, do not clamp or wrap.
- TEXT ISO timestamps for initial parity; do not assume lexicographic chronological ordering across mixed offsets or naive values.
- `expense_breakdowns.data_json` remains TEXT in the current logical contract; do not silently switch to JSONB.

Any proposed type change needs a separate reviewed mapping and migration contract.

## 5. Hard blockers before physical schema work can be accepted

1. **One coherent immutable schema artifact:** reconcile G372 USER_DATA, G372-A fence, G374 fence schema, G376 migration ledger, G395 ExternalOperation, G425 payment lock, G426 payment tables/inboxes and G510 revision columns. Do not copy SQLite DDL verbatim.
2. **Migration receipt and runner contract:** stable never-reused keys, exact-byte checksums, monotonic version, immutable success receipts, transactional DDL/receipt semantics, and failure recovery must be verified for PostgreSQL specifically.
3. **Fence bootstrap:** preserve the approved version-zero blocked bootstrap; never infer authorized restore from an old privacy acceptance. A missing fence remains fail-closed.
4. **Ownership/constraints:** table-by-table positive-ID, status, uniqueness, FK/delete semantics and index review. Do not add cascade deletion to payment/audit evidence.
5. **Row and timestamp contract:** one named-column row mapping convention, per-column bool/int binding and exact timestamp serialization/parsing.
6. **Schema compatibility:** existing source DDL and adapter SQL must agree exactly on every table/column/type/nullability/default/index used by the adapter.
7. **Separate verification gate:** an exact isolated PostgreSQL 17 target must be explicitly named and approved before catalog inspection or test execution. No target may be inferred from environment variables, branch/project names or connection settings.

## 6. Approval boundaries

Already approved logical decisions in G372-A do not authorize:
- authoring or applying physical DDL/migrations;
- creating or changing schema manifests/checksums/receipts;
- inspecting Neon, production, Infrlo or any live database;
- bootstrapping users or seeding fence rows;
- running PostgreSQL integration tests or changing test targets;
- adding roles/grants or changing connection configuration;
- switching runtime backend, enabling sales, merging or deploying.

This crosswalk itself is documentation only. Any of those activities needs the corresponding separate owner approval.

## 7. Recommended next dependency order

1. Conduct a final table/column/type crosswalk against the current source DDL and all approved logical decisions; record unresolved fields without guessing.
2. Prepare a PostgreSQL-specific physical schema decision packet, including exact artifact boundaries and migration receipt semantics. Keep it design-only until owner approval.
3. After physical schema approval, separately request approval to author immutable DDL/migration artifacts.
4. Separately approve one isolated PG17 target and read-only catalog inspection.
5. Only after schema and target gates, complete adapters and the purpose-bound builder.
6. Execute PG17 integration/concurrency/failure tests only after explicit test-target approval.
7. Reassess payment runtime only after complete protocol parity and separate production approval.

## 8. Non-actions and final status

No DDL or migration was authored or executed. No schema manifest/checksum/receipt was changed. No database, Neon, SQLite or Infrlo was accessed. No roles, grants, providers, Telegram or AI services were touched. No tests, compile or Actions were run. No runtime wiring, merge or deployment occurred.

**Final status: PostgreSQL schema, payment settlement and USER_DATA remain NOT READY.** The current source-only adapters must remain uncomposed and fail-closed.
