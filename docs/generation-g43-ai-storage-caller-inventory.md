# G43 — AI storage API caller inventory and canonical interface decision

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический аудит исходников и контрактный вывод; не разрешает рефакторинг, DDL, миграцию или production changes.

## 1. Цель и метод

G43 проверяет фактическую достижимость двух поколений AI storage API и фиксирует зависимости приложения, тестов и PostgreSQL integration suite.

Проверен Git tree ветки на commit `9812568976b42ffa5d7a44e809e5e6d48033cc30` (tree `6f03f8677a310b384cf8a4d1162f3bdfbd197014`):
- все 54 Python-файла ветки, включая application modules, tests и tools;
- ключевые handler/storage/provider files повторно прочитаны с точными blob SHAs;
- точные идентификаторы API проверены по строкам и caller sites;
- дополнительно сопоставлены G38, G39, G40, G41 и G42.

Это статический поиск по полному Python tree, не runtime tracing, не динамический call graph и не проверка внешних consumers за пределами репозитория. Результат подтверждает отсутствие прямых ссылок в проверенных Python-файлах, но не исключает ручные вызовы через консоль, внешние scripts, downstream forks или сторонние integrations.

## 2. Проверенные source snapshots

| Файл | Blob SHA | Роль |
|---|---|---|
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | Все AI storage definitions и SQL |
| `commercial.py` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` | Production handlers и imports |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | Provider adapter и pricing |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | Primary privacy revoke/delete handlers |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | Runtime startup |
| `tests/test_commercial_storage.py` | `f9cfeb133b3a77c2600144a380d71e53f92339d3` | SQLite storage contracts |
| `tests/test_commercial_handlers.py` | `23e88b21ca819ea82c266d9e340a70f0858154f9` | Handler/admin reconciliation contracts |
| `tests/test_commercial_privacy_gate.py` | `082bf01bdcdae263fe4ba151eeb21096d8aef08c` | Consent gate tests |
| `tests/test_postgres_integration.py` | `a5f09c7499cfe40c19d5d898bd32f70011e9590d` | PostgreSQL integration contracts |
| `docs/generation-g38-ai-callgraph-and-legacy-api-audit.md` | `d56a3e20e43f44f0848eed6e735668af000d4e55` | Prior targeted audit |

## 3. Caller reachability: production application

### 3.1 Modern request-ledger API — production reachable

| API | Production caller | Purpose |
|---|---|---|
| `begin_ai_request` | `commercial.py:3556` | Atomic reservation + durable request_id |
| `settle_ai_request_by_id` | `commercial.py:3587` | Exact request settlement after provider success |
| `list_pending_ai_requests` | `commercial.py:1570` | Admin read-only pending queue |
| `prepare_ai_request_reconciliation` | `commercial.py:1616` | Start exact admin review |
| `claim_ai_request_reconciliation` | `commercial.py:1669` | Claim exact confirmation |
| `reconcile_ai_request` | `commercial.py:1685` | Exact admin settlement/failure reconciliation |
| `set_ai_consent` | `commercial.py:3433` | Store AI consent |
| `has_ai_consent` | `commercial.py:3492` | Check AI consent before /ask |
| `revoke_ai_consent` | `commercial.py:3447` | Revoke AI consent |

`_finish_ai_request` is a private implementation detail called by `settle_ai_request_by_id` and `fail_ai_request_by_id`; it is not directly called by handlers.

### 3.2 Legacy aggregate API — no production callsites found

The following functions are defined in `commercial_storage.py`, but no direct callers were found in the other Python application modules scanned:

| API | Current semantics | Static reachability |
|---|---|---|
| `can_spend_ai_budget` | Separate read-only global budget check based on SUM(ai_usage.cost_kopecks) | Definition + tests/imports only |
| `record_ai_cost` | Adds tokens/cost to user-period aggregate without request identity | Definition + tests/imports only |
| `reserve_ai_request` | Reserves aggregate user-period quota/cost without ai_requests row/request_id | Definition + tests/imports only |
| `settle_ai_request` | Settles aggregate by user_id/reserve/period, no exact request CAS | Definition + tests/imports only |
| `consume_ai_quota` | Increments request_count without cost reservation or request ledger | Definition + tests/imports only |

No production calls to these five functions were found in `commercial.py`, `bot.py`, `main.py`, `ai_assistant.py`, `storage.py`, or the other scanned application/helper modules. This is a repository-local static result, not a proof that external consumers do not exist.

## 4. Test dependencies and compatibility obligations

The legacy functions are not dead with respect to the current repository test contract.

### SQLite test suite

`tests/test_commercial_storage.py` imports the legacy API and includes:
- `test_ai_consent_and_monthly_quota` — `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent`, `consume_ai_quota`;
- `test_ai_global_monthly_limit_is_a_hard_ceiling` — `consume_ai_quota`;
- `test_ai_usage_is_disabled_when_global_limit_is_zero` — `consume_ai_quota`;
- `test_ai_ruble_budget_is_required_and_enforced` — `can_spend_ai_budget`;
- `test_ai_cost_accounting_updates_monthly_usage` — `record_ai_cost` and `can_spend_ai_budget`;
- `test_ai_request_reserves_budget_before_call_and_settles_actual_cost` — `reserve_ai_request` and `settle_ai_request`;
- `test_failed_ai_request_keeps_conservative_reservation` — legacy reservation behavior;
- `test_ai_reservations_serialize_global_quota_and_budget` — concurrent legacy reservation across distinct users.

The same suite also covers the modern API:
- `test_ai_request_ledger_settles_exactly_once`;
- `test_ai_request_ledger_failure_releases_reservation_once`;
- `test_ai_reservation_settlement_uses_original_period`;
- `test_ai_request_manual_reconciliation_settles_exactly_once`;
- `test_ai_request_manual_reconciliation_failed_releases_only_reserve`;
- `test_ai_request_manual_reconciliation_requires_same_admin_and_fresh_confirmation`;
- `test_ai_request_manual_reconciliation_fails_closed_if_usage_reserve_mismatch`;
- `test_ai_request_settlement_fails_closed_when_usage_reserve_is_missing_or_short`.

### PostgreSQL test suite

`tests/test_postgres_integration.py` currently retains both generations:
- `test_postgres_ai_reservations_serialize_global_quota_and_budget` calls legacy `reserve_ai_request`;
- `test_postgres_ai_request_ledger_is_idempotent` calls modern `begin_ai_request`, `list_pending_ai_requests`, `settle_ai_request_by_id` and `fail_ai_request_by_id`;
- `test_postgres_ai_settlement_keeps_ledger_reserved_when_usage_is_inconsistent` covers fail-closed modern settlement behavior.

The inspected PostgreSQL test module does not import/call `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation` or `reconcile_ai_request`. Thus PostgreSQL parity for admin AI reconciliation remains unproven by the current test source. SQLite handler tests cover admin flows, but this is not a substitute for PostgreSQL storage-level parity.

### Handler and consent tests

- `tests/test_commercial_handlers.py` exercises pending queue, prepare/claim/reconcile handler behavior, failure handling and consent lookup failures.
- `tests/test_commercial_privacy_gate.py` checks that primary privacy consent and separate AI consent gate /ask and that provider call does not occur when a gate fails.
- These tests are not evidence of generation-scoped context, in-flight revoke serialization or final post-provider delivery fence.

No test suite was executed during G43.

## 5. Canonical interface decision proposal

### 5.1 Production source of truth

For any future AI implementation, the modern request-ledger contract is the only candidate canonical API:
- one stable request_id/operation_id per logical provider attempt;
- atomic reservation before provider network call;
- exact terminal settlement or known-not-sent release;
- durable unresolved state and explicit admin reconciliation;
- no user-level aggregate-only settlement path.

This is a proposal for owner approval, not a source change. The modern API is not yet generation-aware and does not satisfy G41/G42 by itself.

### 5.2 Legacy API disposition

Do not delete or silently repurpose legacy functions in G43. Before removal:
1. approve that no external/downstream consumer is supported;
2. define the replacement behavior for every legacy test;
3. migrate SQLite and PostgreSQL tests to the canonical request-ledger/global-accounting contracts;
4. replace the old PostgreSQL concurrency test with a modern cross-user global-bucket reservation test;
5. add equivalent PostgreSQL manual reconciliation coverage;
6. update imports/fixtures/docs and prove no exact legacy symbol references remain in repository tree;
7. only then remove the legacy functions and any schema assumptions used solely by them.

Do not create wrappers that pretend an aggregate reservation has a request_id or fabricate an exact operation identity after the fact. That would weaken auditability and idempotency.

### 5.3 Consent interface

Current consent API is mutable projection semantics:
- `set_ai_consent(user_id)` upserts one row keyed only by user_id;
- `has_ai_consent(user_id)` checks row existence;
- `revoke_ai_consent(user_id)` deletes that row.

Production /ask and consent handlers call these three functions. They do not accept immutable UserDataContext, generation_id, consent policy version or consent event reference. This confirms G41's requirement for a new consent-evidence contract; simply renaming these functions would not close the lifecycle race.

## 6. Remaining architecture gaps confirmed by call graph

1. **No generation context in current AI API.** `begin_ai_request` accepts user_id, quota, reserve and period only. No generation_id/UserDataContext or immutable consent evidence is passed.
2. **No provider correlation.** `commercial.py` invokes `answer_financial_question(safe_question, summary)`; `ai_assistant.py` calls the OpenAI-compatible chat completion API without operation_id/request_id. No provider idempotency/correlation capability is established by current source.
3. **No final consent/delivery fence.** After provider success and local settlement, handler sends answer directly. Static source contains no second generation/AI consent check or durable delivery intent between provider return and Telegram send.
4. **No durable global accounting ledger.** Global budget remains derived from `SUM(ai_usage.cost_kopecks)`; deletion removes user-owned AI rows.
5. **No PostgreSQL admin reconciliation parity evidence.** PG tests cover modern settle/fail, but not admin prepare/claim/reconcile.
6. **Schema parity remains incomplete.** G39's migration/schema findings remain open; G43 does not alter them.
7. **AI-only revoke is mutable-row deletion.** It is not serialized by the G41 shared generation lifecycle mutex; no generation-scoped consent event exists.

These findings are static code facts or missing test evidence, not proof of a production incident.

## 7. Decision register update

G43 refines existing B12–B17 and especially B13/B14/B15:
- B13: production handler callsites use modern request ledger; legacy aggregate API has no direct production callsite in the scanned tree, but remains imported/used by SQLite and PostgreSQL tests. Its deprecation is feasible only after test-contract migration and external-consumer decision.
- B14: consent API remains mutable user-level projection; production handler checks before reservation, with no immutable generation/consent context.
- B15: PostgreSQL admin reconciliation parity remains absent in inspected tests.

No new blocker is added: these are clarified scope/evidence for existing blockers, not a separate newly discovered defect.

## 8. Next implementation-preparation sequence

1. Owner review G34/G41/G42 and decisions D-02/D-03/D-05/D-08/D-09/D-10.
2. Approve canonical AI API and legacy compatibility/deprecation policy.
3. Design generation-aware consent evidence and AI request DTO/UoW.
4. Design atomic reservation spanning global budget, user quota, request identity and external operation reference.
5. Add PG admin reconciliation and cross-user global bucket acceptance tests to the test plan.
6. Reconcile G25/G36 table ownership/access/retention with G42's proposed ledger.
7. Only after owner approval, implement pure state transitions and synthetic tests; adapters/DDL later.
8. Respect existing runtime test/Actions permission gates.

## 9. Verification and non-changes

- Full Python tree of the target branch was statically scanned: 54 Python files.
- Main source files and relevant SQLite/PostgreSQL test sections were fetched/read back at the listed blob SHAs.
- G43 is documentation-only.
- No Python source, tests, imports, SQL or runtime behavior changed.
- No pytest/runtime tests or GitHub Actions were run.
- No SQLite/Neon/production DB connection, DDL, migration or backfill.
- No AI provider or Telegram API call.
- No Infrlo, production environment, secrets, deployment or PR workflow changes.
- PR #8 remains Draft/open/unmerged; branch topology unchanged.
