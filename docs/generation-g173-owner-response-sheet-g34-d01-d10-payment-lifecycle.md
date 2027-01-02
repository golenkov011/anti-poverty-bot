# G173 — owner response sheet: G34, D-01–D-10 and payment lifecycle

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: decision aid only. No owner decision is presumed and no implementation permission is granted.

## 1. How to use this sheet

For each item the owner may choose:
- APPROVE — accept the exact proposed direction in the source decision packet;
- REJECT — do not adopt the proposal; the affected workstream remains blocked until an alternative is designed;
- AMEND — state the exact change requested;
- DEFER — leave the item OPEN.

A general “continue” is not a decision on any item. Approval of a design decision is not permission for source changes, tests, schema/migrations, database operations, Telegram API calls, production, deployment, payments, merge or PR workflow changes.

## 2. Already approved — no response requested

| Item | Existing decision | Boundary |
|---|---|---|
| O150-01..08 | All eight ExternalOperation contract decisions approved unchanged | No adapter/schema/source/secret provisioning/production permission |
| G148 | Option A: one generic ExternalOperation mechanism, no separate payment journal | Architecture direction only |
| D-03 | Model C: user-scoped consent evidence + generation-scoped operation authorization | Does not approve retention, policy text, legal basis or implementation |
| A2 | Legacy financial snapshots isolated from new generation history; no heuristic generation mapping | No source profiling, real-data backfill or DB access |
| B3 | Minimal consent evidence events + separate minimal deletion receipt | No retention duration or schema permission |

## 3. G34 — five normative owner decisions

Source: `docs/generation-g34-lifecycle-state-machine-and-procedure-registry.md`, owner items section.

### G34-O1 — canonical aggregate state vocabulary

Proposal:
- requested, closing, external_pending, ledger_pending, cleanup_pending, needs_review, completed, failed_terminal;
- no transition to cleanup without verified deletion-ledger receipt for privacy_revoke.v1/account_delete.v1.

Recommendation: APPROVE as written, subject to consistency review against existing GenerationState/GenerationOperationStatus DTOs before source implementation.

If deferred/rejected: lifecycle adapters, workers and migration remain blocked; current legacy direct-delete handlers remain unchanged.

### G34-O2 — retry representation

Proposal:
- no aggregate failed_retryable state;
- safe retry belongs to exact step state retryable_failure + retry_after, with proof that side effect did not occur or is safely idempotent.

Recommendation: APPROVE as written.

If deferred/rejected: operation state model and recovery worker remain blocked. Never auto-retry a non-idempotent Telegram effect.

### G34-O3 — immutable procedure graphs and skip semantics

Proposal:
- approve exact privacy_revoke.v1 and account_delete.v1 step graphs;
- dependencies, required/conditional steps and explicit skip reason codes;
- conditional absence is not an implicit skip.

Recommendation: APPROVE the two graphs in G34 sections 6–7 as the baseline, with the account_delete Telegram cancellation step routed through the canonical ExternalOperation mechanism under G170; no independent lifecycle Telegram dispatcher.

If amended: specify exact step additions/removals/order and skip codes. Do not silently reinterpret an existing procedure version.

If deferred/rejected: no lifecycle worker or handler integration.

### G34-O4 — notification worker boundary

Proposal: decide whether notification outbox worker is inside lifecycle implementation or a separate operational worker with its own recovery SLO.

Recommendation: APPROVE a separate operational worker. Lifecycle completion atomically writes notification intent; delivery state/retry is independent and can never rerun cancellation, ledger append or cleanup.

If deferred/rejected: lifecycle completion may write intent only; no notification worker is implemented.

### G34-O5 — ambiguous legacy APPLIED records

Proposal: ambiguous legacy APPLIED defaults to quarantine/review, never guessed mapping.

Recommendation: APPROVE as written.

If deferred/rejected: no APPLIED migration/backfill or automatic resume; records remain isolated pending explicit evidence.

## 4. D-01–D-10 — owner choices

The full descriptions and consequences remain in G71. This sheet condenses the decisions and must be read with the source packet before approval.

| ID | Owner choice required | Recommended direction | If deferred |
|---|---|---|---|
| D-01 | External deletion ledger provider, region and independent failure domain | Select only after comparing region, durability, idempotent API, recovery, residency and cost; do not create a service yet | Deletion-ledger adapter and account deletion remain blocked |
| D-02 | HMAC/integrity key custody, rotation and recovery | Dedicated secret manager, explicit key versions, historical verification window, rotation/recovery/compromise runbook | Persistent HMAC aliases and integrity receipts remain blocked |
| D-03 | Consent evidence lifecycle | Already approved model C; retain user-scoped evidence and generation-scoped authorization | Do not reopen model choice; retention/legal details remain open |
| D-04 | Payment evidence, unknown checkout/refund/recurring charges and entitlement source | Exact provider evidence; unknown remains UNKNOWN; no blind retry; entitlement only from exact confirmed payment/chain | Payment schema integration, account-delete payment step and commercial acceptance remain blocked |
| D-05 | AI in-flight cost/timeout/revoke | Unknown after provider dispatch; reserve cost until reconciliation; never deliver result after revoke/close | Paid AI lifecycle remains blocked |
| D-06 | Reminder send timeout/revoke during send | Durable occurrence identity, dispatch fence, unknown outcome reconciliation, no blind resend | Commercial reminder rollout remains blocked |
| D-07 | Legacy mapping/quarantine | A2 already approves quarantine by default; map only with explicit verified evidence | No real-data backfill; existing legacy data remains isolated |
| D-08 | Exact test DB identity and permissions | Confirm named disposable target, region/branch, data emptiness, limited roles, allowed operations and recovery | No DB/schema/runtime tests |
| D-09 | Backup/restore owner and deletion-ledger replay | Restore DB → replay deletion tombstones → verify postconditions → only then start workers | No production restore runbook or restore rehearsal |
| D-10 | Operator, tax, consumer and legal model | Obtain qualified legal/tax review and document seller/operator, jurisdiction, notices, refunds, support and tax obligations | No production payment acceptance or final legal texts |

Note: D-01, D-04, D-09 and D-10 are formal G71 payment/account-deletion dependencies. D-02 is an additional technical dependency for the approved versioned HMAC alias contract. D-08 gates database testing. D-05/D-06 gate their respective AI/reminder workstreams rather than the first payment adapter design.

## 5. O-113 legal/retention decisions

O-113-01..10 remain pending and require qualified legal review:
1. purpose for each R1–R6 data category;
2. necessity and subject linkage of every field;
3. retention trigger per category;
4. retention duration;
5. deletion/anonymization/unlink method;
6. backup/provider-copy treatment;
7. minimal deletion receipt fields or no long-term receipt;
8. legacy archive access roles;
9. user-facing disclosure for new history and legacy archive;
10. privacy notice and consent wording.

Recommendation: do not approve invented durations in this sheet. Obtain written legal review and complete the G113 field-by-field matrix first.

If deferred: no final retention schema, purge scheduler, deletion receipt retention policy, privacy notice publication or account-delete cleanup implementation.

## 6. Telegram Bot API evidence questions

These are technical evidence gates, not owner preferences that can be guessed.

- Cancellation chain reference: authoritative Bot API evidence or separately approved test-account validation is required to settle which exact payment identifier editUserStarSubscription accepts after recurring renewals.
- Refund evidence: decide whether a durable exact successful refundStarPayment response is sufficient to finalize, how RefundedPayment updates corroborate/conflict, and what happens after timeout.
- History absence: getStarTransactions pagination lacks documented total count/snapshot completeness in the reviewed Bot API contract; absence from history must not be used alone to prove no refund and trigger retry.

Recommendation: keep ambiguous outcomes UNKNOWN/NEEDS_REVIEW; no automatic retry from incomplete history.

## 7. Exact implementation permission will be requested separately

After the above decisions:
- P1-A1 durable invocation attempt model — exact source/schema scope approval;
- P1-A2 Telegram gateway — exact source scope approval;
- P1-A3 RefundedPayment ingress handler — separate source scope approval;
- P1-A4 refund inbox schema/repository — separate migration/source scope approval;
- P1-A5 verifier/proof issuer — exact source scope approval;
- P1-A6 SQLite/PostgreSQL adapters and TransactionManager — separate source and migration scope approval;
- P1-A7..A9 cancellation/account-delete/refund orchestration — exact source scope approval;
- P1-A10 tests — test authoring and test execution each separately approved;
- P1-A11 Telegram test-account calls — separate explicit permission;
- P1-A12 production migration/deployment/payment enablement — separate explicit permission.

No item above is authorized by G173.

## 8. Current readiness and next safe work

P0 isolated contract tests previously passed 64/64 in the authorized seven-file run. That result does not verify concrete adapters, schema, lifecycle or provider integration.

Safe work still available:
- continue static review of current product/consent/AI/reminder callers against G34 close fences;
- refine field-level O-113 inventory and exact access/read/write paths;
- refine cross-context lock order from all current repositories;
- continue source-free Telegram semantic review.

No source/test/schema/DB/Telegram/compile/Actions/production/deployment/merge/PR changes are authorized by this sheet.

Production/payment readiness: NOT ESTABLISHED.
