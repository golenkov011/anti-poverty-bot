# G411 — Admin payment-event processed reconciliation decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 96dc13eab52e1415892a358b847a6e5c7750ff4e
Status: SOURCE-DERIVED OWNER DECISION PACKET — NO ACTION SELECTED OR APPROVED; NO IMPLEMENTATION AUTHORIZED.

## 1. Decision requested

G410 completed the source-only review-promotion slice for candidate G from G409. The next adjacent administrative action in G408 is candidate H:

`/payment_event_reconcile TELEGRAM_CHARGE_ID`

This command may mark a durable Telegram payment inbox event `processed` and resolve a matching review row, but only when the exact paid payment and an already-existing active subscription/chain prove that the entitlement is already present.

This packet asks the owner whether to authorize a **source-only implementation slice** for candidate H. It does not add H to the G405 recovery API allow-list and does not authorize an API, worker, database, PostgreSQL, Neon, DDL, credentials, deployment or production change.

## 2. Recommendation

**Recommend candidate H as the next narrowly scoped source-only slice, subject to the explicit boundaries in section 7.**

Why it follows G410:
- it acts on the same durable Telegram payment inbox;
- it does not call Telegram provider APIs;
- it must not create or extend entitlement;
- it can be implemented as a dedicated purpose-bound capability, rather than reusing a broad settlement/recovery helper;
- the current code already contains a detailed exact-entitlement predicate and a small set of legacy tests, which provide a source baseline.

Why it is not risk-free:
- it changes two durable records: the inbox event and, when present, the review ledger;
- a false positive could hide an unresolved payment event by marking it processed;
- the current helper uses direct storage SQL and a payment lock, but does not acquire the Authorization Fence;
- its boolean return value does not distinguish success, terminal state, missing event and evidence mismatch;
- PostgreSQL capability parity and integration tests do not exist.

If the owner prefers not to introduce another SQLite-only capability before PostgreSQL parity work, choose NONE and continue with the G405/G406 recovery-service design and PostgreSQL readiness gates instead.

## 3. Current source snapshot

Source files fetched from the active branch at parent `96dc13eab52e1415892a358b847a6e5c7750ff4e`:

| File | Blob SHA | Relevant source |
|---|---|---|
| `commercial.py` | `dd0929d95d7a4140bfc4f38abc5bc0292728964e` | `admin_reconcile_payment_event`, lines 4249–4279 |
| `commercial_storage.py` | `f9f7f9beb98b76ed14f79e21e860bc6cefec0dff` | `reconcile_payment_event_as_processed`, lines 4418–4477; `_has_exact_committed_payment_entitlement`, lines 1603 onward |
| `tests/test_commercial_storage.py` | `d8a0b5b71f49e1a6d1c3b1f37a3ffc78a6869b62` | legacy exact-entitlement reconciliation tests |
| `tests/test_payment_confirmation_service.py` | `1a53bfd8c17e76b7067e9ac54cd58ee130ce48b0` | normal settlement Authorization Fence tests |
| `transaction_uow.py` | `430f4789684d4304c5e577b446ecf26d2c1c25db` | current payment capability contracts; no processed-reconciliation method |
| G408 | `2b08949e5244b996f5111ffef1673eed0a0d2f41` | Action contract H and required evidence |
| G409 | `ad5f3b349ab8d3fee4c858d710ad1b63ec258e2a` | first-action owner decision packet |

This is a static source review, not runtime or production observation.

## 4. Existing behavior and exact proof

### 4.1 Handler

`commercial.py::admin_reconcile_payment_event`:
- checks `ADMIN_TELEGRAM_ID`;
- accepts one charge ID;
- calls `reconcile_payment_event_as_processed(charge_id)`;
- reports an exception as unchanged;
- reports `False` as evidence insufficient and points the operator to `/payment_event_review`;
- reports `True` as processed, with an explicit statement that no new access was issued.

The handler has no direct SQL, but its service boundary is currently a legacy storage function.

### 4.2 Storage transaction

`commercial_storage.py::reconcile_payment_event_as_processed` currently:
1. reads event owner and state;
2. accepts only `received` or `needs_review`;
3. inserts/locks the per-user `payment_user_locks` row (with `FOR UPDATE` on PostgreSQL);
4. re-reads the event evidence;
5. calls `_has_exact_committed_payment_entitlement`;
6. resolves a matching `confirmed_payment_reviews` row if present;
7. changes the inbox event to `processed`, clears `failure_reason`, writes `processed_at`;
8. requires exactly one event row updated and commits.

The transaction does not create or update payment, intent, subscription or chain entitlement rows.

### 4.3 Existing exact-entitlement predicate

The current helper checks:
- inbox state is `received` or `needs_review`;
- currency is XTR, recurring flag is true, recurring-first flag is 0 or 1, expiry exists;
- exact payment row exists for the charge and matches event user, payload, currency and amount, with status `paid`;
- exact payment intent exists for the payload and matches user, plan, currency, amount, with status `paid`;
- if a review row exists, its payment/event identity fields match the inbox event;
- current subscription exists, is active, has the same plan and a non-empty latest payment charge ID;
- exactly one subscription chain exists for the same user and invoice payload;
- chain is active and its initial/latest charge IDs match the subscription's initial/latest charge IDs;
- chain plan, currency, amount and expiry match the subscription;
- event expiry is not later than chain expiry;
- first recurring event matches the chain's initial charge; a later renewal cannot masquerade as the initial charge;
- when a later renewal has advanced the same chain, its latest payment must match the user/payload/plan/currency/amount, be paid and be no earlier than the event payment, with a later chain expiry.

The existing test `test_stale_payment_event_reconciles_only_when_exact_entitlement_exists` covers an earlier inbox event whose same chain has already advanced to a later renewal. Other tests refuse missing entitlement and `refund_pending` payment states.

## 5. Gaps and risks found

1. **No Authorization Fence.** The current reconciliation path takes `payment_user_locks` but never locks or reads `user_authorization_fences`. The normal payment settlement path does lock Authorization Fence first, then payment scope. A future typed capability must establish the correct lock order and explicitly define how a blocked fence affects this bookkeeping-only action.
2. **Boolean result is ambiguous.** `False` currently combines missing event, terminal state, wrong status and evidence mismatch. `True` means the state changed; an already-processed event is returned as `False`. The handler therefore cannot give a precise idempotent response.
3. **Review row status is not part of the proof.** The current predicate compares identity fields of a review row but does not select or validate its status. The transition later updates only rows with `status='needs_review'`, and zero updated review rows are allowed. A new contract must define whether an absent review row, a matching `needs_review` row, or an already-resolved row is acceptable.
4. **No dedicated capability.** There is no `PaymentSettlementCapability` method for this action, no service entry point in `payment_confirmation_service.py`, and no PostgreSQL adapter.
5. **Legacy direct SQL remains active.** The handler calls the storage helper directly. The helper owns its own connection and commits internally, outside the existing transaction-session/UoW boundary.
6. **No immutable recovery-request audit.** The current action does not persist a G405 request ID, canonical digest, authenticated service identity or worker lifecycle. G410's HMAC reason references must not be mistaken for that separate audit system.
7. **PostgreSQL readiness is not established.** Existing SQL uses backend conditionals, but no PostgreSQL 17 integration tests prove lock order, row-count behavior, transaction rollback or isolation for this administrative path.

## 6. Proposed outcome contract

If approved, replace the boolean result with a typed result. Candidate statuses:

- `PROCESSED`: exact proof passed and the inbox event was atomically marked processed;
- `ALREADY_PROCESSED`: exact event is already processed; no write required;
- `NOT_FOUND`: no event for the exact charge ID;
- `NOT_RECONCILABLE`: event exists but status/evidence is not eligible or exact entitlement proof fails;
- `CONFLICT`: payment/review/chain identity is inconsistent or multiple chain candidates exist;
- `FENCE_UNAVAILABLE`: Authorization Fence is missing or cannot be read safely;
- `STORAGE_OUTCOME_UNKNOWN`: the caller cannot establish whether the transaction committed; do not retry as a new action.

The exact enum names and whether some cases should map to `NEEDS_REVIEW` rather than `NOT_RECONCILABLE` require owner approval during the implementation contract. No success outcome may imply that a payment was newly accepted or that entitlement was granted.

## 7. Proposed source-only scope if approved

### In scope
1. Add a dedicated typed `mark_payment_event_processed_from_existing_entitlement` capability to the payment UoW contract.
2. Implement the SQLite adapter using the caller-owned transaction; it must not open, commit, rollback or close a connection.
3. Acquire the same-user Authorization Fence first, then the payment-scope lock, and re-read the complete event/payment/intent/review/subscription/chain snapshot under those locks.
4. Reuse or extract the exact-entitlement predicate only if the extraction preserves its full current proof and can be tested independently.
5. Define explicit behavior for `dispatch_blocked` and all fence reasons. The action never dispatches, creates entitlement or changes the subscription; nevertheless, it must not silently bypass account-close or privacy invariants.
6. Define review-row semantics: identity must match; only a `needs_review` row may be resolved; a mismatched or contradictory row fails closed; absence is allowed only if explicitly retained as compatible with current behavior.
7. Update only the review row and inbox event in one transaction. Do not write to payments, payment intents, subscriptions or subscription chains.
8. Add a service entry point in `payment_confirmation_service.py` that uses the existing payment UoW and fails closed on non-SQLite backend.
9. Refactor the Telegram handler to call the service, preserve the current `ADMIN_TELEGRAM_ID` check, and render typed outcomes accurately.
10. Add focused tests for exact match, already processed, missing event, wrong owner, mismatched payment/intent/review, missing/inactive/advanced chain, later renewal, refunded/refund-pending payment, blocked/missing Authorization Fence, concurrent duplicate calls, failed review update rollback and no entitlement mutation.
11. Keep existing automatic payment receipt/settlement behavior unchanged.
12. Write a source-only implementation report.

### Explicitly out of scope
- G405 recovery API, request store, worker, queue or OpenAPI implementation.
- Adding candidate H to any recovery API request-kind allow-list.
- PostgreSQL adapter, PG17 DDL or database migration.
- Neon/PostgreSQL/SQLite live database inspection or modification.
- New tables, columns, indexes, triggers, migration manifest or migration runner.
- Roles, grants, credentials, network or deployment changes.
- Refund, cancellation, payment settlement, subscription mutation, entitlement grant or Telegram provider calls.
- Payment flags, runtime configuration, PR, merge, release or production deployment.

## 8. Acceptance criteria

- The Telegram handler has no direct SQL and does not call a direct-storage helper that owns a connection/commit.
- The typed capability is usable only inside the caller-owned payment transaction.
- Authorization Fence lock precedes payment lock; the blocked-fence policy is explicit and tested.
- All positive evidence is read consistently under the same transaction and lock.
- A later renewal may validate an earlier event only when the same exact chain and latest paid payment satisfy the existing proof.
- A refunded or `refund_pending` payment can never be marked processed by this action.
- Review row identity/status conflicts fail closed.
- The operation changes only inbox/review status metadata; it never creates or modifies payment, intent, subscription or chain entitlement.
- Duplicate execution is idempotent and reports `ALREADY_PROCESSED` distinctly.
- Transaction rollback preserves both rows if either write fails.
- Tests are authored; they are not described as passing unless actually executed.
- Non-SQLite backend continues to fail closed.

## 9. Owner decisions

Please select one:

- **H-SOURCE:** approve only the source-only scope in section 7 and acceptance criteria in section 8.
- **NONE:** do not implement another action yet; keep the recovery allow-list empty and prioritize G405/G406 service architecture plus PostgreSQL readiness.
- **OTHER:** name another G408 candidate (A, B, C, D, E or F); it requires its own separate scope packet.

If H-SOURCE is approved, the implementation must still stop before PostgreSQL, DB/Neon, DDL, roles, credentials, API/worker, deployment, merge or production use.

## 10. Explicit non-actions

No code, tests, SQL/DDL, schema, API, worker, queue, database/Neon connection or inspection, role/grant/credential, provider action, payment flag, runtime setting, PR, merge or deployment was changed or performed. No request kind was added or approved. G411 is a decision packet only.
