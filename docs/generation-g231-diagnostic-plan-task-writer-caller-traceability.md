# G231 — Diagnostic, Plan and Task Writer-to-Caller Traceability

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Review type: bounded static source scan; no runtime or database access.

## 1. Exact source baseline

| File | Blob SHA |
|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |

Line numbers below refer to these exact fetched versions.

## 2. Diagnostic progress

| Runtime entry/caller | Storage API | File and line |
|---|---|---|
| `persist_progress` helper | `save_progress(answers, next_step, message_id)` | `bot.py:360–364` |
| `start_diag` | `get_progress(user_id)` | `bot.py:830` |
| `start_diag` when no saved progress | `persist_progress(..., "income")` | `bot.py:857` |
| Numeric answer handlers through `process_number` | `persist_progress(..., next_step)` | `bot.py:929` |
| Yes/no answer handlers | `persist_progress(...)` | `bot.py:998, 1017, 1036` |
| Final stability answer | `persist_progress(..., "stability")` | `bot.py:1055` |
| Final stability answer | `finalize_diagnostic(...)` | `bot.py:1094` |
| `/cancel` outside paid-wizard and confirmation states | `delete_progress(user_id)` | `bot.py:757–785` |

Storage declarations:
- `storage.py:451` — `save_progress`
- `storage.py:477` — `get_progress`
- `storage.py:511` — `delete_progress`
- `commercial_storage.py:1821` — runtime `finalize_diagnostic`

Important distinction:
- `storage.py:439` also declares `complete_diagnostic`. No caller was found in the bounded scans of `bot.py`, `commercial.py` and `main.py`. This does not prove repository-wide dead code; a wider AST/callgraph pass is still required.
- The active final-answer handler imports `finalize_diagnostic` from `commercial_storage.py`; do not treat it as the separate `storage.complete_diagnostic` function.

## 3. Plan generation and retrieval

| Caller | Storage API | File and line |
|---|---|---|
| Commercial plan-generation route | `add_plan_tasks(user_id, titles, horizon_days=90)` | `commercial.py:1000` |
| Plan display | `list_tasks(user_id)` | `commercial.py:2861` |
| Bot task list route | `list_tasks(user_id)` | `bot.py:611` |
| Diagnostic finalization | creates tasks internally | `commercial_storage.py:1821` |
| Separate plan generation | `add_plan_tasks` declaration | `commercial_storage.py:2078` |
| Plan/task listing | `list_tasks` declaration | `commercial_storage.py:2151` |

The scan found one direct runtime callsite for `add_plan_tasks` in `commercial.py`, plus the internal task creation in `finalize_diagnostic`. This is a bounded literal/source scan, not a proof that no indirect or dynamically resolved callers exist.

## 4. Task mutations and route callers

| User-facing route | Storage API | File and line |
|---|---|---|
| `/done` | `complete_task(user_id, task_id)` | `commercial.py:3148–3165` |
| `/done` after completion | `rebalance_overdue_tasks(user_id)` | `commercial.py:3169` |
| `/calendar` | `rebalance_overdue_tasks(user_id)` | `commercial.py:2880–2885` |
| `/reschedule` | `reschedule_task(user_id, task_id, days)` | `commercial.py:3212–3228` |
| `/plan_archive` | archive/history read path | `commercial.py:3019–3053` |
| `/carry_task` | archived task carry-forward route | `commercial.py:3058–3087` |
| `/task_history` | schedule history read path | `commercial.py:3100–3148` |

Storage declarations:
- `commercial_storage.py:2161` — `complete_task`
- `commercial_storage.py:2179` — transaction-local adaptive rebalance helper
- `commercial_storage.py:2256` — `rebalance_overdue_tasks`
- `commercial_storage.py:2265` — `reschedule_task`
- `commercial_storage.py:2306` — repeated-reschedule query

## 5. Lifecycle side effects and startup topology

- `bot.py:537–562` handles privacy revoke and calls `revoke_privacy_consent`.
- `bot.py:706+` handles account deletion; it attempts Telegram auto-renew cancellation and local subscription synchronization before calling `delete_account_data`.
- `commercial_storage.py:3432` declares `revoke_privacy_consent`; `3459` declares `delete_account_data`.
- `main.py:22` defines `run_workers`; `main.py:71–77` starts polling together with `reminder_worker(bot)`.
- The reminder worker is a separate asynchronous task; this route map does not establish a shared transaction or serialization fence between task mutations and reminder delivery.

## 6. Traceability gaps

1. The source manifest/G54 caller inventory must be regenerated/validated against this exact current source baseline before being treated as authoritative. G221/G222 recorded commercial source fingerprint drift.
2. The bounded scan did not run the AST validator and does not establish repository-wide caller closure.
3. `storage.complete_diagnostic` has no caller in the bounded modules; disposition requires wider scan, not deletion by assumption.
4. `record_financial_snapshot` is a separate writer declared in `commercial_storage.py`; this bounded runtime scan did not establish its caller. Do not remove or merge it without a complete callsite proof.
5. The task carry-forward route's exact persistence API must be included in the wider symbol/AST trace; this document records the route but does not assert an unverified storage function name.
6. All task writers need to be reconciled with the UserAuthorizationFence, G34 close protocol, and reminder occurrence lease. Existing per-function transactions do not prove cross-flow serialization.

## 7. Required next proof

- Run the existing AST manifest validator against an exact checkout of this branch and record its output.
- Extend AST inventory to all imported storage symbols and all direct/indirect callers, including dynamic imports and aliases.
- Reconcile `finalize_diagnostic`, `add_plan_tasks`, `complete_task`, `reschedule_task`, adaptive rebalance, carry-forward, schedule-history writes, and reminder scheduling against one approved lifecycle/authorization contract.
- Add no code until an exact source scope is separately approved and G34/legal gates are resolved.

## 8. Non-actions

No source or test edits, no compile, no local tests, no GitHub Actions, no schema/DDL/migrations, no database/Neon access, no Telegram/provider API calls, no production changes, deployment, merge or PR workflow changes.
