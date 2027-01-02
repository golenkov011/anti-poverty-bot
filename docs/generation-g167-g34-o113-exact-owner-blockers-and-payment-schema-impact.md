# G167 — G34/O-113 exact owner blockers and payment-schema impact

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only decision extraction and impact mapping; no implementation authorized.

## 1. Sources inspected

Exact branch documents:
- `docs/generation-g34-lifecycle-state-machine-and-procedure-registry.md`
- `docs/generation-g113-retention-legal-review-and-owner-signoff-worksheet.md`
- `docs/generation-g111-legacy-snapshot-and-consent-evidence-retention-decision-packet.md`
- G158 persistent adapter/schema specification
- G165 RefundedPayment inbox/evidence ingress gap

This packet extracts the open owner questions from G34 and O-113. It does not silently resolve them or provide legal advice.

## 2. Decisions already approved and retained

- A2: isolate legacy financial snapshots from the new generation-scoped history path; do not infer generation ownership from user_id or timestamps.
- B3: minimal consent accept/revoke evidence events plus a separate minimal deletion receipt, subject to approved retention/deletion rules.
- D-03 model C: user/account-scoped consent evidence and generation-scoped operation authorization.
- O150-01..08: all eight ExternalOperation contract decisions approved unchanged.
- G148 Option A: one generic ExternalOperation mechanism, not a separate payment journal.

A2/B3 and D-03 do not approve any retention duration, legal basis, archive implementation, consent schema, deletion receipt schema or source/DB change.

## 3. G34 — five exact owner review decisions

G34 is titled “lifecycle aggregate state machine and versioned procedure registry”. It remains a normative design proposal for owner review. The following five decisions are explicitly listed in its section 10.

| ID | Exact decision area | G34 proposal | Implementation consequence while pending |
|---|---|---|---|
| G34-O1 | Canonical aggregate state vocabulary | coordinator vocabulary: requested, closing, external_pending, ledger_pending, cleanup_pending, needs_review, completed, failed_terminal; no-ledger shortcut forbidden for privacy_revoke/account_delete v1 | Do not implement lifecycle aggregate enum/transition adapter or migrate legacy statuses |
| G34-O2 | Retry representation | remove failed_retryable from aggregate; safe retry belongs to exact step state retryable_failure + retry_after | Do not implement lifecycle retry semantics or map legacy retry states by guess |
| G34-O3 | Procedure graphs and skip semantics | approve privacy_revoke.v1 and account_delete.v1 exact step graphs, dependencies, required/conditional steps and skip reason codes | Do not implement lifecycle procedure registry/worker |
| G34-O4 | Notification worker boundary | decide whether notification outbox worker is inside lifecycle implementation or a separate operational worker with its own recovery SLO | Do not couple lifecycle completion to an unapproved notification delivery/recovery model |
| G34-O5 | Legacy APPLIED treatment | ambiguous legacy APPLIED records default to quarantine/review, never guessed mapping | No automatic status migration or backfill for APPLIED |

Additional G34 constraints that must be preserved if approved:
- operation aggregate state and step state are distinct;
- every aggregate transition is CAS on operation_id + expected state + row_version, committed with audit and related step/outbox changes;
- requested means the generation close fence is already durable in the same commit as operation creation;
- privacy_revoke.v1 and account_delete.v1 require a verified deletion-ledger receipt before cleanup;
- procedure definitions are immutable once used; recovery uses the stored procedure_version;
- expired non-idempotent external step becomes UNKNOWN and is never blindly retried;
- conditional step absence is not a skip reason; explicit verified skip outcome is required;
- cleanup batch and checkpoint commit atomically;
- notification delivery is outside lifecycle completion; only intent is inserted atomically with CLOSED/COMPLETED.

G34 additionally states that D-01–D-10 owner decisions are dependencies for corresponding lifecycle implementation parts. G167 does not reconstruct their individual wording because their exact decision packets have not been included in this extraction. They remain open until each exact packet is checked.

## 4. O-113 — ten exact owner decisions

G113 section 7 records all ten as PENDING:

| ID | Exact owner decision | Payment/ExternalOperation impact |
|---|---|---|
| O-113-01 | Approve exact purposes for data categories R1–R6 | Purpose must be explicit for payment inbox, operation records, evidence and audit fields |
| O-113-02 | Approve necessity of each field and subject linkage | Determines which identifiers/links may exist in refund inbox, operation aliases, audit and workflow correlation |
| O-113-03 | Approve retention trigger for each category | Determines when payment evidence, operation/audit data and receipts become eligible for deletion/unlink |
| O-113-04 | Approve retention duration based on legal review | Blocks final retention DDL, purge scheduler and deletion automation |
| O-113-05 | Approve deletion/anonymization/unlink method | Blocks exact schema relations, key lifecycle, account-delete behavior and alias/evidence cleanup |
| O-113-06 | Approve backup/provider-copy treatment | Blocks claims about full erasure and restore/tombstone/replay behavior |
| O-113-07 | Approve minimal deletion receipt fields or decide against long-term retention | Blocks final deletion receipt/audit design and subject-link retention |
| O-113-08 | Approve legacy archive access roles and prohibit ordinary runtime access | Applies to A2 legacy archive; does not itself authorize archive creation |
| O-113-09 | Approve UX disclosure about new history and legacy archive | Blocks final user-facing explanation of A2/clean-start behavior |
| O-113-10 | Approve privacy notice and consent wording after legal review | Blocks publication/finalization of legal-facing text |

G113 explicitly requires qualified legal review before filling O-113. It asks for written conclusions about applicable requirements, each data category, retention triggers/durations or other justified basis, deletion receipt composition, and backup/provider-copy constraints.

No O-113 duration or legal basis is approved. Append-only does not mean indefinite retention.

## 5. R1–R6 categories from G113

| Category | Description | Payment architecture relation |
|---|---|---|
| R1 | Legacy financial snapshots | Separate from payment operation history; A2 quarantine/archive policy |
| R2 | Consent accepted/revoked evidence events | Authorization evidence; do not put financial answers or payment payloads into it |
| R3 | Current consent projection | Current read authorization; projection lifecycle follows source evidence policy |
| R4 | Minimal deletion receipt | Distinct from G34 lifecycle receipt and ExternalOperation audit |
| R5 | Deletion workflow operational records | G34 operation/step/audit records; can retain subject/generation links |
| R6 | Backups and provider copies | Includes copies of any payment/evidence records; primary DB deletion alone is not proof of backup erasure |

G113 requires a per-field record of purpose, necessity, subject linkage, source, access roles, read/write path, trigger, duration, deletion method, backup treatment and audit evidence before final schema inclusion.

## 6. Direct impact on G158/G165 payment design

### 6.1 ExternalOperation core tables

G158 proposes:
- external_operations;
- external_operation_identity_aliases;
- external_operation_audit_events;
- optional external_operation_notifications;
- migration/readiness metadata.

The approved O150-08 principle allows append-only audit only during an approved retention window. O-113-01..07 must determine whether and how the operation, alias, audit and workflow correlation fields remain linked to a person and how they are eventually deleted/unlinked. Do not implement an indefinite audit assumption.

### 6.2 RefundedPayment inbox

G165 proposes a separate typed refund inbox because successful_payment and refunded_payment have different directions and lifecycle meaning.

Before final schema:
- define purpose and necessity for raw charge reference, user_id, payload, currency, amount, provider charge ID and timestamps;
- decide access roles and whether raw charge references are retained or transformed after matching;
- define retention trigger/duration and deletion/unlink behavior;
- define backup/provider copy handling;
- ensure the generic operation fingerprint/audit contains only pseudonymous hashes, not raw charge identifiers or full event payloads.

### 6.3 G34 vs payment ExternalOperation

G34 is specifically a generation lifecycle proposal for privacy_revoke/account_delete procedures. ExternalOperation is the generic external-effect mechanism approved in G148. They must not be collapsed into one aggregate state machine.

For account_delete, G34 proposes an exact Telegram subscription cancellation step followed by deletion-ledger append/verification and cleanup. If that cancellation is eventually routed through ExternalOperation, the two systems need a documented correlation and ownership contract:
- G34 remains authoritative for generation-close aggregate/step progression;
- ExternalOperation remains authoritative for the exact provider effect attempt, lease/fence, provider evidence and audit;
- G34 step references the exact ExternalOperation identity/result;
- neither system independently repeats the Telegram cancellation;
- local subscription sync and ExternalOperation finalization follow the shared transaction contract where feasible;
- G34 ledger/cleanup cannot advance on an UNKNOWN provider effect.

This is an integration requirement for a future approved design, not an implemented behavior.

### 6.4 Notification boundary

G34 says lifecycle completion notification uses generation_notification_outbox. It explicitly says the generic external_operation_notifications table is not a substitute and currently has no delivery worker contract. G34-O4 must be resolved before implementing lifecycle notification workers. Payment operation notices must not accidentally trigger lifecycle cleanup or alter operation aggregate state.

## 7. Owner decision order recommended

The order below minimizes rework and avoids asking the owner to approve choices before their legal/technical consequences are known.

1. Obtain qualified legal review using G113 section 6 and the actual operator/provider configuration.
2. Resolve O-113-01..10 in writing, with exact field/category mappings and no invented duration.
3. Resolve G34-O1..O5, preserving the G34 invariants and explicitly deciding D-01..D-10 from their source packets.
4. Produce a combined lifecycle/payment integration contract for account deletion cancellation, operation evidence references, transaction ownership and notification boundary.
5. Only then finalize schema and migration packets affected by retention/deletion.
6. Obtain separate implementation approvals for source, schema/migration creation, migration execution, tests and runtime/production actions.

A legal review and owner decisions may be prepared in parallel with non-invasive provider semantic research; they do not authorize source or database changes.

## 8. Exact blockers for implementation

The following remain blocked:
- final audit/evidence/alias retention schema and cleanup behavior;
- dedicated RefundedPayment inbox schema and purge/unlink policy;
- account-delete integration between G34 lifecycle procedure and ExternalOperation;
- lifecycle state/procedure registry, migration and worker;
- deletion receipt and notification worker behavior;
- any production migration or deployment.

The following can continue as documentation/static review:
- inspect exact D-01..D-10 decision packets and map their approved/pending scope;
- refine a non-binding interface contract between G34 step records and ExternalOperation;
- refine Telegram provider evidence policies without live calls;
- map exact existing deletion/account-delete callsites to the proposed G34 graph.

## 9. Explicit non-actions

No source or test files changed. No DDL/migration was created or run. No DB/Neon/Infrlo inspection or mutation occurred. No Telegram API call, compile, GitHub Actions run, deployment, merge or PR workflow change occurred. Production remains untouched.

Current payment and production readiness: NOT ESTABLISHED.
