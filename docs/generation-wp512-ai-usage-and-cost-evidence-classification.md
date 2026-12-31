# WP512 — Pure AI usage and cost-evidence classification

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `8e0857412a7247635a8a722ab9dd0057331dfeb8`
Scope: pure Python classification and focused unit tests. No live adapter wiring, provider calls, database, SQL/schema/migrations, production configuration, Telegram, Actions, merge or deployment changes.

Related contracts: G500, G501, G506–G510.

## 1. Delivered

- `ai_cost_evidence.py` introduces immutable value objects for normalized provider usage, exact tariff identity, tariff revision and cost-evidence classification.
- `tests/test_ai_cost_evidence.py` adds 21 focused tests.
- Usage parsing distinguishes COMPLETE, PARTIAL, MISSING and CONFLICTING. Explicit zero counters remain distinct from absent counters; booleans, strings, negative values and non-mapping payloads are rejected as conflicting.
- Tariff lookup uses exact `(provider_code, route_id, requested_model, currency)` key equality. There is no substring fallback.
- A reported-model mismatch blocks local tariff calculation. Missing reported model is represented as unknown match status rather than asserted equal.
- A calculated amount is labelled only `LOCAL_TARIFF_CALCULATION`; the module has no provider-confirmed billing state and cannot manufacture one.
- The pre-existing reservation amount is returned unchanged. The helper does not settle, consume, release or mutate a reservation.
- Integer minor-unit arithmetic rounds the combined input/output amount upward once.

## 2. Important boundary

This is a pure foundation, not a live accounting change. `commercial.py` and `ai_assistant.py` are not wired to this module. The current live adapter therefore retains its existing behavior until a separately reviewed AI_EVIDENCE integration is implemented.

No production tariff registry is populated. A tariff is usable only when the caller supplies an exact provider/route/model/currency entry. This avoids inventing provider-route mappings or treating the existing model-name substring table as authoritative.

The module does not implement durable evidence idempotency, billing reconciliation, project-budget settlement, reservation release, provider identity verification, retention or lock ordering. Repeated pure evaluation is deterministic, but that is not a substitute for persisted idempotency.

## 3. Verification

- RED: the focused test module initially failed collection because `ai_cost_evidence.py` did not exist.
- GREEN: after implementation, all 21 focused tests passed in an isolated local workspace with pytest (Python 3.13 runtime).
- Source and tests were syntax-checked locally.
- The repository's full suite and pinned Python 3.11 workflow were not run. GitHub Actions was not triggered.
- No live provider or database was contacted.

## 4. Remaining gates

Before this helper can influence live settlement, the project still needs an approved tariff registry and route identity, provider usage semantics, authoritative billing-evidence policy, durable operation/evidence identity, lifecycle handoff, budget accounting and the source-backed lock-order proof. This package does not close those gates.
