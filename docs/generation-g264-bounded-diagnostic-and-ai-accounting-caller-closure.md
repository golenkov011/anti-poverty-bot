# G264 — Bounded Repository-Wide Symbol Closure for Diagnostic and AI Accounting Writers

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Reviewed commit: f4830475306f90e4a77a4a725bcd0cff6a2e5604
Type: read-only static source inventory; no implementation authorization.

## 1. Purpose and scope

G264 closes selected caller questions from G263 using the exact Git tree at the reviewed commit. It scans every root-level Python module (24 files) for selected diagnostic snapshot, diagnostic completion and AI quota/accounting symbols, then inspects the two principal storage test modules. This is a bounded lexical symbol scan, not AST validation and not proof against dynamic dispatch, reflection, aliases or nested Python packages.

## 2. Exact baseline

Reviewed commit: f4830475306f90e4a77a4a725bcd0cff6a2e5604.

Selected source fingerprints:
- commercial.py: 7b5fdc0f84917926f5acb73321ba3a35fba60907
- commercial_storage.py: 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17
- bot.py: e1e035661546697cdfb589c70104fbf21d64ebe9
- storage.py: c09a051b452123071991cea517d53b124185d91b
- tests/test_commercial_storage.py: a79620fcdc5f456ae84ecab0b6ab106d29da63e7
- tests/test_postgres_integration.py: a5f09c7499cfe40c19d5d898bd32f70011e9590d

The scan enumerated 24 root-level Python modules. The exact reviewed root-level set is:
_main__.py, ai_assistant.py, application_ports.py, bot.py, commercial.py, commercial_storage.py, diagnostic.py, external_operation.py, external_operation_contract_fakes.py, external_operation_coordinator.py, external_operation_repository.py, financial_tools.py, generation_models.py, generation_repository.py, legacy_generation_migration.py, legacy_migration_batch_planner.py, main.py, models.py, product_repository.py, product_repository_contract_fakes.py, readiness_contracts.py, reminder_repository.py, storage.py, transaction_uow.py.

## 3. Diagnostic writer findings

### 3.1 record_financial_snapshot

In commercial_storage.py the selected symbol occurs only at its function definition (line 2039 in this baseline). No callsite was found in the other 23 root-level Python modules. The two inspected test modules contain import/test references, not a production caller.

Conclusion: the writer appears unreferenced by the scanned root runtime modules. Do not remove it or infer dead-code status: nested packages, dynamic references, external scripts and unscanned tests remain outside this bounded scan. finalize_diagnostic() is the currently identified runtime path that writes the financial snapshot as part of a larger transaction (G230/G231); this does not prove equivalence of every semantic contract with the standalone writer.

### 3.2 storage.complete_diagnostic

The function is defined in storage.py (line 439 in this baseline). No runtime callsite was found in the other root-level Python modules. A PostgreSQL integration test imports/calls it to verify profile replacement and progress clearing.

Conclusion: the function is exercised by a test but appears unused by the scanned runtime handlers. Preserve it until full-repository caller closure and test ownership are reviewed. It is not the current diagnostic finalization route identified in G230/G231.

## 4. AI quota/accounting API findings

The bounded scan distinguishes definitions, runtime callsites and test callsites:

| API | Definition | Runtime caller found in scanned modules | Test references |
|---|---|---|---|
| reserve_ai_request | commercial_storage.py | None | Both inspected storage/PostgreSQL test modules |
| settle_ai_request (legacy aggregate API) | commercial_storage.py | None | test_commercial_storage.py |
| consume_ai_quota | commercial_storage.py | None | test_commercial_storage.py |
| can_spend_ai_budget | commercial_storage.py | None | test_commercial_storage.py |
| record_ai_cost | commercial_storage.py | None | test_commercial_storage.py |
| begin_ai_request | commercial_storage.py | commercial.py::ask_ai | Both inspected test modules |
| settle_ai_request_by_id | commercial_storage.py | commercial.py::ask_ai | Both inspected test modules |
| fail_ai_request_by_id | commercial_storage.py | No production callsite found in scanned root modules | Both inspected test modules |

The current /ask runtime path therefore uses the request-ID lifecycle (begin_ai_request and settle_ai_request_by_id) rather than the older aggregate quota helpers in the scanned code. This is not authorization to delete or alter legacy functions: tests still exercise them, and broader import/call closure is still required.

The current quota period and counting behavior remain unchanged and unresolved under O203-06. G264 makes no policy recommendation and does not infer a new quota rule.

## 5. Implications for WP-00

1. Mark the two diagnostic functions as NO ROOT RUNTIME CALLSITE FOUND — BOUNDED, not globally dead.
2. Keep the current /ask request-ID lifecycle as the runtime path in the source map.
3. Keep legacy quota helpers classified as compatibility/test surface pending repository-wide dependency closure.
4. Do not regenerate G54/G132 or modify the callsite manifest from this lexical scan.
5. The AST validator remains unexecuted against a local checkout of this exact commit.
6. Do not change any function based on absence of a literal symbol reference alone.

## 6. Limitations

This scan does not prove:
- absence of dynamic imports, getattr/reflection, callback registration, monkeypatching or string-based dispatch;
- completeness of nested packages, scripts, migrations, notebooks or all test files;
- behavioral equivalence between standalone diagnostic writers and finalize_diagnostic;
- runtime reachability in the deployed worker;
- SQL transaction or lock correctness;
- PostgreSQL/SQLite parity, concurrency, crash recovery or live schema state.

## 7. Next safe step

Continue read-only inspection of task/reminder and diagnostic snapshot writers, then consolidate all writer ownership and lock resources into the WP-00 resource graph. Keep AST validator execution, manifest regeneration, test authoring/execution and all source/schema/database work behind their separate permission gates.

## 8. Non-actions and permission boundary

G264 is documentation-only:
- no source or test files changed or authored;
- no AST validator, compile or tests executed;
- no callsite manifest/G54/G132 regeneration;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241-D01..D07 and detailed O203-06 remain open. No new implementation permission is created by this document.
