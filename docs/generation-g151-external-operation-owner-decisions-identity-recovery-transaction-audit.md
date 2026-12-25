# G151 — ExternalOperation Owner Decision Packet: Identity, Recovery, Transaction Purposes and Audit

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** decision packet only; no owner decisions recorded by this document  
**Depends on:** G148 (Option A selected), G149, G150, G106, G133, G139–G147  
**Scope:** resolve the policy choices needed to freeze P0 contracts before any source or schema approval

## 1. Purpose and decision boundary

G148 Option A is already approved: use the generic ExternalOperation mechanism, not a separate payment-specific journal.

G151 does not ask the owner to reconsider Option A. It presents the remaining choices O150-01..08 in a compact, dependency-aware form and recommends conservative defaults.

This document does not authorize or perform:
- source-code changes;
- schema/DDL/migrations or database access;
- test authoring, compilation or test execution;
- GitHub Actions;
- Telegram API calls, non-production provider integration or real payments;
- production, deployment, merge or PR workflow changes.

All prior restrictions remain. In particular, no Actions before 2027-01-01 without separate permission. G143's narrow isolated SQLite test permission does not extend to G145 or G150/G151.

## 2. Decision summary

| Decision | Conservative recommendation | Why it matters |
|---|---|---|
| O150-01 identity and hash canonicalization | Stable identity tuple; versioned HMAC-SHA-256 for provider references, not raw IDs | Prevent duplicate external effects and avoid storing raw charge references |
| O150-02 fingerprint | Versioned SHA-256 over strict allowlisted immutable operation semantics | Detect same idempotency key reused with different request semantics |
| O150-03 saga correlation | Optional opaque workflow UUID on operation envelope/record | Correlate cancellation and refund without merging their identities |
| O150-04 reconciliation evidence | Typed verified evidence; complete authoritative history required before retry | Prevent retry when provider effect may already have happened |
| O150-05 lease expiry | Expired CLAIMED may be safely released only with proof no provider call began; expired RUNNING becomes UNKNOWN | A timeout/worker crash does not prove external failure |
| O150-06 lease duration | Configured per operation/provider, derived from verified call timeout + safety margin; no hard-coded production default yet | Avoid premature lease expiry or long-held locks |
| O150-07 transaction purposes | Narrow purpose enum with only required Payment + ExternalOperation capabilities | Prevent unrelated repository access in payment transactions |
| O150-08 audit | Minimal append-only transition facts during an explicitly approved retention period | Traceability without indefinite personal-data retention |

These are recommendations, not approvals. The owner must explicitly approve or amend each item.

## 3. O150-01 — canonical operation identity

### Recommended contract

Unique identity tuple:

`(domain, user_id, provider, operation_type, external_reference_hash)`

For the first payment slice:
- domain = `PAYMENT`;
- user_id = positive Telegram user ID stored as the existing internal subject key;
- provider = `telegram`;
- operation_type is a closed token, e.g. `telegram_stars_refund_payment` or `telegram_stars_cancel_auto_renew`;
- external_reference_hash is a versioned keyed digest of the canonical external reference.

The fingerprint is deliberately not part of the unique tuple. It is compared after lookup:
- same identity + same fingerprint → return existing operation;
- same identity + different fingerprint → typed conflict, no overwrite and no second provider call.

### Hash construction

Recommended canonical input is a typed, versioned tuple rather than concatenated ambiguous strings:

```text
reference_hash_version = 1
provider = "telegram"
reference_kind = "star_charge_id"
reference_value = <exact provider charge reference>
```

Canonical bytes should be UTF-8 compact JSON with sorted keys and explicit version. Compute HMAC-SHA-256 using a dedicated application key, not BOT_TOKEN and not DATABASE_URL. Store only lowercase hex digest plus key-version identifier. The key must be stable across restarts and deployments; key rotation must preserve lookup of prior records for their approved retention period.

Synthetic illustration only:

```text
Input A: provider=telegram, kind=star_charge_id, value=TEST-CHARGE-001
Input B: provider=telegram, kind=star_charge_id, value=TEST-CHARGE-002
Expected: two different reference hashes under the same key/version.
```

Do not use the literal synthetic examples as production test data or identifiers. The exact secret-management/key-rotation design is a separate security decision; no secret is to be requested or shown in chat.

### Refund vs cancellation references

- Refund operation references the exact original charge.
- Auto-renew cancellation operation references the stable identity of the exact subscription chain (prefer initial charge identity if provider contract confirms it is immutable).
- The two operations have different operation_type values and therefore different unique identities.
- A shared workflow_id links them; it does not merge them.

### Rejected alternatives

- Raw charge ID as the unique database key: avoidable exposure of provider identifier.
- Hash of user_id alone: does not distinguish separate charges/chains.
- Mutable latest charge as chain identity: changes over renewal lifecycle and can split one chain into multiple identities.
- Random operation UUID as idempotency key: retries would create a new UUID and bypass deduplication.
- Include fingerprint in unique key: permits same business identity with changed parameters to create a second operation instead of detecting conflict.

**Owner decision O150-01:** approve the tuple and versioned HMAC reference-hash approach, or specify an alternative. No HMAC key or secret value is needed to make this architecture decision.

## 4. O150-02 — PAYMENT fingerprint allowlist

### Recommended contract

Use the existing SHA-256 fingerprint value type but add a PAYMENT-specific pure builder. Do not call the generation-specific builder and do not invent generation_id.

Fingerprint canonical payload should include only:
- fingerprint schema version;
- domain;
- user_id;
- provider;
- operation_type;
- external_reference_hash;
- immutable operation parameters required to define the exact effect.

For a refund, the allowlist should be restricted to:
- expected Stars amount in integer smallest units, only after official representation/sign is verified;
- expected recipient/receiver identity digest where provider semantics require it;
- operation contract version.

For cancellation:
- stable chain identity hash;
- expected operation mode (disable auto-renew);
- provider contract version.

Exclude:
- raw charge/chain IDs;
- invoice payload;
- token, API key, connection string;
- user answers, financial data, chat content;
- mutable expiry/entitlement state;
- timestamp, attempt number, worker ID;
- fields not explicitly allowlisted.

Unknown fields or types must fail closed. A change to canonicalization requires a new fingerprint version; it must not silently reinterpret existing operations.

**Owner decision O150-02:** approve the strict versioned allowlist model. Exact refund amount encoding remains blocked until provider amount semantics are verified from authoritative documentation and a safe test fixture; no guessed sign convention is permitted.

## 5. O150-03 — saga workflow correlation

### Recommended contract

Add optional opaque `workflow_id: UUID | None` to ExternalOperationEnvelope and persist it on the operation record.

- Refund and cancellation each remain independent operations with their own identity, lease, state, audit and retry/reconciliation path.
- They may share workflow_id.
- workflow_id is generated once for the overall refund workflow and reused across both operations.
- It must not be derived from Telegram user ID, charge ID, or any secret.
- It is correlation only, not an authorization token and not a unique business key.
- No separate payment saga table is introduced in this first slice unless later acceptance proves the two operation records cannot represent the necessary durable state.

If the owner rejects a persisted workflow_id field, fallback is a generic operation relation/correlation record, but that adds schema complexity and should be avoided unless needed.

**Owner decision O150-03:** approve optional workflow_id on the generic operation envelope/record.

## 6. O150-04 — reconciliation evidence

### Recommended typed evidence contract

A trusted verifier, not arbitrary handler code, creates a typed immutable evidence result with:
- operation_id;
- evidence kind from a closed allowlist;
- evidence reference hash;
- provider and exact identity digest matched;
- observed_at;
- history completeness status and query coverage;
- outcome: `effect_confirmed`, `effect_not_performed`, or `inconclusive`;
- matched amount/recipient verification flags where applicable.

The object contains no raw charge ID, raw provider payload, secret or personal message.

### Evidence-to-state decision matrix

| Evidence result | Operation transition | Provider retry allowed? |
|---|---|---|
| Exact effect confirmed | UNKNOWN/NEEDS_REVIEW → SUCCEEDED, then local idempotent finalization | No |
| Complete authoritative history proves effect absent | UNKNOWN/NEEDS_REVIEW → RETRYABLE_FAILURE | Yes, after a new claim/fence |
| History incomplete or pagination cap reached | remain UNKNOWN/NEEDS_REVIEW | No |
| Amount/recipient/identity missing or mismatch | NEEDS_REVIEW | No |
| Provider API unavailable, timeout or malformed response | UNKNOWN/NEEDS_REVIEW | No |
| Operator believes action probably failed but lacks evidence | no state change | No |

For refund verification, exact transaction identity and recipient are not enough if amount is available from the provider contract: amount must also match using verified sign/representation rules. For auto-renew cancellation, verify the exact chain state rather than infer cancellation from a local flag.

**Owner decision O150-04:** approve typed evidence, exact identity match, and complete authoritative history as the only basis for retry after UNKNOWN. If the owner wants a manual override, it must be a separate explicit audited decision and must not be represented as provider evidence.

## 7. O150-05 and O150-06 — lease lifecycle and timing

### Recommended state interpretation

| Persisted state at lease expiry | Safe conclusion | Recovery action |
|---|---|---|
| CLAIMED, and durable record proves provider call was not started | External effect not attempted | Release/return to PREPARED or RETRYABLE_FAILURE under exact CAS |
| RUNNING | Provider call may have happened | UNKNOWN; reconcile before retry |
| UNKNOWN | Outcome unresolved | Never auto-claim |
| NEEDS_REVIEW | Evidence conflict or insufficient proof | Operator review; no automatic retry |
| SUCCEEDED | Effect confirmed | No retry; local finalization must be idempotently completed |
| RETRYABLE_FAILURE | Evidence proves no effect or definitive rejection | New claim allowed under a new fencing version |

Do not treat lease expiry itself as evidence that no provider effect occurred. The transition from CLAIMED to RUNNING must be persisted before leaving the transaction and making the external call.

### Lease duration

Do not approve the existing two-minute default as a production value. Recommended configuration:
- operation-type-specific lease duration;
- longer than the verified provider request timeout plus a bounded safety margin;
- bounded maximum duration;
- clock source injected and UTC-aware;
- heartbeat/renewal, if ever needed, must use current lease token and fencing version;
- expired RUNNING becomes UNKNOWN even if a worker later returns;
- stale worker cannot finalize after a newer fencing version exists.

The actual duration should be decided only after the configured aiogram/HTTP client timeout and Telegram operation behavior are verified. No live Telegram call is required for this architecture decision.

**Owner decision O150-05:** approve the CLAIMED vs RUNNING distinction and no automatic UNKNOWN reclaim.  
**Owner decision O150-06:** approve configurable per-operation leases with no fixed duration chosen yet.

## 8. O150-07 — transaction purpose and capability matrix

### Recommended purpose enum

| Purpose | Payment capability | ExternalOperation capability | Mutations allowed |
|---|---|---|---|
| PAYMENT_OPERATION_PREPARE | read/prepare payment context only as required | prepare-or-get + creation audit | Yes, narrow |
| PAYMENT_OPERATION_CLAIM | payment lock/read | claim + lease audit | Yes, narrow |
| PAYMENT_OPERATION_FINALIZE | exact payment/refund rows | transition to terminal state + audit | Yes, atomic |
| PAYMENT_OPERATION_RECONCILE | exact payment/event/chain read and permitted local repair | evidence-based transition + audit | Yes, narrow |
| PAYMENT_OPERATION_READINESS | read-only schema/version check | read-only operation status/schema check | No |

Rules:
- one TransactionManager owns one physical connection and one transaction;
- both capability views are backed by that same connection;
- no nested UoW;
- no network I/O in transaction;
- no lifecycle/generation lock for PAYMENT;
- no unrelated AI, reminder, product or user-data capability;
- read-only purpose must not expose mutating methods;
- migration runner is separate and never runs on application startup;
- unsupported capability access fails before SQL.

The exact purpose names may be adjusted for consistency with the G106 contract, but purpose boundaries must remain explicit.

**Owner decision O150-07:** approve this narrow purpose/capability matrix as the initial PAYMENT slice.

## 9. O150-08 — audit and retention

### Recommended minimum audit fields

- event_id;
- operation_id;
- domain;
- action_code;
- prior_status and resulting_status;
- actor_ref_hash (nullable for system action);
- evidence_ref_hash (nullable);
- created_at (UTC-aware);
- schema_version.

Avoid storing:
- raw Telegram charge IDs or invoice payloads;
- bot token/API credentials/connection strings;
- raw Telegram update/message bodies;
- financial answers or diagnostic snapshots;
- user chat text or AI prompts;
- unnecessary IP/device identifiers.

Audit is append-only only during an approved retention window. It is not indefinite retention. Deletion/anonymization must be designed with O-113 and G34 lifecycle/deletion decisions. No duration, legal basis or retention trigger is set by G151.

**Owner decision O150-08:** approve minimal field set in principle, conditional on explicit retention/deletion policy and legal review. This does not close O-113 or authorize schema creation.

## 10. Decision dependencies and approval boundaries

Even if O150-01..08 are approved:
- G34 lifecycle/procedure registry decisions remain separate;
- O-113 retention/legal sign-off remains separate;
- DDL and migration scope require separate approval;
- source scope P0/P1 requires separate approval;
- test authoring and test execution require separate approvals;
- non-production Telegram integration, production API, deployment and real payments each require separate approval.

Recommended next implementation sequence after decisions:
1. Freeze P0 contracts only.
2. Produce a final source-file delta list with exact methods/fields and source SHA preconditions.
3. Obtain explicit source approval for P0/P1.
4. Separately resolve schema and migration design/approval.
5. Author tests only after test-authoring approval.
6. Run tests only after explicit test-run approval and within the approved isolated environment.
7. Do not progress to Telegram integration or production without separate approval and complete legal/security/payment gates.

## 11. Owner response template

The owner can approve all recommendations in one response, or name individual decisions to amend. No silence or general "continue" is interpreted as approval.

- O150-01 identity/HMAC: approve / amend
- O150-02 fingerprint: approve / amend
- O150-03 workflow_id: approve / amend
- O150-04 reconciliation evidence: approve / amend
- O150-05 expiry/UNKNOWN: approve / amend
- O150-06 configurable lease: approve / amend
- O150-07 transaction purposes: approve / amend
- O150-08 minimal audit: approve in principle / amend

**Current status:** G151 is a decision packet only. No decisions have been recorded, no source/schema/test/database/provider changes have been made, and refund remains not production-ready.
