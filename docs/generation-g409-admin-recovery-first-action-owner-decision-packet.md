# G409 — First administrative recovery action owner decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 2cb1d772f9047ec93724354640ac4c304cc8cafe
Status: OWNER DECISION PACKET — NO ACTION SELECTED OR APPROVED; NO IMPLEMENTATION AUTHORIZED.

## 1. Decision requested

G407 inventoried 22 administrative commands. G408 defined eight action variants across seven business families. The recovery API allow-list is intentionally empty.

This packet asks the owner to select whether one narrowly bounded action may enter a **source-only implementation slice** first. Selection here would authorize only the exact code/tests scope written in the selected decision record. It would not authorize SQL/DDL, database/Neon inspection, role/grant/credential changes, API/worker deployment, production configuration, payment activation, PR/merge or release.

## 2. Recommendation

**Recommend candidate G — payment inbox event promotion to manual review**:

`/payment_event_review TELEGRAM_CHARGE_ID`

Why this is the least risky first candidate:
- it records that an exact durable Telegram payment event requires review;
- the handler's intended semantics explicitly do not grant access;
- it does not call Telegram's refund or cancellation provider methods;
- G399-B already maps `review_telegram_payment_event` to a fenced FINALIZE UoW;
- it is narrower than first-payment recovery, renewal recovery, AI billing reconciliation or refund;
- it can establish a clean pattern for exact subject validation, request-to-business-operation linkage, actor audit and fail-closed handling.

Important limitation:
- the existing typed review service is SQLite-backed; G399-B says no PostgreSQL payment/refund/update/ExternalOperation adapters exist;
- the current Telegram handler still performs surrounding direct-storage reads through `get_telegram_payment_event` and related helpers;
- therefore this is a candidate for a source-only boundary cleanup and tests, **not** a PostgreSQL-ready or deployable recovery action.

## 3. Candidate comparison

| Candidate | External provider side effect | Entitlement / money risk | Existing typed boundary | Main blocker | Relative suitability |
|---|---|---|---|---|---|
| A. Subscription-chain cancellation | Yes, Telegram cancellation | Changes auto-renew state; ambiguous provider outcome | SQLite cancellation capability + ExternalOperation | PG adapter and causal cancellation proof | Low |
| B. Stars refund | Yes, Telegram refund | Direct financial effect and entitlement revocation | SQLite PaymentRefundCapability + ExternalOperation | PG adapter, orphan adoption path, positive refund evidence | Very low |
| C. AI usage settlement | No new provider call, but billing ledger mutation | Consumes reservation and records actual cost | Normal AI settlement methods exist; admin reconciliation is separate direct SQL | Admin-specific typed capability and provider evidence | Low |
| D. AI definite failure | No new provider call, but reservation release | Incorrect release can undercount provider cost | Normal AI failure method exists; admin reconciliation is separate direct SQL | Positive non-billable failure proof and admin capability | Low |
| E. First recurring payment recovery | No new charge, but local entitlement restoration | Can grant paid access | Legacy direct-storage multi-table recovery | PG capability and exact first-payment evidence | Very low |
| F. Renewal recovery | No new charge, but local entitlement extension | Can extend paid access incorrectly | Legacy direct-storage multi-table recovery | PG capability and exact renewal/chain proof | Very low |
| G. Payment inbox event review | No | Must not grant access | Fenced review UoW exists in SQLite service path | Handler boundary and PG adapter | **Best first candidate** |
| H. Payment event processed reconciliation | No | Can hide an unprocessed event if proof is wrong | Legacy direct helper | Exact existing entitlement proof and typed PG capability | Low |

Read-only commands are excluded from this comparison because they belong to a separate read-only query interface, not the recovery request worker.

## 4. Proposed source-only scope if candidate G is approved

### In scope
1. Trace the exact current call graph from `admin_payment_event_review` through event lookup and `review_telegram_payment_event` to the underlying SQLite capability.
2. Define one purpose-bound service entry point for the recovery worker that accepts only the exact event subject and a bounded review reason.
3. Ensure event existence, ownership, current status and terminal/refunded conditions are validated inside the same authoritative transaction boundary as the review transition.
4. Preserve the existing semantic invariant: review promotion never grants access, creates a payment, changes a subscription or triggers a provider call.
5. Preserve Authorization Fence and existing payment/event lock ordering where applicable.
6. Make repeated identical review requests idempotent; conflicting or terminal state returns a typed non-success outcome without overwriting evidence.
7. Record operator/request identity through a bounded audit reference without storing raw Telegram update payloads or secrets.
8. Add focused source-level unit tests using existing test patterns, including duplicate, wrong subject, wrong owner, processed/refunded event, stale state, fence denial, rollback and audit failure.
9. Keep the existing Telegram command behavior compatible while making the business service callable independently of Telegram.
10. Write an implementation report and exact non-actions.

### Explicitly out of scope
- New recovery request table, request API, worker, queue or OpenAPI document.
- New PostgreSQL adapter or claims of PostgreSQL readiness.
- SQL/DDL, migration manifest, migration runner or grants.
- Neon/PostgreSQL/database connection or inspection.
- Role, credential, service or deployment creation.
- Payment settlement, entitlement grant, refund, cancellation or provider call.
- Changing payment flags, bot polling, production configuration, PR, merge or deployment.

### Acceptance criteria for this source-only slice
- No direct SQL is added to the Telegram handler or new recovery service.
- The service has a narrow typed input/output contract and fails closed.
- The service does not grant or extend entitlement under any path.
- Duplicate requests cannot produce duplicate review transitions or contradictory audit.
- Tests are authored and, if execution infrastructure is unavailable, clearly reported as not run. No passing status is claimed without execution.
- Existing user-facing payment flow and Telegram inbox receipt/settlement behavior are not changed.

## 5. Alternative owner choices

- **Choose G:** authorize the exact source-only scope in section 4 for payment inbox event review.
- **Choose another candidate:** identify A, B, C, D, E, F or H; a separate scope must be written because its evidence and safety invariants differ.
- **Choose none:** keep the recovery allow-list empty and continue non-implementation design/readiness work.

No default choice is assumed.

## 6. Gates that remain even if G is approved

Approving the source-only review boundary does not close:
- PostgreSQL 17 adapter implementation and integration testing;
- exact PG provider/project/branch/database/schema and disposable target;
- API-intake and worker role/permission design;
- recovery request schema and migration;
- private API authentication/key rotation/network policy;
- recovery worker deployment, monitoring, pause/kill and manual review runbook;
- legal/privacy retention decision;
- end-to-end request submission, worker execution and status reconciliation;
- production security/commercial readiness review.

The normal runtime's startup DDL/backfills and active legacy direct-SQL callers remain separate blockers to least-privilege PostgreSQL activation.

## 7. Owner decision record fields

The owner decision should record:
- selected candidate (G / A / B / C / D / E / F / H / NONE);
- whether only source code and focused tests are authorized;
- exact branch: `integration/final-diagnostic-polling-postgres-2026-12-21`;
- explicit exclusions above;
- whether test execution is authorized when CI quota becomes available (local execution remains unavailable in the current workflow);
- no implied approval for DB, Neon, DDL, roles, credentials, API/worker deployment or production use.

## 8. Current status

No request kind is approved or enabled. G409 recommends G as the lowest-risk first source-only candidate but does not select it on the owner's behalf.

No application code, tests, SQL/DDL, database/Neon inspection, role/grant/credential, API, worker, queue, provider action, payment flag, runtime configuration, PR, merge or deployment was changed or performed.
