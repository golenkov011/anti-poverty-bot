# G243 — Reminder Source Inventory and Manifest Drift Review

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: read-only repository source inventory; lexical cross-check plus AST-validator design review.

## 1. Purpose and scope

G243 closes the bounded source-inventory gap identified by G242. It:
- enumerates all 24 root-level Python files on the reviewed branch;
- scans all 24 files for reminder/task table names, relevant storage APIs and the exact UserAuthorizationFence symbol;
- inspects the AST manifest validator and current callsite manifest;
- reconciles the reminder/task portion of the existing manifest with the current source baseline;
- records the precise limitation: the AST validator was inspected but was not executed against a local checkout of this branch.

This is not a full AST validation, runtime call graph, SQL parser, live database catalog inspection or lock-order proof. The lexical scan is used to locate candidate references; it can count imports, definitions, comments and string literals as well as executable calls.

## 2. Exact branch inventory

The branch root contains 24 Python files. All were fetched from the target branch and scanned for the following literal terms:
- user_reminders, task_reminders, action_tasks, task_schedule_events;
- get_due_reminders, get_due_task_reminders, is_reminder_due, is_task_reminder_due;
- advance_reminder, advance_task_reminder, set_reminders, set_reminder_interval_hours, set_reminder_timezone, set_reminder_daily_time;
- complete_task, reschedule_task, rebalance_overdue_tasks, carry_forward_archived_task;
- finalize_diagnostic, add_plan_tasks, revoke_privacy_consent, delete_account_data;
- exact symbol UserAuthorizationFence.

The relevant branch fingerprints are:

| File | Blob SHA |
|---|---|
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 |
| external_operation.py | d7afd92a65e29467398a275a87151cdcceb94f18 |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 |
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 |
| application_ports.py | 71f7b9778026059951da403cd41958d29ade0150 |
| readiness_contracts.py | a52a0c144ca6f36995bcb69e3124796a7786a913 |
| diagnostic.py | ef6a4bb445071929401a2eb362296aa13a3c258c |
| financial_tools.py | 3b85d997d0b534b7af99545b9e8b6c829b0271c1 |
| _main__.py | 3c7db600d427c20aa7bafd053538b30a88bd9900 |
| external_operation_contract_fakes.py | ea623bcacbf984d60329da4fd99e9563e58bfef3 |
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 |
| legacy_generation_migration.py | 2fbf1973650972139602431ffaf0f45203da4277 |
| legacy_migration_batch_planner.py | ea286d8459c7ce35acded2252757cf0253af61ec |
| models.py | 7438b322ee0a5c28d59c8c13990b567e1496b931 |
| product_repository_contract_fakes.py | 671f45a647fcd0c94a3bc7fccc71692efb38103f |

## 3. Lexical scan findings

### 3.1 Where table names occur

| File | user_reminders | task_reminders | action_tasks | task_schedule_events |
|---|---:|---:|---:|---:|
| commercial_storage.py | 24 | 22 | 40 | 9 |
| commercial.py | 0 | 2 | 0 | 0 |
| product_repository.py | 0 | 0 | 0 | 1 |
| product_repository_contract_fakes.py | 0 | 0 | 0 | 1 |
| Other 20 root Python files | 0 | 0 | 0 | 0 |

Counts are literal occurrence counts, not SQL statement counts. commercial_storage.py owns the live SQL strings found by this scan. The product repository and its contract fake contain a task_schedule_events reference, but those files are repository contract/fake layers; this scan does not establish that they are wired into the runtime worker.

### 3.2 Where reminder/task API names occur

- commercial_storage.py contains the storage definitions for the reminder schedule and task lifecycle APIs.
- commercial.py contains the runtime imports/calls for reminder settings, due selection, final checks, advancement, task completion/reschedule/rebalance/carry-forward and plan operations.
- bot.py contains the diagnostic finalization and privacy revoke/account-delete callsites.
- main.py contains startup wiring; it starts reminder_worker as a separate asyncio task.
- reminder_repository.py and generation_repository.py do not contain the legacy table/API literal names from this scan. Their interfaces are not evidence of runtime adapter wiring.
- The exact UserAuthorizationFence symbol was not found in any of the 24 root Python files. This is a literal-symbol result only; it does not rule out an equivalent implementation under another name, but no such implementation was identified in the reviewed source.

### 3.3 Runtime caller set visible in the reviewed source

| Concern | Runtime caller | Storage API |
|---|---|---|
| Daily overview worker | commercial.py::reminder_worker | get_due_reminders, has_privacy_consent, get_subscription, is_reminder_due, advance_reminder, set_reminders |
| Task reminder worker | commercial.py::reminder_worker | get_due_task_reminders, has_privacy_consent, get_subscription, is_task_reminder_due, advance_task_reminder, set_reminders |
| Reminder settings | commercial.py::reminders | get_reminder_settings, set_reminders, set_reminder_interval_hours, set_reminder_daily_time, set_reminder_timezone |
| Task completion | commercial.py::mark_task_done | complete_task, get_plan_calendar, rebalance_overdue_tasks, task_progress |
| Manual reschedule | commercial.py::reschedule_plan_task | reschedule_task |
| Adaptive schedule | commercial.py::show_plan_calendar and mark_task_done | rebalance_overdue_tasks, get_plan_calendar |
| Archived task carry-forward | commercial.py::carry_archived_task | carry_forward_archived_task |
| Plan rebuild | commercial.py::successful_payment | add_plan_tasks |
| Diagnostic finalization | bot.py::p_stability | finalize_diagnostic |
| Privacy revoke | bot.py::confirm_privacy_revoke | revoke_privacy_consent |
| Account deletion | bot.py::confirm_delete_me | get_subscription_for_cancellation, mark_subscription_cancelled, delete_account_data |

This table is a source crosswalk, not proof of all indirect/transitive calls. It does not claim that every route above is protected by a common fence.

## 4. AST manifest validator review

The current validator is tools/generation_callsite_manifest.py, blob SHA 9fc7505db7830cfe206aa050c2dd8417fef0e320.

Its implementation:
1. parses storage.py and commercial_storage.py with Python ast;
2. extracts top-level module function names;
3. parses only the manifest-listed caller modules;
4. records direct ast.Call nodes where the callee is an ast.Name bound by a top-level ImportFrom from storage or commercial_storage;
5. compares (source, module, API, caller) counts with the manifest.

Important scope limitations in the validator itself:
- only direct imported module-level calls are counted;
- calls through aliases not represented by the supported import form, object methods, dynamic dispatch and transitive wrappers are outside the model;
- it does not calculate source file SHA fingerprints;
- it does not prove that the caller uses the correct transaction, authorization fence or lock order;
- it does not inspect SQL statements, table ownership, runtime task scheduling or provider side effects.

The validator was inspected, but not executed. The current tool connection exposes remote GitHub file reads; no local branch checkout was established for executing the script against the exact repository tree. Therefore G243 does not report a validator pass/fail.

## 5. Manifest drift and reminder/task impact

Current manifest:
- path: docs/generation-callsite-manifest.json;
- blob SHA: 964a8dd83d868fbe645a7cd2c35bd2814cb59230;
- 140 caller/API rows;
- 156 declared direct calls;
- source_blobs: bot.py e1e035661546697cdfb589c70104fbf21d64ebe9; commercial.py 09f496b1bf98b6ab05451ef1773a2513f8d98253; main.py 64856fc238d3542f00304d78e63886ea6d90741c.

Current branch commercial.py is 7b5fdc0f84917926f5acb73321ba3a35fba60907, so the manifest commercial.py fingerprint is stale. bot.py and main.py fingerprints match the branch baseline.

A literal filter of the current manifest yields 46 rows / 53 direct calls whose API names match the bounded task/reminder/plan/consent/revoke/delete terms. This is a subset of the 140 rows / 156 calls, not a complete reminder-specific call graph.

G222 previously compared old and current commercial.py with a text-level scanner and found the same 123 API/caller pairs and 139 textual call occurrences. It explicitly did not execute the AST validator and noted the difference between 139 text occurrences and 135 AST-counted direct calls in the historical manifest. That result reduces evidence of a functional caller delta but does not certify the current manifest.

**Required next verification:** run the existing AST validator against an exact local checkout of this branch, without editing source or manifest. If it reports differences, produce a separate delta report first. Regeneration of the manifest, G54 matrix or G132 payment traceability ledger requires separate approval.

## 6. Reconciliation with G242

G242's core inventory is supported by this source scan:
- live reminder/task SQL is concentrated in commercial_storage.py;
- commercial.py is the runtime caller/worker layer;
- bot.py owns the relevant revoke/delete and diagnostic finalization entry points;
- repository Protocol/fake files do not establish concrete runtime adapter use;
- no exact UserAuthorizationFence symbol appears in the 24 root Python files;
- the current manifest's commercial.py fingerprint is stale.

Remaining uncertainties:
- whether additional callsites exist outside root Python modules (for example scripts, tests, generated code or dynamically imported code);
- whether any equivalent fence implementation exists under a different symbol or is injected externally;
- actual live database constraints/indexes;
- actual deployment replica count;
- PostgreSQL lock waits and SQLite independent-connection behavior;
- exact transitive call graph and current AST manifest validity.

## 7. Required acceptance/proof cases

- A243-01: AST validator runs against exact branch checkout and returns a recorded result.
- A243-02: current source fingerprints are compared with the manifest independently of caller-count comparison.
- A243-03: all current direct caller deltas are classified before any manifest regeneration.
- A243-04: repository-wide SQL/table reference scan includes non-root Python files, tests and migration scripts.
- A243-05: runtime import/wiring proof establishes which repository Protocols have concrete adapters.
- A243-06: every task/reminder writer and caller is mapped to its transaction and invalidation revision.
- A243-07: UserAuthorizationFence implementation or explicit absence is established from full runtime wiring.
- A243-08: no lock-order claim is accepted without independent-session PostgreSQL and SQLite proof.

These are proposed criteria. No tests or validator execution were performed by G243.

## 8. Non-actions and next step

G243 is documentation-only:
- no source, manifest or test file was changed;
- no AST validator was executed;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

Next safe step G244: prepare a minimal local-validation runbook for the owner or a future authorized environment: exact branch checkout, read-only validator invocation, capture output, compare hashes, and stop before any manifest regeneration. Continue source-only lock-order analysis separately; do not treat a stale manifest as evidence of a changed runtime until the validator is run.
