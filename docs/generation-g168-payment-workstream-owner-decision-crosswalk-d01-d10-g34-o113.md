# G168 — payment workstream owner-decision crosswalk: D-01–D-10, G34 and O-113

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: documentation-only crosswalk from exact owner decision packets; no implementation authorized.

## 1. Purpose

G168 narrows the owner-decision register to the payment and account-deletion workstream. It uses the exact D-01–D-10 wording from G71, the G34 owner-review section, and O-113 from G113. It distinguishes:
- formal blockers explicitly listed by G71 for “Payments/account deletion”;
- additional technical dependencies revealed by the approved ExternalOperation identity contract and G158 schema;
- already-approved decisions that must not be asked again;
- operational permissions that remain separate even after a decision is approved.

## 2. Current owner decision status

### Approved
- D-03: model C — user-scoped consent evidence plus generation-scoped operation authorization.
- A2: isolate legacy financial snapshots from the new generation history; no heuristic generation mapping.
- B3: minimal consent evidence events plus a separate minimal deletion receipt, subject to legal retention decisions.
- O150-01..08: approved unchanged.
- G148 Option A: one generic ExternalOperation mechanism, no separate payment journal.

### Still open
- D-01, D-02, D-04, D-05, D-06, D-07, D-08, D-09, D-10.
- G34 as a whole, including five explicit owner review decisions.
- O-113-01..10.
- Provider-specific Telegram Bot API semantic questions in G162/G166.

D-03 model C, A2/B3 and O150 decisions do not close G34 or O-113.

## 3. Formal G71 dependency for payments/account deletion

G71 section 4 explicitly lists the required decisions as:
- G34;
- D-01;
- D-04;
- D-09;
- D-10.

G71 states that separate Telegram evidence checks and explicit payment-action permission are still required. Approval of these owner decisions is not permission to call Telegram, accept payments, execute refunds, migrate production data or deploy.

## 4. Additional technical dependency crosswalk

The following dependencies are derived from the exact G71 decision descriptions and G158/G165 contracts. They supplement, but do not rewrite, the formal G71 dependency list.

| Decision | Exact subject from G71 | Payment implementation impact | Status |
|---|---|---|---|
| D-01 | Provider, region and independent failure domain for deletion ledger | Account deletion cannot safely depend on a same-database substitute for the external deletion ledger; exact provider/region must be verified before adapter choice | OPEN |
| D-02 | HMAC/integrity key storage, rotation and recovery | Approved O150-01 aliases require versioned HMAC digests; G158 requires overlap lookup across valid key versions. No secret store, rotation or recovery design is approved | OPEN |
| D-04 | Payment data, pending/unknown checkout, refunds, recurring charges and entitlement source | Direct blocker for final payment evidence and entitlement policy; unknown provider outcomes must remain pending/unknown, no blind charge/refund retry | OPEN |
| D-09 | Backup/restore owner and deletion-ledger replay | Payment evidence, ExternalOperation audit and deletion state must survive restore without resurrecting erased data; restore/replay procedure remains unapproved | OPEN |
| D-10 | Legal, tax, consumer and operator model | Commercial payment acceptance, refund policy, privacy terms and production claims remain blocked pending professional review and owner model | OPEN |
| D-03 | Consent evidence lifecycle | Approved model C; exact retention, legal basis and lifecycle implementation remain subject to G34/O-113 | APPROVED MODEL ONLY |
| D-08 | Exact test database identity and permissions | Required before DB/runtime tests; current user permission does not allow Neon/database inspection or tests | OPEN |
| D-07 | Legacy mapping/quarantine | A2 already approved as the legacy-data direction; concrete source profiling/backfill and any real-data action remain separately gated | PARTIALLY RESOLVED: A2 direction only |
| D-05 | AI in-flight cost/timeout/revoke | Not a direct prerequisite for refund/cancellation P1 slice, but blocks integrated AI lifecycle/accounting | OPEN |
| D-06 | Reminder send timeout/revoke | Not a direct prerequisite for payment cancellation/refund P1 slice; blocks commercial reminder rollout | OPEN |

### Important nuance for D-02

G71 groups D-02 with integrity keys for the deletion ledger. G158 also requires versioned HMAC key management for ExternalOperation aliases. Therefore D-02, or an explicitly approved separate key-management decision with equivalent safeguards, is technically required before implementing persistent payment identity aliases. The existing P0 HMAC value type and alias protocol do not prove a production key lifecycle exists.

## 5. G34 decisions that affect payment/account deletion

G34 is an independent normative gate; all five items remain pending in G71.

1. Aggregate state vocabulary: requested, closing, external_pending, ledger_pending, cleanup_pending, needs_review, completed, failed_terminal; durable close fence required before requested.
2. No aggregate failed_retryable; safe retry is step-level only.
3. Approve immutable privacy_revoke.v1 and account_delete.v1 step graphs, dependencies and skip reason codes; deletion-ledger receipt is required before cleanup.
4. Decide whether lifecycle notification worker is inside lifecycle implementation or a separate worker with its own recovery SLO.
5. Ambiguous legacy APPLIED records remain quarantine/review, never guessed.

Payment integration consequence:
- G34 remains authoritative for account/generation lifecycle progression.
- ExternalOperation remains authoritative for exact Telegram provider effect attempt, lease/fence, evidence and operation audit.
- account_delete's Telegram cancellation step must reference one exact ExternalOperation effect; G34 and ExternalOperation must not independently dispatch the same cancellation.
- An UNKNOWN cancellation blocks G34 progression to ledger/cleanup unless a separately approved G34 reconciliation transition resolves it.
- Exact local subscription/chain sync and ExternalOperation finalization need one shared local transaction where technically possible.
- Paid-through expiry remains unchanged by auto-renew cancellation.
- Notification delivery is not allowed to rerun deletion or payment side effects.

## 6. O-113 impact on payment records

All ten O-113 decisions are pending. The exact owner questions are:
- O-113-01: purposes for R1–R6;
- O-113-02: necessity of every field and subject linkage;
- O-113-03: retention trigger per category;
- O-113-04: retention duration after legal review;
- O-113-05: deletion/anonymization/unlink method;
- O-113-06: backup/provider-copy treatment;
- O-113-07: minimal deletion receipt fields or no long-term receipt;
- O-113-08: legacy archive access roles;
- O-113-09: user-facing disclosure about new history and legacy archive;
- O-113-10: privacy notice and consent wording after legal review.

Payment-specific mapping:
- `external_operations`: operation identity, status and workflow correlation may be user-linked.
- `external_operation_identity_aliases`: HMAC aliases are pseudonymous, not automatically anonymous; key lifecycle and unlink policy matter.
- `external_operation_audit_events`: append-only only during approved retention window; not indefinitely.
- RefundedPayment inbox: raw charge ID, user ID, payload, currency and amount require field-by-field purpose/access/retention justification.
- Provider invocation attempts: bounded request/evidence digests and operation linkage need retention and deletion policy.
- G34 deletion ledger and deletion receipt: distinct from ExternalOperation audit and payment inbox; do not merge these record types.

No exact retention period is selected in G168. G113 requires qualified legal review before O-113 is filled.

## 7. Exact owner actions required before payment implementation

The minimum decision sequence is:

1. Obtain qualified legal/tax/consumer/operator review for D-10 and G113 section 6.
2. Resolve D-01 provider/region/failure-domain decision without creating a service or incurring cost.
3. Resolve D-02 key custody/rotation/recovery policy; do not expose or paste secrets.
4. Resolve D-04 payment evidence, unknown checkout/refund and entitlement-source policy.
5. Resolve D-09 backup/restore and deletion-ledger replay ownership.
6. Review and explicitly approve or amend G34-O1..O5 as one normative contract.
7. Fill O-113-01..10 only after written legal review and actual provider configuration facts.
8. Close G162/G166 Telegram-specific chain-reference and refund-evidence policy questions.
9. Only after these decisions, request separate source/schema/test permissions for exact P1 slices.

The owner may decide each item as approve, reject or request a named amendment. Silence or a general “continue” does not change OPEN status.

## 8. Separate implementation and operational permissions

Even after all owner decisions are closed, the following remain separate approvals:
- source changes to handlers, repositories, verifier, gateway and UoW;
- test authoring;
- local isolated test execution;
- schema/migration file creation;
- migration execution against a named disposable DB;
- Telegram test-account API calls;
- production DB changes, payment enablement, deployment or restart;
- PR/merge workflow changes.

No approval in G168 authorizes these actions. Existing prohibitions on production, Neon, Infrlo, GitHub Actions before 2027-01-01, compile, Telegram API and deployment remain unchanged.

## 9. Safe work that remains available

Without crossing any approval boundary, continue:
- static mapping of account_delete and privacy_revoke source callsites against G34 procedure steps;
- exact interface design for linking a G34 external step to one ExternalOperation identity;
- source-free review of provider semantics and failure modes;
- preparation of a decision response sheet containing only still-open items.

Do not inspect production databases, call Telegram, create paid services, run tests/compile/Actions, or change source/schema.

## 10. Current readiness

- P0 isolated contract tests: 64 passed, 0 failed in the previously authorized seven-file run.
- Payment provider gateway/verifier: not implemented.
- Durable invocation ledger: not implemented.
- Concrete SQLite/PostgreSQL adapters: not implemented.
- RefundedPayment inbox: not implemented.
- G34 and O-113: open.
- D-01/D-02/D-04/D-09/D-10: open.
- Telegram Bot API semantic gates: open.
- Production/payment readiness: NOT ESTABLISHED.
