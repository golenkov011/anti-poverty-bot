# G407 — Administrative recovery command and evidence inventory

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 087c333615c2a2d3a6f398d935ac73dea8319af4
Status: SOURCE-DERIVED INVENTORY AND PROPOSED CLASSIFICATION — NOT AN APPROVED REQUEST-KIND ALLOW-LIST; NOT AUTHORIZED FOR IMPLEMENTATION.

## 1. Purpose and scope

G407 maps the administrative/recovery command surface found in the active branch to:
- the command's actual behavior;
- whether it reads or mutates durable business state;
- the exact evidence needed before any consequential action;
- the existing typed capability or service boundary, where one is visible;
- legacy direct-storage/SQL dependencies and PostgreSQL readiness gaps;
- whether the command is suitable for the first recovery API allow-list.

The inventory is based on the active-branch source snapshot of `commercial.py`, `commercial_storage.py`, `bot.py`, and the prior G399-B/G399-C/G400/G404/G405/G406 architecture records. It is not a runtime observation and does not prove that any command is operational in production.

G407 does not change application behavior. It does not choose final request-kind values, create API routes, create a queue, author schema/DDL, access Neon/PostgreSQL, change roles or credentials, execute provider actions, or deploy a worker.

## 2. Source snapshot and authority

Active branch:
`integration/final-diagnostic-polling-postgres-2026-12-21`

Parent commit:
`087c333615c2a2d3a6f398d935ac73dea8319af4`

Source blob identities fetched from that branch:
- `commercial.py`: `818bf7c2d5bb434e8432f79e1f141365acb7f225`
- `commercial_storage.py`: `f9f7f9beb98b76ed14f79e21e860bc6cefec0dff`
- `bot.py`: `e962e46227b377bfe9b0511751ac7d0f7d8f497b`

Prior design records used as context:
- G399-B — payment and ExternalOperation adapter mapping;
- G399-C — active callers, legacy SQL and worker reachability;
- G400 — runtime/migration/admin/worker boundary architecture proposal;
- G404 and G404-A — isolated recovery service decision;
- G405 and G405-A — durable request persistence and lifecycle decisions;
- G406 — recovery API, request and worker security contract.

The command handlers repeatedly enforce the configured `ADMIN_TELEGRAM_ID` in the Telegram process. This is the current application-level operator gate; it is not the independent bot-to-recovery-service authentication required by G406. The exact allow-list source and service authentication protocol remain separate design gates.

## 3. Classification rules

- **READ_ONLY**: command displays a queue, ledger or report and must not create a recovery request. It may later need a separately designed read-only query surface.
- **PREPARE**: command validates a target and records a short-lived confirmation or review intent. It is not proof that the external or financial action completed.
- **MUTATE**: command changes durable business state, performs reconciliation, or can invoke a provider. It needs an explicit closed request kind, authoritative evidence, typed capability and audit contract before it can be exposed through the recovery worker.
- **NO_EFFECT / REJECT**: command explicitly refuses an unsafe manual assertion or does not perform the requested reconciliation. It must not be represented as a successful recovery action.
- **USER_FLOW**: user-facing command, not an administrative recovery command; it remains outside this inventory's recovery allow-list.

“First allow-list” means a narrow initial set that can be safely supported by the isolated recovery API and worker after separately approved implementation. It does not mean “first commands to migrate” or “commands that currently work”.

## 4. Complete administrative command inventory

| Command | Current behavior | Classification | Candidate request kind (not approved) | First allow-list |
|---|---|---|---|---|
| `/ops_status` | Read-only summary of operational queues | READ_ONLY | None | Exclude; separate read-only query design |
| `/ops_external_pending` | Lists unresolved ExternalOperations; explicitly does not call providers or change state | READ_ONLY | None | Exclude; separate read-only query design |
| `/ai_requests_pending` | Lists AI requests awaiting provider reconciliation | READ_ONLY | None | Exclude; separate read-only query design |
| `/payment_reconcile` | Scans Telegram Stars history and reports paid invoices missing locally; does not activate access | READ_ONLY | None | Exclude; separate read-only query design |
| `/payment_review` | Lists Telegram-confirmed payments requiring manual review | READ_ONLY | None | Exclude; separate read-only query design |
| `/payment_recovery_pending` | Lists pending/interrupted payment recovery confirmations | READ_ONLY | None | Exclude; separate read-only query design |
| `/payment_events` | Lists durable Telegram payment inbox events | READ_ONLY | None | Exclude; separate read-only query design |
| `/subscription_chains` | Displays local Telegram subscription-chain ledger | READ_ONLY | None | Exclude; separate read-only query design |
| `/subscription_audit` | Reports users with multiple distinct paid invoice payloads | READ_ONLY | None | Exclude; separate read-only query design |
| `/chain_cancel_pending` | Lists cancellation confirmations requiring operator review | READ_ONLY | None | Exclude; separate read-only query design |
| `/cancel_chain` | Selects one exact chain, checks local auto-renew state and prepares a separate confirmation | PREPARE | `SUBSCRIPTION_CHAIN_CANCEL_AUTO_RENEW` | Block pending request/confirmation contract and PG capability parity |
| `/confirm_cancel_chain` | Claims the exact admin confirmation and calls the shared cancellation service | MUTATE | `SUBSCRIPTION_CHAIN_CANCEL_AUTO_RENEW` | Block pending typed recovery capability, causal evidence and worker integration |
| `/refund` | Validates payment/Telegram evidence and can invoke Telegram Stars refund; includes orphan-payment handling | MUTATE | `PAYMENT_REFUND` | Block pending unified refund-path audit, orphan handling contract and PG adapter parity |
| `/ai_request_review` | Prepares a short-lived review for one pending AI provider request | PREPARE | `AI_USAGE_RECONCILIATION` | Block pending typed capability and evidence schema |
| `/confirm_ai_request` | Claims review and records provider-confirmed settled/failed usage and cost values | MUTATE | `AI_USAGE_RECONCILIATION` | Block pending typed capability, provider evidence proof and audit contract |
| `/payment_recover` | Validates an exact first recurring payment and prepares recovery confirmation | PREPARE | `FIRST_RECURRING_PAYMENT_RECOVERY` | Block pending PG capability and proof contract |
| `/confirm_payment_recover` | Claims confirmation and restores only the exact still-valid first recurring payment | MUTATE | `FIRST_RECURRING_PAYMENT_RECOVERY` | Block pending typed capability, exact evidence and entitlement transaction parity |
| `/payment_event_review` | Promotes one durable inbox event into manual review; handler explicitly says it never grants access | MUTATE | `PAYMENT_EVENT_ESCALATE_REVIEW` | Block pending typed review capability and audit contract |
| `/payment_event_reconcile` | Marks an inbox event processed only after verifying the exact existing payment and subscription entitlement; does not issue new access | MUTATE | `PAYMENT_EVENT_MARK_PROCESSED_AFTER_ENTITLEMENT_PROOF` | Block pending typed capability and PostgreSQL transaction proof |
| `/payment_renewal_recover` | Prepares review of one exact, confirmed recurring renewal | PREPARE | `RECURRING_RENEWAL_RECOVERY` | Block pending PG capability and proof contract |
| `/confirm_payment_renewal_recover` | Applies one verified renewal without changing the original subscription-chain ID | MUTATE | `RECURRING_RENEWAL_RECOVERY` | Block pending typed capability, entitlement transaction parity and audit proof |
| `/reconcile_chain_cancel` | Rejects manual assertions; waits for a durable Telegram canceled-update verifier | NO_EFFECT / REJECT | None | Exclude; manual assertion must remain rejected |

The candidate request-kind labels above are descriptive placeholders only. They are not enum values approved for code, API, database or deployment.

## 5. Action families, required evidence and current boundaries

### 5.1 Subscription-chain cancellation

Commands:
- `/cancel_chain ORIGINAL_CHARGE_ID`
- `/confirm_cancel_chain ORIGINAL_CHARGE_ID`
- read-only queue: `/chain_cancel_pending`
- rejected manual assertion: `/reconcile_chain_cancel`

Required positive evidence and preconditions:
- exact original Telegram charge ID resolves to one local subscription chain;
- chain ownership resolves to the intended Telegram user;
- local auto-renew state is enabled before preparation;
- exact, unexpired, unused confirmation belongs to the authenticated administrator;
- current chain and authorization state are re-read before dispatch;
- existing cancellation workflow and ExternalOperation identity/fencing rules are reused;
- the provider result is classified as confirmed success, definitive no-effect or ambiguous;
- a Telegram `BotSubscriptionUpdated(state="canceled")` event without causal proof that our request caused it is not enough to claim our cancellation succeeded; it remains NEEDS_REVIEW under the approved prior rule.

Existing boundary:
- the confirmation helpers and chain lookup are storage-backed;
- the confirm handler calls a shared cancellation service, rather than treating the text command itself as proof;
- G399-B/G399-C identified legacy direct-storage paths in the surrounding cancellation/recovery surface;
- PostgreSQL adapter/caller parity and the isolated worker boundary are not complete.

Recommendation:
- Keep preparation and execution as two explicit stages, but do not carry the old Telegram confirmation row as the new recovery request itself without a separately designed mapping.
- A future request must identify the exact chain and immutable action intent; worker must re-read the chain and use the established cancellation workflow.
- No manual “canceled” assertion may be accepted as evidence.

### 5.2 Telegram Stars refund

Command:
- `/refund TELEGRAM_USER_ID TELEGRAM_CHARGE_ID`

Required positive evidence and preconditions:
- exact charge ID resolves to the intended user and payment;
- if the local payment is absent, Telegram Stars history must produce one exact matching invoice/payment before any orphan record can be created;
- provider history is scanned for positive refund evidence when reconciling an uncertain result;
- absence from provider history is not proof that a refund did not happen;
- exact provider result must be reconciled through the approved refund/ExternalOperation rules;
- entitlement revocation must happen only through the established refund capability's confirmed outcome and must not be triggered by an unmatched chain.

Existing boundary:
- the handler has an orphan-payment path that calls `record_orphan_star_payment_for_refund` before proceeding;
- the refund flow includes Telegram provider calls and `reconcile_confirmed_payment_refund`;
- the approved unified refund design uses `PaymentRefundCapability` and ExternalOperation semantics, but PostgreSQL adapter readiness remains a separate blocker;
- G399-B identified other direct payment/refund/recovery storage paths that must be reconciled before least-privilege claims.

Recommendation:
- Do not expose `/refund` as a first-wave generic worker action until the exact handler-to-capability path, orphan-payment adoption rules, evidence contract and PostgreSQL implementation are audited end-to-end.
- Never let the request record become a second payment ledger or create an artificial ExternalOperation to adopt legacy unresolved work.

### 5.3 AI usage reconciliation

Commands:
- `/ai_requests_pending` (read-only)
- `/ai_request_review REQUEST_ID` (prepare)
- `/confirm_ai_request REQUEST_ID settled INPUT_TOKENS OUTPUT_TOKENS COST_KOPECKS`
- `/confirm_ai_request REQUEST_ID failed`

Required positive evidence:
- exact AI request ID and user/period;
- provider-side evidence for the exact request;
- for settled: provider-confirmed input tokens, output tokens and actual cost;
- for failed: positive provider evidence that the request failed without a billable settled result;
- existing reservation/usage state and any previous reconciliation must be re-read;
- duplicate or stale confirmation must not settle or release a reservation twice.

Existing boundary:
- handler uses `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation` and `reconcile_ai_request`;
- the current design record G399-C identifies active admin recovery/reconciliation direct-SQL paths;
- a complete PostgreSQL USER_DATA/payment adapter set is not present.

Recommendation:
- Keep this out of the first allow-list until a purpose-bound AI reconciliation capability exists and the evidence is represented by a bounded, auditable provider reference rather than operator-entered numbers alone.
- Operator-supplied values are claims to validate, not authoritative provider evidence.

### 5.4 First recurring payment recovery

Commands:
- `/payment_recovery_pending` (read-only)
- `/payment_recover TELEGRAM_CHARGE_ID` (prepare)
- `/confirm_payment_recover TELEGRAM_CHARGE_ID enabled|disabled`

Required positive evidence:
- exact Telegram charge ID;
- exact Telegram payment event and matching user, invoice payload and amount;
- when the local payment row is missing, a complete Telegram Stars history scan with one exact match;
- first recurring payment status, not a later renewal;
- exact confirmation is pending, unexpired, unused and owned by the authenticated administrator;
- actual auto-renew state is checked against Telegram rather than inferred from the command argument;
- final payment, subscription, entitlement and audit writes must be atomic and idempotent.

Existing boundary:
- handler calls `get_payment_by_charge_id`, `get_telegram_payment_event`, `prepare_payment_recovery_confirmation`, `claim_payment_recovery_confirmation` and recovery helpers;
- G399-B/G399-C classify the surrounding payment-recovery/admin paths as legacy direct-storage SQL rather than a completed isolated recovery capability;
- PostgreSQL parity for these methods is not established.

Recommendation:
- Exclude until a typed first-payment recovery capability, exact proof contract and atomic PostgreSQL transaction are implemented and tested.

### 5.5 Recurring renewal recovery

Commands:
- `/payment_renewal_recover TELEGRAM_CHARGE_ID` (prepare)
- `/confirm_payment_renewal_recover TELEGRAM_CHARGE_ID enabled|disabled`

Required positive evidence:
- exact confirmed recurring renewal charge;
- exact user and existing subscription chain;
- renewal metadata and expiry must match Telegram's authoritative event;
- current auto-renew state is verified;
- recovery must preserve the original chain ID and must not turn a renewal into a new chain;
- confirmation is exact, pending, unexpired and single-use.

Existing boundary:
- handler calls `prepare_payment_renewal_recovery_confirmation`, `claim_payment_recovery_confirmation` and `recover_confirmed_renewal_payment`;
- this remains an administrative recovery/storage path whose PostgreSQL capability parity has not been demonstrated.

Recommendation:
- Exclude until the renewal-specific capability and its exact Telegram evidence contract are independently specified and tested. Do not merge this request kind with first-payment recovery merely because both affect subscription access.

### 5.6 Payment-event inbox review and reconciliation

Commands:
- `/payment_events` (read-only)
- `/payment_event_review TELEGRAM_CHARGE_ID`
- `/payment_event_reconcile TELEGRAM_CHARGE_ID`

Distinct semantics:
- **Review** promotes a stored inbox event into a review state and must never grant access.
- **Reconcile as processed** is permitted only when the exact paid payment and already-existing subscription entitlement match; it marks the inbox event processed and does not issue new access.

Required evidence:
- exact inbox event and charge ID;
- matching user, payment amount/currency and payment identity;
- for processed reconciliation, exact existing payment status and existing subscription period/chain evidence;
- if the payment was refunded or entitlement does not match, do not mark processed as if successful;
- no new entitlement may be created by the “already processed” reconciliation action.

Existing boundary:
- `payment_event_review` calls `review_telegram_payment_event`;
- `payment_event_reconcile` calls `reconcile_payment_event_as_processed`;
- G399-B/G399-C classify payment-event and admin review/reconciliation storage paths as legacy direct-SQL candidates;
- these commands do not yet have a demonstrated dedicated PostgreSQL recovery capability.

Recommendation:
- Keep the two actions as separate request kinds if they are ever approved. Their state transitions and proof requirements are not interchangeable.
- Both remain outside the first allow-list until their own typed capability and transaction tests exist.

## 6. Read-only command surface is not the recovery API

The ten READ_ONLY commands in section 4 are useful for operator visibility, but they do not represent accepted recovery intents and must not be submitted as worker commands.

G406's `GET /internal/v1/recovery-requests/{requestId}` is a narrow status lookup for a known request ID. It is not a replacement for operational dashboards, payment queues or subscription reports.

A later read-only admin query surface must have:
- its own authenticated read permission;
- bounded result size and pagination;
- strict field minimization (no unnecessary financial narratives or raw provider payloads);
- read-only database privileges and no mutation path;
- audit/monitoring appropriate to access to financial and personal data.

This is a separate interface and permission design, not an additional recovery request kind.

## 7. Existing capability and legacy SQL boundary

The prior G399-B/G399-C mapping and the active source snapshot show that typed capabilities and legacy direct-storage helpers coexist. The following distinctions must be preserved:

1. **ExternalOperation is not the recovery request queue.** G399-B found that the SQLite ExternalOperation adapter does not implement the notification writer/claim/ack methods even though G395 includes `external_operation_notifications`. Do not reuse that table as the G405 request store.
2. **Existing ExternalOperation workflows remain authoritative for external side effects.** A recovery request records operator intent and its lifecycle; it must not duplicate payment facts or create a second ExternalOperation for the same real-world effect.
3. **Typed capability availability is method-specific.** A typed payment/refund/cancellation capability in one user or service path does not prove that the corresponding admin command has migrated to it.
4. **Legacy direct SQL remains active.** G399-C found a large `commercial_storage.py` surface and active admin/payment/event/recovery callers that still use direct storage helpers. The PostgreSQL USER_DATA adapters and a complete admin recovery capability set are not ready.
5. **The ordinary bot and recovery worker must have separate DB identities.** G404-A approved the isolated recovery service. A Telegram admin check in the ordinary bot does not create database-role isolation.
6. **No recovery handler may bypass the authorization fence, operation ownership, expected version, idempotency, or evidence checks.**
7. **Ambiguous provider results stay UNKNOWN/NEEDS_REVIEW.** No automatic replay, no fabricated CLAIMED/RUNNING adoption, and no inference of NO_EFFECT from missing history.

Before any command is migrated, its exact call graph must be traced from router handler through service/helper to SQL adapter and back, including every fallback and exception path. This inventory is not a substitute for that implementation-level call-graph review.

## 8. Proposed closed action taxonomy for owner review

The following is a proposal for a future decision packet, not an approved enum:

| Proposed family | Possible separate actions | Reason they must remain distinct |
|---|---|---|
| Subscription cancellation | cancel auto-renew for one exact chain | External provider side effect and cancellation causal-evidence rules |
| Refund | refund one exact Telegram Stars charge | Financial side effect, refund evidence and entitlement revocation |
| AI usage reconciliation | settle exact provider usage; confirm definite failure | Reservation, quota and cost accounting |
| First recurring payment recovery | restore one exact first recurring payment | First-payment proof and entitlement creation |
| Recurring renewal recovery | reconcile one exact recurring renewal | Renewal metadata and preservation of chain identity |
| Payment inbox review | promote one exact event to manual review | Review only; must not grant access |
| Payment inbox reconciliation | mark processed from exact existing entitlement proof | No new access; different proof and state transition |

No umbrella action such as `PAYMENT_RECOVERY` or `ADMIN_SQL` should be used. The request kind must identify one narrowly bounded business intent and its subject kind. Read-only commands and explicit no-op/reject commands do not belong in this taxonomy.

## 9. Recommended staged eligibility

### Stage 0 — no request kinds enabled

Current state:
- 22 commands inventoried;
- 10 read-only commands excluded from recovery submission;
- 11 mutating/preparation commands grouped into six business families;
- one command is a deliberate no-op/rejection;
- no action kind has completed the required end-to-end typed PostgreSQL capability and security proof.

Therefore the correct first implementation state is an empty recovery action allow-list. The API may eventually accept no executable request kinds until one complete vertical slice is independently approved and tested.

### Stage 1 — candidate selection only after further proof

Potentially easier to reason about does not mean automatically safe:
- a read-only command belongs to a separate read-only interface, not the recovery worker;
- a review-only mutation still requires an atomic typed capability and audit;
- a provider-side action requires the full ExternalOperation evidence/unknown-outcome protocol;
- entitlement-changing recovery requires proof of exact existing payment and subscription evidence plus atomic PostgreSQL writes.

The owner must approve each request kind separately after the exact implementation contract and test evidence are available.

## 10. Required tests before any request kind is enabled

Common:
- non-allow-listed Telegram actor is rejected;
- forged actor ID in command text or request body is ignored;
- service authentication failure is rejected independently of Telegram actor authorization;
- same request ID and same digest is idempotent;
- same request ID with a different digest conflicts;
- expired, malformed or unsupported request kind is rejected;
- concurrent submissions and worker claims cannot duplicate execution;
- stale worker lease/fencing token cannot finalize;
- audit failure cannot produce a success acknowledgement;
- ambiguous commit/provider outcomes never trigger automatic replay;
- ordinary bot DB identity cannot read or execute recovery operations.

Action-specific:
- cancellation: exact chain ownership, current auto-renew state, exact confirmation, causal Telegram canceled evidence and UNKNOWN handling;
- refund: exact user/charge match, orphan payment evidence, provider refund proof, no entitlement revocation on unmatched chain;
- AI reconciliation: exact provider request, settled/failed proof, nonnegative usage/cost, duplicate confirmation and reservation idempotency;
- first payment: full exact Stars history proof when local payment is absent, first-recurring metadata, correct entitlement and expiry;
- renewal: exact renewal metadata, original chain ID preserved, no accidental first-payment path;
- payment inbox review: review does not grant access;
- payment inbox processed reconciliation: exact existing entitlement required, no new entitlement created.

PostgreSQL 17 integration tests must additionally verify transaction isolation, row locking, affected-row checks, rollback, role denial and parity with SQLite behavior. Static source checks alone are insufficient.

## 11. Unresolved gates

1. Owner approval of exact request kinds and subject kinds; G407 intentionally does not choose them.
2. Exact per-action request payload and immutable digest canonicalization.
3. Exact proof references and how provider evidence is obtained, retained and reviewed.
4. Typed service/capability boundary for every mutating action.
5. Complete PostgreSQL adapter and transaction parity for each action.
6. Recovery API and worker authentication protocol, key rotation and private network policy.
7. Whether API intake and worker use separate PostgreSQL logins.
8. Exact PG17 target, database/schema namespace, roles, grants, disposable test target and backup/restore plan.
9. Migration/bootstrap and startup DDL/backfill separation (G382/G403).
10. Legal/privacy review for request/audit retention; UNKNOWN and NEEDS_REVIEW must not be subject to routine cleanup.
11. Operational runbook, pause/kill behavior, monitoring and manual review process.
12. Separate owner approval for source implementation, tests, SQL/DDL, database inspection/execution, service deployment and runtime activation.

## 12. Explicit non-actions

During G407:
- no application code or tests were changed or added;
- no OpenAPI or API implementation was created;
- no request-kind enum was approved or enabled;
- no SQL, DDL, migration or manifest was authored;
- no Neon/PostgreSQL/SQLite database was inspected or modified;
- no role, grant, credential, service or worker was created;
- no Telegram command, payment flag, runtime setting or provider action was changed;
- no PR, merge or deployment was performed.

## 13. Next safe step

Prepare G408 as an action-by-action typed capability and evidence contract for the seven proposed action variants, using the exact current call graph and preserving the distinction between review-only, entitlement reconciliation and external provider effects. G408 should remain design-only until the owner explicitly approves any source implementation boundary. No request kind is enabled by G407.
