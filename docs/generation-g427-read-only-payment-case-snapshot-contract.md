# G427 — read-only payment case snapshot contract

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: d31cc7ed652073a2446b2c42ccd8cc3362881865
Status: design contract, not implementation authorization.

## 1. Purpose and scope

Specify the smallest stable interface for a read-only dossier for one exact Telegram Stars charge. The dossier is an operator aid. It is not a payment decision, a manual override, or a provider reconciliation action.

No new database table is required. The initial implementation is SQLite-only. PostgreSQL must fail closed until its read-only adapter and concurrency policy are separately implemented and tested.

## 2. Public service boundary

Proposed service:

```python
def get_payment_review_case(
    *,
    charge_id: str,
    admin_user_id: int,
) -> PaymentReviewCaseSnapshot:
    ...
```

Boundary rules:
- The Telegram handler checks `ADMIN_TELEGRAM_ID` before calling the service.
- The service independently validates positive integer `admin_user_id` and bounded exact `charge_id` (non-empty, maximum 256 characters, no whitespace/control characters).
- Do not accept owner user ID, payload, amount, plan, or any database filter from the caller.
- Do not accept arbitrary SQL, table names, pagination expressions, or raw connection objects.
- The service does not call Telegram, AI, refund, cancellation, or any other provider.
- The service never writes, repairs, claims, or changes any record.

The command name remains a presentation decision for a later implementation step. Suggested command: `/payment_case CHARGE_ID`.

## 3. Typed result contract

Use immutable dataclasses and string enums in `transaction_uow.py` (or the existing contracts module if source inspection finds a closer established home). Keep the public result small and explicit.

### Top-level outcome

`PaymentReviewCaseStatus`:
- `FOUND`: a case snapshot was read; individual sections can still be missing or conflicting.
- `NOT_FOUND`: neither durable payment inbox event nor confirmed review row exists for the exact charge.
- `FENCE_BLOCKED`: owner could be identified, but the Authorization Fence is missing, blocked, or unreadable. Return no payment/subscription details.
- `UNAVAILABLE`: read-only adapter/backend unavailable or snapshot could not safely be completed. Return no partial data that might be mistaken for a complete dossier.

### Section state

`PaymentReviewSectionStatus`:
- `PRESENT`
- `MISSING`
- `CONFLICT`
- `NOT_READ`

Every section carries one status and a bounded machine-readable reason code. Do not expose raw exception strings.

### Snapshot envelope

`PaymentReviewCaseSnapshot`:
- `status: PaymentReviewCaseStatus`
- `charge_id: str` (exact requested ID)
- `as_of: datetime` (timezone-aware UTC, captured once for presentation)
- `event: PaymentReviewEventSnapshot`
- `review: PaymentReviewLedgerSnapshot`
- `payment: PaymentReviewPaymentSnapshot`
- `intent: PaymentReviewIntentSnapshot`
- `subscription: PaymentReviewSubscriptionSnapshot`
- `chains: PaymentReviewChainSnapshot`
- `operations: PaymentReviewOperationsSnapshot`
- `entitlement_evidence: PaymentReviewEvidenceStatus`
- `reason_codes: tuple[str, ...]`

If top-level status is `NOT_FOUND`, `FENCE_BLOCKED`, or `UNAVAILABLE`, all detail sections are `NOT_READ` or empty by contract. No mixed partial response.

### Minimal fields by section

**Event**
- section status;
- owner Telegram user ID;
- event status;
- amount, currency;
- recurring and first-recurring markers;
- Telegram expiry and received timestamp;
- bounded/sanitized failure reason;
- immutable identity comparison result against review row.

**Review**
- section status;
- review status;
- created timestamp;
- bounded/sanitized operator/system reason;
- immutable identity comparison result against event.

**Payment**
- section status;
- owner ID, plan, amount, currency, status, created timestamp;
- exact owner/amount/currency/payload/plan comparison result against event/intent.
- Never return raw invoice payload; compare it internally only.

**Intent**
- section status;
- owner ID, plan, amount, currency, status;
- exact immutable-field comparison result.
- Never return raw payload.

**Subscription**
- section status;
- owner ID, plan, status, expiry;
- original charge ID and latest payment charge ID;
- auto-renew state only if stored in the exact subscription row.

**Chains**
- section status;
- candidate count;
- for exactly one candidate: initial/latest charge IDs, plan, amount, currency, expiry, state and auto-renew state;
- for zero candidates: MISSING;
- for more than one candidate: CONFLICT and no arbitrarily selected candidate.

**Operations**
- section status;
- only exact refund operations for the requested charge and exact cancellation operations correlated to the selected chain;
- for each: operation type, provider, status, workflow correlation state, created/updated/completed timestamps;
- legacy operation without workflow ID is explicitly `LEGACY_UNCORRELATED`;
- missing operation is `MISSING`, never evidence that no provider effect occurred;
- do not expose operation fingerprints, HMAC digests, raw external references, lease tokens, audit actor hashes or internal key versions.

**Evidence**
- `VERIFIED_EXISTING_ENTITLEMENT`
- `NOT_VERIFIED`
- `CONFLICT`
- `NOT_APPLICABLE`
- `NOT_CHECKED`

Reuse `verify_existing_paid_entitlement` with an execute callback bound to the same snapshot connection. Do not duplicate its checks. VERIFIED is bookkeeping evidence only; it does not authorize creating or extending an entitlement.

## 4. Read-only transaction and capability contract

Add `TransactionPurpose.PAYMENT_REVIEW_READ`. It must be accepted only with `write=False`; `write=True` is rejected before a session is opened.

Add one narrow protocol, e.g.:

```python
class PaymentReviewReadCapability(Protocol):
    def get_case(self, *, charge_id: str) -> PaymentReviewCaseSnapshot:
        ...
```

Add one immutable capability set and one composed read-only UoW containing only that capability. Do not include payment mutation, intent mutation, ExternalOperation mutation, settlement, refund, cancellation, user-data write or generic SQL methods.

Extend the transaction manager with one explicit `payment_review_read_unit_of_work()`. It must call the existing private `_unit_of_work(read_only=True, ...)` lifecycle. It must not widen `readiness_unit_of_work()` or reuse write-capable payment/user-data UoWs.

Backend session contract:
- Add a dedicated `payment_review_read_capability()` builder.
- It must reject calls unless the session is active and read-only.
- It must return only the narrow capability, never the connection.
- SQLite session configures `PRAGMA query_only=ON` before `BEGIN`; tests must verify write attempts fail.
- PostgreSQL session uses `BEGIN READ ONLY`; until its capability exists, the builder fails closed.

## 5. Owner identification, fence and snapshot ordering

One transaction and one physical connection are mandatory.

1. Open `PAYMENT_REVIEW_READ` read-only UoW.
2. Perform a minimal exact lookup by charge ID across durable inbox event and review ledger to identify the owner. This lookup returns no customer-facing detail.
3. If neither exists, return `NOT_FOUND`.
4. If event and review identify different owners, return `UNAVAILABLE` with an internal conflict reason and no detail.
5. Read the owner's Authorization Fence first, on the same connection and transaction.
6. If fence missing, blocked, or unreadable, return `FENCE_BLOCKED` with no payment/intent/subscription data.
7. Re-read event and review after the fence check, then read all remaining sections using the same connection and transaction.
8. Build the immutable snapshot and commit the read-only transaction.

The SQLite fence read is not a row-level writer lock. It establishes ordering and a consistent as-of snapshot only. Do not describe it as preventing concurrent writes or account deletion. The case is a historical snapshot, not a live provider status.

If a privacy revoke/delete races with the snapshot, the result must be internally consistent within the SQLite snapshot and its `as_of` marker. If policy requires stronger serialization against deletion, stop and obtain a separate design decision; do not fake a lock.

## 6. Failure semantics

- Validation error: reject before opening a database session.
- Exact case absent: `NOT_FOUND`.
- Fence absent/blocked: `FENCE_BLOCKED`; no sensitive detail.
- Inconsistent owner identities: `UNAVAILABLE`; no sensitive detail.
- Missing individual records: `FOUND` with that section `MISSING`, and evidence `NOT_VERIFIED`.
- Contradictory immutable facts: `FOUND` with relevant section `CONFLICT`, top-level reason code, and evidence `CONFLICT`.
- Backend/transaction/read failure: `UNAVAILABLE`; do not return a partial dossier.
- Unsupported PostgreSQL backend: `UNAVAILABLE`; no legacy getter fallback.

No missing row, timeout, provider-history absence, or unreadable component may be converted into a positive refund/cancellation/no-effect conclusion.

## 7. Formatting and privacy contract

The Telegram formatter:
- escapes HTML/Markdown/control characters according to the bot's configured parse mode;
- truncates each free-text reason to a fixed bounded length (suggested 240 characters) with an explicit truncation marker;
- masks payloads completely (no raw payload, no partial payload unless a separate security review approves it);
- never prints internal digests, HMAC values, fingerprints, operation IDs, lease data or secrets;
- limits output to a bounded number of Telegram messages, each safely below Telegram's message limit;
- includes `as_of`, part numbering when split, and a visible "snapshot may change" note;
- never silently drops a section. If a safe bounded rendering is impossible, returns a clear incomplete-display message and does not imply the omitted section is clean.

## 8. Required tests before implementation is considered complete

Contract/manager:
1. `PAYMENT_REVIEW_READ` accepts read-only and rejects write before session factory invocation.
2. Only `PaymentReviewReadCapability` is exposed; no write capability or raw connection leaks.
3. The UoW begins once, commits once on success, rolls back once on failure, closes once.
4. Capability builder rejects inactive and write-capable sessions.
5. SQLite `query_only` is enabled before transaction start; attempted INSERT/UPDATE/DELETE/DDL fail.

Case capability:
6. Exact event/review owner lookup; absent both -> NOT_FOUND.
7. Event/review owner mismatch -> UNAVAILABLE with no detail.
8. Fence read precedes all sensitive payment/user rows.
9. Missing/blocked fence -> FENCE_BLOCKED and no sensitive section data.
10. All case queries and canonical evidence verifier use one connection and one transaction.
11. Complete exact case -> FOUND with correct typed sections.
12. Each missing section is explicit; no inferred positive provider outcome.
13. Amount, currency, owner, payload, plan, expiry and charge identity mismatches -> CONFLICT.
14. Multiple chains -> CONFLICT; no first-row selection.
15. Refund/cancellation operations correlate only by exact charge and chain/workflow.
16. Legacy cancellation without workflow ID -> LEGACY_UNCORRELATED.
17. No raw payload, fingerprint, HMAC, lease token, actor hash or exception text in returned/displayed data.
18. Read does not mutate any table; compare database contents before/after.
19. No Telegram/provider/AI call.
20. Snapshot remains internally consistent under a concurrent writer; document SQLite journal-mode assumptions.
21. PostgreSQL builder fails closed until its separately approved adapter is present.
22. Formatter handles control characters, oversized reasons, split messages and no silent omission.

Run focused tests and full `pytest -q` on the exact candidate SHA when a test runner is available. Authored tests are not passing evidence.

## 9. Minimal implementation order

1. Contract types and purpose validation.
2. Manager/session capability wiring with fail-closed default.
3. SQLite capability query implementation on one private connection.
4. Focused contract and non-mutation tests.
5. Read-only service and canonical evidence integration.
6. Admin handler and bounded formatter.
7. Stable queue pagination separately, only if still needed.
8. PostgreSQL implementation only after the approved exact target/role and read-only concurrency policy.

Do not create a new table, generic report engine, new journal, generic admin SQL endpoint, manual approve/reject operation, or duplicate entitlement verifier.

## 10. Explicit non-authorization

This contract does not authorize production database access, Neon changes, DDL/migrations, PostgreSQL target selection, runtime backend switch, payment enablement, Telegram provider calls, refund/cancellation, entitlement changes, PR creation, merge or deployment.

Implementation remains gated by the existing source-only boundary and actual test availability. No tests may be described as passing until executed on the exact candidate commit.

## 11. Verification status

This document is based on static source inspection of the active integration branch. No application source or tests were changed or executed. No database, Neon, Telegram, production configuration, CI, PR, merge or deployment was touched.
