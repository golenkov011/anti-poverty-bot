# G210 — AI Budget Aggregate Deletion Integrity and Legacy Caller Inventory

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only; source-backed static audit.  
**Decision status:** O203-06 remains open. No source/test/schema implementation is authorized.  
**Related:** G178–G200, G203–G209.

## 1. Executive findings

G210 identifies an additional integrity defect in the current AI accounting design:

**The global monthly AI request and cost ceilings are calculated by summing user-scoped rows in `ai_usage`, but privacy revoke and account deletion remove those rows.** Removing a user's personal data can therefore also erase that user's contribution to the service-wide monthly request/cost totals. This can make the current global ceiling undercount already reserved or incurred provider usage.

This is not a theoretical consequence of a proposed 30-day quota cycle; it is present in the current source model. No live overrun was observed. It is a static correctness risk requiring a separate aggregate/accounting ownership decision.

G210 also confirms:
- the live `/ask` path uses `begin_ai_request()` and `settle_ai_request_by_id()`;
- older aggregate APIs remain in the storage module and are used by tests;
- `tests/test_postgres_integration.py` exercises both legacy and request-ledger APIs;
- the full migration cannot simply repurpose `ai_usage.period`.

## 2. Source baseline

| File | Blob SHA | Inspected scope |
|---|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | `ai_usage` DDL; reservation/settlement; revoke/delete; legacy AI APIs. |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | live `/ask` imports, reservation and settlement callsites. |
| `tests/test_commercial_storage.py` | `a79620fcdc5f456ae84ecab0b6ab106d29da63e7` | legacy API regression coverage and request-ledger tests. |
| `tests/test_postgres_integration.py` | `a5f09c7499cfe40c19d5d898bd32f70011e9590d` | PostgreSQL legacy aggregate and request-ledger integration test callsites. |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | provider configuration and request estimation; no direct storage API caller. |

## 3. Deletion versus global aggregation

### 3.1 Global ceilings currently read user-scoped aggregates

`begin_ai_request()` reads:

- `SUM(request_count)` from `ai_usage` for the supplied `period`;
- `SUM(cost_kopecks)` from the same rows and period.

It rejects a reservation if either `AI_MONTHLY_GLOBAL_LIMIT` or `AI_MONTHLY_BUDGET_RUB` would be exceeded. The PostgreSQL advisory lock is also keyed by that same period.

### 3.2 User revoke/delete removes the aggregate rows

Both `revoke_privacy_consent(user_id)` and `delete_account_data(user_id)` delete `ai_usage` rows for that user. Both also delete the user's `ai_requests` rows (and associated reconciliation confirmation rows).

The request ledger therefore does not currently preserve an independent service-wide monthly aggregate after user deletion. A late settlement for an in-flight request may also become impossible after its user-owned request row has been deleted, which is already covered by G200.

### 3.3 Consequence

If user A has accumulated monthly requests and cost, and then revokes privacy consent or deletes their account:
1. A's `ai_usage` row is removed.
2. Global monthly totals calculated by summing `ai_usage` decrease.
3. The next reservation can observe artificially lower global totals.
4. The project can admit new AI reservations despite already having reached its intended monthly request/cost ceiling.

This is an accounting integrity problem, not an argument to retain all personal financial data. The aggregate needs a clearly defined owner, minimal data shape and lawful retention basis.

## 4. Required accounting separation

The architecture must separate at least four records/concepts:

1. **User quota entitlement:** user + exact paid subscription-cycle identity + quota state.
2. **Service-wide monthly budget:** calendar month + reserved cost + actual cost + request ceiling usage, without unnecessary financial profile or chat content.
3. **Per-request evidence:** request identity, provider/model/tariff, cycle reference, budget month, invocation state and settlement/reconciliation status, with retention and pseudonymization controlled by D-02/D-05/O-113.
4. **Answer delivery:** separate Telegram delivery state/receipt, not mixed with provider cost or user quota.

The global budget aggregate must not be a disposable side-effect of the user's profile row. It needs a durable accounting owner and transactionally updated reservation/settlement/release semantics.

A user deletion/revoke workflow must:
- delete or anonymize personal profile and request details according to the approved legal policy;
- not silently subtract already incurred service-wide provider cost from the monthly ceiling;
- preserve enough minimal evidence for an in-flight provider operation to settle or reconcile;
- prevent a deleted user's stale request from authorizing a new provider call or answer delivery;
- distinguish current-month reservations from confirmed actual cost.

Whether a pseudonymized or aggregate record can be retained, and for how long, is a legal decision; G210 does not assume that it can.

## 5. Legacy API caller inventory

The inspected source modules show the following:

| API | Live `/ask` callsite | Test coverage/callsites | Static conclusion |
|---|---|---|---|
| `begin_ai_request` | Yes, `commercial.py` | SQLite and PostgreSQL request-ledger tests | Current primary request-ledger path. |
| `settle_ai_request_by_id` | Yes, `commercial.py` | SQLite and PostgreSQL request-ledger tests | Current primary successful settlement path. |
| `fail_ai_request_by_id` | Imported in `commercial.py`; no ordinary provider-exception release in `/ask` | Request-ledger tests and reconciliation tests | Keep conservative ambiguity behavior; do not infer every provider exception is definitely unaccepted. |
| `reserve_ai_request` | No direct call found in inspected `commercial.py` | SQLite and PostgreSQL aggregate concurrency tests | Legacy API still has regression/contract coverage. |
| `settle_ai_request` | No direct call found in inspected `commercial.py` | SQLite tests | Legacy API still has regression/contract coverage. |
| `consume_ai_quota` | No direct call found in inspected `commercial.py` | Consent/quota and global-limit tests | Legacy API still has regression/contract coverage. |
| `record_ai_cost` | No direct call found in inspected `commercial.py` | Monthly usage tests | Legacy API still has regression/contract coverage. |
| `can_spend_ai_budget` | No direct call found in inspected `commercial.py` | Budget tests | Legacy API still has regression/contract coverage. |

This inventory covers the inspected live modules and named test files, not every repository file or dynamically loaded integration. Before removing/repurposing legacy functions, search all branch files, scripts and tests and verify no external/admin tool imports them.

## 6. Design alternatives for aggregate survival

### Option A — Dedicated global monthly accounting ledger (recommended candidate)

- A service-owned monthly aggregate is keyed by calendar month, not user ID.
- Reservation, settlement and confirmed release update this aggregate atomically with the request state.
- Per-user quota is tracked separately by exact subscription cycle.
- Personal data deletion cannot erase the global month aggregate.
- Request-level evidence remains separately governed by retention and pseudonymization policy.

This is the cleanest separation of business quota, provider budget and user erasure, but needs D-01/D-02/D-05/D-08/D-09/D-10 and O-113 decisions before schema.

### Option B — Retained minimal pseudonymous accounting rows

- Keep per-request cost evidence under a stable pseudonymous key.
- Remove direct user identity and profile/financial data on revoke/delete.
- Maintain global monthly aggregates from the retained evidence.

This may help reconciliation and audit, but stable pseudonyms and retention can still be personal data and require legal/security approval. It is not automatically safer or lawful.

### Option C — Aggregate-only month row plus separately removable request detail

- Maintain a service-wide month row that records reserved/actual cost and global request count.
- Request details can be deleted/anonymized when legally required, while the aggregate remains.
- Atomic consistency must be guaranteed so an erased request cannot leave a permanently stuck reservation or subtract actual cost incorrectly.
- For an in-flight request, a minimal opaque operation receipt must survive until the outcome is resolved, subject to approved retention.

This may be the minimum data design, but exact deletion/reconciliation semantics must be approved.

G210 recommends evaluating A and C together: service-owned monthly totals plus the smallest lawful per-request evidence necessary to resolve in-flight operations.

## 7. Required lock and transaction contract

With the approved O203-01 first-fence rule, reservation should follow one deterministic order, provisionally:

1. user authorization fence;
2. global monthly budget serialization row/resource;
3. user subscription-cycle quota row/resource;
4. AI request and provider-operation records;
5. minimal audit/outbox.

This order is a candidate only and must be reconciled with G203's full lock graph. Settlement must use the exact persisted request references and update the monthly aggregate and per-user quota atomically. Revoke/delete must not lock/delete in a reverse order.

If the global budget is a single service-owned monthly row, the concurrency bottleneck is intentional: it protects one shared monthly ceiling. Any sharding/partitioning must preserve a provable aggregate limit.

## 8. Required decision additions

Before source implementation, the owner/architecture packet must explicitly settle:

- whether global request count counts reservations, invocation markers, billable calls or completed responses;
- whether provider cost is reserved at estimate and finalized by reported/verified usage;
- how actual cost exceeding the estimate affects a hard monthly budget;
- whether a global aggregate may be retained after personal data deletion and under what legal basis/retention period;
- what minimal in-flight evidence survives revoke/delete;
- whether a confirmed provider failure releases user quota, global request ceiling, provider cost reserve, or each independently;
- how a refund/cancellation interacts with already incurred provider costs and consumed quota.

These questions are distinct from the user-visible paid-plan quota semantics in G208.

## 9. Acceptance matrix

- G210-01: privacy revoke cannot reduce already incurred service-wide monthly cost.
- G210-02: account deletion cannot reduce already incurred service-wide monthly cost.
- G210-03: pending in-flight provider reservations remain reconcilable after revoke/close.
- G210-04: deletion cannot authorize new provider calls or answer delivery.
- G210-05: confirmed failure releases only the exact authorized counters and reservation.
- G210-06: actual provider cost remains counted after request-detail erasure under approved policy.
- G210-07: two users with different quota cycles still share one global monthly ceiling.
- G210-08: concurrent reservations cannot overspend the global budget.
- G210-09: global budget lock and user quota lock obey the approved fence-first order.
- G210-10: SQLite/PostgreSQL parity for reservation, settlement, revoke and deletion.
- G210-11: no raw chat text, financial answers or direct identifiers are required in the global aggregate.
- G210-12: all legacy APIs have a complete callsite inventory before deprecation/removal.

## 10. Blockers and non-actions

Blockers remain: O203-06 final owner selection; D-01/D-02/D-05/D-08/D-09/D-10; G34-O1..O5 where close integration is involved; O-113-01..10 retention/legal review; and full lock-order proof.

No source or test files changed. No tests, compile, Actions, schema, database/Neon, provider API, Telegram API, production, deployment, merge or PR workflow operations were performed.
