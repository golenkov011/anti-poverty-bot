# G516 — PostgreSQL startup schema inventory drift audit

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Scope: read-only comparison of current source against G390 and the G514/G515 migration-readiness conclusions. Documentation only.

## 1. Executive result

A fresh read of the current branch's `commercial_storage.py` found a source-inventory drift that was not represented in G390's original 2026-12-28 count.

G390 correctly recorded its baseline at commit `783964f99c68860d3e30383ec29d66e9aaef0c76`:
- 23 commercial CREATE TABLE statements;
- 9 commercial CREATE INDEX statements;
- 16 additive column changes (13 explicit ALTERs + 3 dynamic ai_usage ALTERs);
- 3 data backfills.

The current source still has 23 commercial tables and 9 indexes, and the same three backfills. However, it now contains an additional compatibility loop for five recurring-consent columns on each of `payment_intents` and `payments`. These ten conditional ALTER operations are not listed in G390.

**Current source count: 26 additive column changes**, when counted as conditional column additions:
- 13 explicit changes from G390;
- 3 dynamic `ai_usage` changes from G390;
- 10 recurring-consent compatibility additions newly present in current source.

This is a source-level count, not a claim that all 26 changes execute on a fresh database. Each is conditional on the corresponding column being absent.

## 2. Current-source delta: ten recurring-consent additions

The current `commercial_storage.init_commercial_db()` includes the following compatibility loop:

| Table | Column | Type |
|---|---|---|
| `payment_intents` | `recurring_consent_version` | TEXT |
| `payment_intents` | `recurring_consent_text_hash` | TEXT |
| `payment_intents` | `recurring_consent_accepted_at` | TEXT |
| `payment_intents` | `recurring_consent_action_id` | TEXT |
| `payment_intents` | `recurring_consent_period_days` | BIGINT |
| `payments` | `recurring_consent_version` | TEXT |
| `payments` | `recurring_consent_text_hash` | TEXT |
| `payments` | `recurring_consent_accepted_at` | TEXT |
| `payments` | `recurring_consent_action_id` | TEXT |
| `payments` | `recurring_consent_period_days` | BIGINT |

These columns are also present in the current fresh-table CREATE definitions. The conditional ALTERs exist for older databases and are still part of the ordinary startup DDL surface.

The additions matter to commercial schema parity because they carry recurring-consent evidence. They must be included in the future immutable PostgreSQL schema/migration inventory, with the same nullability and accepted-value semantics as the source. This audit does not define new constraints or backfill values.

## 3. Current inventory reconciliation

| Item | G390 baseline | Current source | Result |
|---|---:|---:|---|
| Commercial CREATE TABLE statements | 23 | 23 | unchanged |
| Commercial CREATE INDEX statements | 9 | 9 | unchanged |
| Conditional additive column changes | 16 | 26 | +10 recurring-consent columns |
| Data backfills in startup | 3 | 3 | unchanged |
| Base tables in `storage.init_db()` | 2 | 2 | unchanged |
| PostgreSQL `information_schema` introspection | 7 queries | 7 queries | still hard-coded to `public` |

The three existing backfills remain:
1. create task reminders for existing open tasks;
2. assign legacy plan IDs to action tasks with an empty plan ID;
3. populate active subscriptions' `last_payment_charge_id` from the latest paid payment.

The base PostgreSQL tables remain `user_answers` and `diagnostic_progress`. The legacy money-schema migration check remains in `storage.init_db()`, with its separate explicit conversion guard.

## 4. Separate subscription-update inbox schema

The G485 SQLite migration adds two more application tables outside the 23-table `commercial_storage.init_commercial_db()` inventory:

- `telegram_subscription_update_inbox`;
- `telegram_subscription_update_conflicts`.

It also adds three SQLite indexes. G426 maps these objects logically for PostgreSQL, but no PostgreSQL physical migration artifact is established by that mapping. These two tables must be included in the future consolidated application schema inventory, while remaining a separate state machine from `telegram_payment_events`.

## 5. Other approved mapping not yet represented in startup DDL

G510 maps three revision columns:
- `action_tasks.task_revision BIGINT NOT NULL DEFAULT 1`;
- `task_reminders.schedule_revision BIGINT NOT NULL DEFAULT 1`;
- `user_reminders.schedule_revision BIGINT NOT NULL DEFAULT 1`.

These are approved logical mappings only. They are not included in the current commercial CREATE definitions or the 26 current conditional additions listed above. Do not silently add them to PostgreSQL DDL or assume they exist in any database.

## 6. Consequences for G515 and G514

G515's reference to the G390 count of 16 is accurate as a description of G390's 2026-12-28 baseline, but it is no longer a complete count of the current source startup path. G516 supersedes that count for current-source planning: use 26 conditional column additions, not 16.

G514's core conclusion remains unchanged:
- no complete application PostgreSQL schema artifact exists;
- payment and USER_DATA PostgreSQL parity remains incomplete;
- G374/G395 infrastructure artifacts do not cover the full application schema;
- current startup DDL/backfills remain incompatible with least-privilege bot runtime;
- PostgreSQL remains NOT READY / FAIL CLOSED.

The future schema packet must reconcile G390 baseline, this G516 source delta, G485 inbox tables, G510 revision columns, and the remaining USER_DATA/payment mapping packets before any DDL is authored.

## 7. Required next design work

1. Produce one table-by-table and column-by-column inventory from current source, not only from historical G390.
2. For each column, capture type, nullability, default, primary/unique key, accepted domain values, and whether it is present in fresh CREATE or only a conditional ALTER.
3. Reconcile all indexes, including partial/unique predicates, and distinguish source-declared constraints from approved logical constraints.
4. Add G485 inbox/conflict objects and G510 revision columns as separately labelled physical-schema gaps.
5. Keep FK/delete semantics, exact schema namespace, status CHECK constraints and data backfill contracts as explicit open decisions where no approval/evidence exists.
6. Do not create DDL, migration manifest entries, runner, test target or live schema until their separate approvals.

## 8. Verification and non-actions

Inspected current branch source:
- `commercial_storage.py`;
- `storage.py`;
- G390 inventory;
- G485 SQLite subscription-update inbox migration;
- G510 revision-column mapping;
- G514 consolidated schema crosswalk;
- G515 migration/startup gap audit.

No code, tests, SQL, DDL, migration, manifest, database, Neon, Infrlo, runtime configuration, provider, Actions, merge or deployment was changed or executed. No live database catalog was inspected.

## 9. Verdict

The current startup source contains **26 conditional additive column changes**, not the 16 recorded at the G390 baseline. This is a newly identified inventory delta, not evidence of a live schema change. PostgreSQL application schema and runtime remain **NOT READY / FAIL CLOSED**.
