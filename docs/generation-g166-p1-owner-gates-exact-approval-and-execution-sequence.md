# G166 — P1 owner gates, exact approvals and execution sequence

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: documentation-only decision packet. No implementation or operational action authorized.

## 1. Purpose

G166 consolidates G148–G165 into a single owner-facing gate register. It identifies which decisions are already approved, which provider semantics remain unresolved, what implementation slices are required, and the exact boundary of each future approval.

This document is not a request for blanket authorization. Each implementation slice remains independently gated. Approval of an architecture or an earlier slice does not authorize adjacent source, test, schema, database, Telegram, production, deployment, merge or PR-workflow actions.

## 2. Baseline verified from the current branch

The following are present as design/source artifacts:
- P0 ExternalOperation model, repository Protocol, coordinator and purpose-bound UoW contracts in the five previously approved source files.
- Seven isolated contract test files; the authorized local run of those seven files completed with 64 passed and 0 failed. This is not adapter, integration, full-suite, provider or production verification.
- G158 persistent adapter/schema/UoW specification.
- G159 current payment-workflow integration map.
- G160 trusted provider evidence and claim-not-started proof contract.
- G161 migration inventory and recovery plan.
- G162 official Telegram Bot API semantic review.
- G163 trusted verifier/invocation-boundary backlog.
- G164 exact current cancellation/refund callsite map.
- G165 RefundedPayment ingress gap and proposed inbox contract.

The following do not exist in the inspected source snapshot:
- concrete SQLite/PostgreSQL ExternalOperation adapters and shared TransactionManager;
- durable provider invocation-attempt ledger;
- trusted provider-history verifier and claim-not-started proof issuer;
- explicit RefundedPayment handler and dedicated durable refund-event inbox;
- integrated ExternalOperation cancellation/refund application services.

Current handlers and database schema remain unchanged by G163–G165. No database migration has been created or executed in these generations.

## 3. Already-approved decisions — do not reopen as pending

| Decision | Approved scope | Limit |
|---|---|---|
| O150-01 | Canonical identity tuple with versioned HMAC reference digest and key-version metadata | Does not approve schema or key provisioning |
| O150-02 | Versioned strict PAYMENT fingerprint allowlist | Refund amount encoding remains blocked until provider semantics are established |
| O150-03 | Optional workflow_id correlation | Correlation only; does not merge cancellation and refund identities |
| O150-04 | Typed verifier-issued evidence and fail-closed handling | Does not approve a concrete verifier or retry from incomplete history |
| O150-05 | Expired CLAIMED vs RUNNING distinction; UNKNOWN never auto-reclaimed | Does not approve a proof issuer implementation |
| O150-06 | Configurable per-operation lease policy | No production lease duration selected |
| O150-07 | Purpose-bound transaction capability matrix | Does not approve concrete adapters or database changes |
| O150-08 | Minimal append-only audit during an approved retention window | Retention duration and deletion exceptions remain unresolved |
| Option A (G148) | One generic ExternalOperation mechanism, not a separate payment journal | Architecture choice only; no source/schema permission |
| P0 five-file scope | Exact five P0 source areas previously authorized and implemented | Permission already used; no further source edits implied |
| P0 test layer | Seven isolated contract test files and one narrowly approved fixture correction | Permission already used; no further test edits implied |

## 4. Provider-semantic gates that remain open

### G166-PROV-01 — cancellation chain reference

Question: which exact Telegram Bot API payment identifier must be supplied to editUserStarSubscription for a subscription after one or more renewals?

Known:
- Bot API method accepts user_id, telegram_payment_charge_id and is_canceled.
- The Bot API documentation reviewed in G162 does not explicitly say that the first recurring charge is mandatory.
- MTProto documentation must not be used to infer Bot API behavior.

Required closure:
- obtain an authoritative Bot API statement or a separately approved controlled test-account validation;
- record the exact identity rule and version it;
- until then, do not freeze canonical cancellation identity around initial_charge_id or latest charge by assumption.

Owner action: approve the evidence basis and resulting chain-reference rule once documented. No live Telegram call is authorized by this packet.

### G166-PROV-02 — refund response evidence

Question: is a durably persisted successful True response from refundStarPayment, tied to the exact invocation attempt, sufficient to finalize a refund when no RefundedPayment update has yet been received?

Known:
- Bot API refundStarPayment returns a Boolean success result.
- A timeout after dispatch remains uncertain.
- RefundedPayment carries exact original charge, sender, payload, XTR and total_amount fields.
- Bot API StarTransaction ID/amount alone does not provide a documented refund-specific flag or amount-sign convention.

Required closure:
- define response durability and exact attempt binding;
- define whether response-only success is accepted, and how a later conflicting RefundedPayment event is handled;
- do not infer refund from a timeout, history absence, ID-only match or guessed amount sign.

Owner action: approve a written evidence policy after the implementation proposal presents conflict and crash cases.

### G166-PROV-03 — absence and retry policy

Question: can any Bot API history scan prove that a refund did not occur?

Known:
- getStarTransactions uses offset and limit 1–100.
- The Bot API documentation reviewed does not expose a total count, next_offset or snapshot-consistency guarantee.
- Concurrent inserts can make offset-based absence reasoning unsafe.

Safe default:
- incomplete or ambiguous history remains UNKNOWN/NEEDS_REVIEW;
- no automatic retry based only on absence from history;
- any future retry exception requires a documented authoritative completeness argument and separate owner approval.

## 5. Legal, retention and lifecycle gates

### G166-LEGAL-01 — G34 lifecycle decision

G34 remains an unresolved owner-decision dependency in the project register. G166 does not reinterpret or approve any G34 proposal. Before schema work that depends on lifecycle state, reopen the exact G34 decision packet and present the unresolved choices and consequences verbatim.

### G166-LEGAL-02 — O-113 retention/deletion decisions

O-113-01..10 remain pending. The approved O150-08 principle does not choose retention periods, deletion exceptions, legal basis, or treatment of operation/audit/evidence records after privacy revocation or account deletion.

Required closure:
- retrieve the exact O-113 decision text;
- map each decision to the relevant payment evidence, operation, audit, workflow correlation and migration objects;
- obtain explicit owner approval for the selected policy before implementing affected schema or deletion behavior.

No retention duration may be invented in code or migration.

## 6. Implementation slices and exact future approval boundaries

The following sequence is dependency-ordered. A slice may begin only after its entry gates are closed and the owner explicitly approves that slice.

| Slice | Work | Entry gates | Separate approval required |
|---|---|---|---|
| P1-A0 | Freeze provider policy and operation identity inputs | G166-PROV-01..03 decisions; exact amount semantics; legal decisions where relevant | Written policy approval |
| P1-A1 | Durable invocation-attempt model and dispatch fence | P1-A0; G158 transaction contract | Exact source files and schema scope |
| P1-A2 | Narrow Telegram gateway and normalized DTOs | P1-A0; existing runtime client/timeout inspection | Exact source scope; no second client/token |
| P1-A3 | RefundedPayment ingress | G165 field/matching policy; G34/O-113 retention decision | Handler + DTO source scope, separately from schema |
| P1-A4 | Dedicated refund inbox schema/repository | P1-A3 contract; migration preflight/recovery; legal retention signoff | Exact migration/schema/repository scope |
| P1-A5 | Provider verifier and claim-not-started proof issuer | P1-A1/A2/A3/A4 as applicable | Exact source scope |
| P1-A6 | Concrete SQLite/PostgreSQL adapters and TransactionManager | G158/G161; G34/O-113 where affected; migration design approval | Exact adapter/UoW source and migration scope |
| P1-A7 | Shared cancellation application service | G166-PROV-01 closed; P1-A1/A2/A5/A6 | Exact cancellation source scope |
| P1-A8 | Route user and admin cancellation through same canonical operation | P1-A7; legacy confirmation compatibility plan | Exact handler/storage source scope |
| P1-A9 | Refund workflow orchestration | G166-PROV-02/03 closed; P1-A3..A8; exact saga ordering | Exact refund source scope |
| P1-A10 | Unit, adapter, concurrency, crash and failure-injection tests | Each corresponding source slice implemented | Exact test scope and local test execution permission |
| P1-A11 | Controlled Telegram test-account validation | Tests and release evidence pass; dedicated test account/config confirmed | Separate explicit Telegram API/test-account permission |
| P1-A12 | Production migration/enablement/deployment | Legal, payment, security, migration and release gates closed | Separate explicit production/deployment approval |

Important:
- P1-A3 handler and P1-A4 schema are separate permissions.
- P1-A6 migration creation and migration execution are separate permissions.
- Test authoring and test execution are separate permissions.
- Test-account Telegram calls and production Telegram calls are separate permissions.
- No approval in this table is granted by G166 itself.

## 7. Mandatory safety invariants for every implementation slice

1. No network I/O inside a database transaction.
2. One caller-owned connection/UoW for each atomic local payment + operation + audit transition.
3. Payment user lock is acquired before payment rows and ExternalOperation rows, in the documented deterministic order.
4. The durable invocation marker is committed before the provider call.
5. A crash/timeout after invocation start produces UNKNOWN, never automatic retry.
6. Only a trusted verifier can issue provider evidence; only a durable proof issuer can prove CLAIMED was never dispatched.
7. Refund and cancellation are separate operations correlated by workflow_id.
8. User and admin cancellation for the same provider effect resolve to one canonical operation identity; admin authorization remains separate.
9. Refund inbox events never create or extend entitlement.
10. Refund finalization never shortens a later valid entitlement.
11. Inbound successful_payment activation remains independent from outbound ExternalOperation.
12. SQLite/PostgreSQL parity, uniqueness, rollback, locking and crash recovery must be demonstrated by tests.
13. Secrets, raw provider payloads and raw charge identifiers must not enter generic fingerprints or audit fields.
14. No production readiness claim until all relevant gates and evidence are complete.

## 8. Immediate next action

The next safe work item is not source implementation. It is to reopen the exact G34 and O-113 decision packets, extract their pending owner choices without paraphrasing away distinctions, and create a compact decision addendum mapping those choices to the G158/G165 schema and retention objects.

In parallel, provider-semantic research can continue without making live Telegram calls. Once those materials are assembled, present only the genuinely unresolved owner decisions for approval. Do not ask the owner to re-approve O150-01..08 or Option A.

## 9. Explicit non-actions and current readiness

This generation:
- creates documentation only;
- does not modify source or tests;
- does not create or execute DDL/migrations;
- does not inspect or change Neon/database state;
- does not call Telegram;
- does not run compile, GitHub Actions or deployment;
- does not change production, main, PRs or merge workflow.

Current status:
- P0 contract tests: 64 passed in the authorized isolated run.
- P1 persistent adapters/schema: specified, not implemented.
- Durable invocation ledger: specified, not implemented.
- RefundedPayment ingress/inbox: specified, not implemented.
- Trusted provider verifier/proof issuer: specified, not implemented.
- Cancellation/refund integration: mapped, not implemented.
- Legal/retention gates: open.
- Provider semantics: open.
- Production/payment readiness: NOT ESTABLISHED.
