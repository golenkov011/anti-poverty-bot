# G411-A — Owner approval record: H-SOURCE

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Decision packet: `docs/generation-g411-admin-payment-event-processed-reconciliation-decision-packet.md`
Decision: **H-SOURCE APPROVED**

## 1. Owner decision

The owner explicitly approved H-SOURCE for the administrative command:

`/payment_event_reconcile TELEGRAM_CHARGE_ID`

Approval authorizes only the source-code and focused-test scope described in G411 sections 7 and 8.

## 2. Approved implementation boundary

The implementation may:
- introduce a dedicated typed payment-settlement capability for marking one inbox event processed only after exact existing-paid-entitlement proof;
- use the existing caller-owned SQLite payment UoW;
- lock and check the same user's Authorization Fence before the payment scope;
- fail closed for blocked or missing fences;
- re-read the exact event owner and all payment, intent, review, subscription and chain evidence inside the transaction;
- atomically resolve a matching `needs_review` row and mark the inbox event processed;
- preserve idempotent outcomes and distinguish missing, conflicting and insufficient evidence;
- keep the existing Telegram administrator allow-list;
- add focused tests and a source-only implementation report.

## 3. Mandatory safety conditions

- Never create, update, extend, or restore a payment, payment intent, subscription, or subscription chain.
- Never call Telegram provider APIs from this action.
- Never mark an event processed without exact proof of the existing paid entitlement.
- A missing Authorization Fence is a hard failure; a blocked fence does not proceed.
- The initial event read may identify a candidate owner only. The capability must re-read and compare the actual owner under the fenced transaction.
- A failed write must roll back both inbox and review status changes.
- Unknown transaction outcome must not be reported as success.
- PostgreSQL remains fail-closed until a separately approved adapter and tests exist.

## 4. Explicit exclusions

This approval does NOT authorize:
- PostgreSQL adapter, PostgreSQL 17 DDL or migration;
- Neon, production or any live database connection/inspection/modification;
- new tables, columns, indexes, triggers, migration artifacts or schema runner;
- roles, grants, credentials, API, worker, queue or service deployment;
- payment flags, runtime configuration, refund, cancellation, entitlement activation;
- PR, merge, release or production deployment;
- adding this command to the G405 recovery API request-kind allow-list.

## 5. Implementation status at approval

Approval is recorded before final implementation verification. The subsequent G412 report must distinguish authored tests from executed tests and must list all non-actions. No claim of passing tests or production readiness is authorized by this decision.
