# G209 — AI Quota Cycle and Global Budget Separation: Static Impact Audit

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only; source-backed static audit.  
**Decision status:** O203-06 remains unapproved. G208's recommended per-subscription-cycle quota must not be implemented by simply changing the existing `period` argument.  
**Related:** G198–G208.

## 1. Executive finding

G208 recommends two separate clocks:

1. per-user paid-plan quota follows the exact 30-day subscription entitlement cycle;
2. project-wide AI cost and request ceilings remain calendar-month controls.

The current implementation uses one `period` field and one `ai_usage` aggregate row for both purposes. A naive change from `YYYY-MM` to a subscription-cycle key would silently convert the project's global monthly AI budget and global monthly request ceiling into cycle-based controls. Different users would then contribute to different period buckets, so the existing aggregate query would no longer enforce one shared monthly ceiling.

**This is a blocking design constraint for O203-06.** The policy can be approved independently, but implementation needs separate quota-period and provider-budget-period dimensions.

## 2. Source baseline

Verified current branch snapshots:

| File | Blob SHA | Relevant source |
|---|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | `ai_usage` DDL; `begin_ai_request`; `_finish_ai_request`; legacy aggregate APIs; AI budget check; revoke/delete cleanup. |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Helper/Premium limits; `/ask` chooses calendar-month period and passes it into reservation. |

No source file was modified during this audit.

## 3. Current data model and coupling

Current table:

```sql
CREATE TABLE IF NOT EXISTS ai_usage (
    user_id BIGINT NOT NULL,
    period TEXT NOT NULL,
    request_count BIGINT NOT NULL,
    input_tokens BIGINT NOT NULL DEFAULT 0,
    output_tokens BIGINT NOT NULL DEFAULT 0,
    cost_kopecks BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, period)
)
```

Current `ai_requests` rows store `request_id,user_id,period,reserve_kopecks,status,created_at`; the same `period` identifies the aggregate row to which the reservation and later settlement are applied.

In `commercial.py`:
- Helper quota is 10 requests.
- Premium quota is 30 requests.
- Both plans are described as 30-day subscriptions.
- `/ask` sets `reservation_period = utc_now().strftime("%Y-%m")`.

In `begin_ai_request()`:
- `AI_MONTHLY_GLOBAL_LIMIT` is read.
- `AI_MONTHLY_BUDGET_RUB` is read.
- A transaction-scoped PostgreSQL advisory lock is keyed by the supplied `period`.
- Global request count and global reserved/actual cost are summed from `ai_usage` rows where `period=?`.
- The same row's `request_count` is checked against the individual user's `user_limit`.
- The same row's `cost_kopecks` receives the reservation.
- The same `period` is stored in `ai_requests`.

In `_finish_ai_request()`:
- The request's stored `period` is used to find and update the exact `ai_usage` aggregate.
- The reservation is removed from `cost_kopecks` and replaced by actual cost on success, or released on a confirmed failure.
- The request row and aggregate update are committed together.

The current single period therefore performs at least three jobs: per-user quota window, global request ceiling window, and global cost-budget window.

## 4. Failure mode if G208 is implemented naively

If `period` is changed to an individual subscription-cycle key:

1. User A and User B can have different cycle keys in the same calendar month.
2. The existing query `SUM(request_count) WHERE period=?` sees only rows with the current user's cycle key.
3. The global request limit is no longer global for the calendar month.
4. The existing cost query `SUM(cost_kopecks) WHERE period=?` sees only that same cycle bucket.
5. The global monthly ruble ceiling is no longer a shared monthly ceiling.
6. The PostgreSQL advisory lock is also keyed by the cycle period, so users in different cycles no longer serialize against the same global monthly budget.
7. A request can be reserved under one key and settled under that key, while a global monthly report/limit expects a different key.

This can permit aggregate AI spend to exceed the configured monthly project budget even if every per-user subscription quota is enforced correctly.

The same defect applies if a rolling 30-day user quota is introduced without separating global budget accounting.

## 5. Required conceptual separation

The data model and transaction contract should represent distinct dimensions:

| Dimension | Scope | Recommended period | Purpose |
|---|---|---|---|
| User plan quota | One user + one paid entitlement cycle | Exact subscription cycle identity | Enforce 10/30 request allowance for that subscription period. |
| Global request ceiling | Entire service | Calendar month, unless owner separately changes the operational limit policy | Protect provider volume/operational capacity. |
| Global cost budget | Entire service | Calendar month | Enforce `AI_MONTHLY_BUDGET_RUB`. |
| Per-request provider cost | One request | Request identity and provider outcome | Preserve reservation, actual cost and reconciliation evidence. |
| Token usage | One request, optionally aggregated by user/month | Request timestamp/provider period | Usage analytics and cost estimation. |

Do not reuse one string `period` to mean multiple scopes.

## 6. Candidate target models

### Model A — Separate per-user quota aggregate and global monthly budget aggregate (recommended)

- Keep a user quota counter keyed by `(user_id, subscription_cycle_id)`.
- Keep a service budget aggregate keyed by calendar month, e.g. `ai_provider_monthly_usage(month, reserved_cost_kopecks, actual_cost_kopecks, request_count)`.
- Each `ai_requests` row records both immutable references:
  - exact subscription cycle identity used for the user's quota;
  - calendar month used for global provider budget reservation.
- One reservation transaction locks the user authorization fence first, then the global month serialization resource and the user's quota row in a documented deterministic order.
- Settlement uses the request's persisted period references, not the current date.
- Cost reservation/settlement and quota reservation/consumption must be atomic with the request state transition.
- Global budget rows must not be deleted merely because the user's profile/consent is revoked; user-linked detail retention remains subject to D-05/O-113 legal policy. Aggregate-only retention is not automatically exempt from legal review.

Advantages:
- Clear separation of business quota and project cost ceiling.
- Global budget remains genuinely global.
- Request rows preserve which quota cycle was charged.

Risks:
- Requires schema/migration and a reviewed global lock order.
- Requires a defined cycle identity for delayed payment, renewal, cancellation, refund and close.

### Model B — Derive quota from request ledger; separate global budget aggregate

- Treat `ai_requests` (or a new minimal quota-event ledger) as the authoritative per-user quota history.
- Count requests by user and immutable subscription-cycle identity, counting only states that the approved O203-06 policy says consume quota.
- Keep a separate global calendar-month budget aggregate for reservations and actual cost.
- Add indexes for bounded count/sum queries and a stable subscription-cycle key.
- Preserve idempotency and prevent a single request from being counted twice.

Advantages:
- Avoids a second mutable per-user counter as source of truth.
- More auditable for consumed, released and uncertain requests.

Risks:
- Retention/deletion rules for request rows become directly coupled to quota enforcement.
- Queries may become expensive without rollups/indexes.
- Cannot safely erase quota history while the same paid cycle is still active unless a durable counter/receipt remains.

### Model C — Retain calendar-month global controls and add a separate quota-cycle counter only

- Leave `ai_usage.period` as calendar month for global ceilings/cost accounting.
- Add a distinct per-user quota table keyed by subscription-cycle identity.
- Store both keys on `ai_requests`.
- Keep monthly AI usage aggregates independent from user quota.

Advantages:
- Smallest conceptual delta to existing monthly cost aggregation.
- Clear separation between monthly service budget and per-subscription allowance.

Risks:
- Additional table and dual-aggregate atomicity.
- Legacy aggregate functions need explicit inventory to prevent accidental use of the wrong counter.

G209 recommends Model A or C; the exact choice should follow the full source caller inventory and D-05/O-113 retention decisions. Do not select or implement one without owner/architecture approval.

## 7. Lock-order and concurrency implications

The current global reservation lock is keyed by `period`. Splitting dimensions changes the resource graph:

- The per-user authorization fence remains first, per approved O203-01.
- The global monthly budget resource and per-user quota-cycle row must be locked in one globally consistent order.
- For PostgreSQL, use one documented advisory/row-lock strategy and test independent connections.
- For SQLite, one write transaction provides writer serialization but must produce equivalent outcomes.
- The same request cannot reserve quota twice, move between subscription cycles, or release a reservation from a different period.
- A delayed payment must not mint a quota cycle if the close fence won first.
- A refund/cancellation must not erase already consumed request evidence or silently re-open a spent quota unit.
- A provider result settled after the calendar month changes must update the original request's persisted global-budget month, not the current month.
- If the provider's final cost exceeds the reservation, the exact policy for crossing the configured budget must be specified; a monthly budget is a spending guard, not a guarantee that actual provider charges cannot exceed a pre-call estimate.

## 8. Legacy data and migration constraints

Existing `ai_usage` rows are keyed only by `(user_id, YYYY-MM)`. They do not identify:
- which subscription cycle owned a request;
- whether a request was before or after a durable invocation marker;
- whether a request was consumed, released, uncertain or delivered;
- which exact subscription entitlement version was active.

Therefore:
- Do not map historical monthly request counts to a subscription cycle by guessing from the current subscription row.
- Do not move historical monthly cost aggregates into a per-user cycle.
- Preserve historical monthly global cost totals for operational accounting as approved by legal retention policy.
- New cycle quota can start from an explicitly chosen cutover boundary, or be conservatively backfilled only where exact subscription and request evidence proves ownership.
- Any ambiguous historical quota state must be quarantined or treated under an explicit owner-approved launch policy; do not silently grant or remove quota.
- A migration must be additive, reversible where practical, and include preflight counts, duplicate checks, parity, backup and recovery gates.
- Existing in-flight `ai_requests` must retain the exact period references under which their cost reservation was created.

## 9. Legacy API/caller implications

The same storage module still contains legacy aggregate APIs:
- `reserve_ai_request()`;
- `settle_ai_request()`;
- `consume_ai_quota()`;
- `record_ai_cost()`;
- `can_spend_ai_budget()`.

Current inspected `/ask` path uses `begin_ai_request()` and `settle_ai_request_by_id()`. The existence of legacy functions does not prove they are unused across the repository. Their complete callsites, tests and admin/reconciliation paths must be inventoried before any removal or semantic change. Do not delete or repurpose them as part of a quota-cycle patch without separate approval.

## 10. Decision and implementation gates

Before implementation:
1. Owner resolves O203-06 consumption semantics and quota reset cycle.
2. Owner/architecture chooses a separate representation for quota-cycle identity and global monthly budget identity.
3. D-05 and O-113 decisions define evidence and retention requirements.
4. Exact subscription-cycle source is specified for first payment, renewal, delayed event, refund, cancellation, expiry and account close.
5. All callers of legacy AI accounting APIs are inventoried.
6. Global lock order is updated with fence → monthly budget serialization → per-user quota resource → request/usage rows (or a proven alternative).
7. Tests cover two users with different subscription cycles in the same calendar month, one shared monthly budget, month-boundary settlement, renewal idempotency, close races, refund and backend parity.

No source/schema change is authorized by G209.

## 11. Acceptance cases

- G209-01: two users with different subscription cycles share one monthly global request ceiling.
- G209-02: two users with different subscription cycles share one monthly ruble budget.
- G209-03: the same user cannot exceed the plan quota inside one exact subscription cycle.
- G209-04: renewal creates one new cycle quota identity exactly once.
- G209-05: duplicate/delayed payment does not create duplicate quota cycles.
- G209-06: request settlement after month rollover adjusts the original monthly budget reservation.
- G209-07: request settlement after subscription rollover adjusts the original quota-cycle reservation.
- G209-08: confirmed failure releases only the exact request's quota/cost reservation as approved.
- G209-09: ambiguous provider outcome remains held and cannot be auto-retried.
- G209-10: Telegram delivery failure does not alter provider cost accounting.
- G209-11: close/revoke cannot erase evidence required for in-flight settlement.
- G209-12: two PostgreSQL connections cannot double-reserve either budget or quota.
- G209-13: SQLite and PostgreSQL have equivalent accounting outcomes.
- G209-14: legacy monthly aggregate history is not falsely assigned to a subscription cycle.

## 12. Non-actions

This is static documentation only. No source or test files changed; no tests, compile, Actions, schema, database/Neon, provider API, Telegram API, production, deployment, merge or PR workflow operations were performed.
