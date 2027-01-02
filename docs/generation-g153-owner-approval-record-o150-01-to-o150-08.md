# G153 — Owner Approval Record: O150-01 through O150-08

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** all eight owner recommendations explicitly approved without amendment  
**Authority:** explicit owner response in the conversation: “Утверждаю все восемь.”

## 1. Approval record

The owner explicitly approved all eight recommendations in G151, without amendment. This records the decision; it does not broaden the approved scope into implementation or operational actions.

| Decision | Approved direction | Conditions and boundaries |
|---|---|---|
| O150-01 — canonical identity | Unique business identity tuple `(domain, user_id, provider, operation_type, external_reference_hash)`; versioned HMAC-SHA-256 of a typed, canonical provider reference; no raw provider reference in generic identity/audit fields. | Fingerprint is not part of unique identity; same identity/same fingerprint returns existing operation; same identity/different fingerprint conflicts. HMAC key is dedicated, not BOT_TOKEN or DATABASE_URL. Key stability, historical lookup and rotation must be specified before implementation. |
| O150-02 — fingerprint | Versioned SHA-256 over strict allowlisted immutable operation semantics; deterministic canonical serialization; reject unknown keys/types. | No secrets, raw provider identifiers, invoice payload, personal/financial/chat content, timestamps, worker IDs or mutable entitlement fields. Refund amount remains excluded until exact provider representation/sign is verified. |
| O150-03 — saga correlation | Optional opaque `workflow_id: UUID | None` persisted on the generic operation envelope/record to correlate distinct cancellation and refund operations. | It is correlation only, not an idempotency key or authorization. Separate operations retain separate identities, leases, states and audit. Retention/deletion must follow separately approved policy. |
| O150-04 — reconciliation | Typed verified evidence; exact identity match; authoritative and complete provider history required before retry after UNKNOWN. | Confirmed effect permits local finalization only; complete proof of no effect may permit retry; incomplete/ambiguous evidence remains UNKNOWN/NEEDS_REVIEW. Evidence provenance must be enforced by a trusted verifier boundary, not a publicly constructible DTO alone. |
| O150-05 — expiry | Distinguish CLAIMED from RUNNING; expired RUNNING becomes UNKNOWN; UNKNOWN is never automatically reclaimed. | CLAIMED can be released only when durable state proves provider invocation never began; exact CAS/fencing/audit required. Lease expiry alone is not proof of no effect. |
| O150-06 — lease duration | Configurable per operation/provider; no fixed production duration approved yet. | Set only after actual request timeout bounds and safety margin are verified. No silent use of the current two-minute default as production policy. |
| O150-07 — transaction purposes | Narrow purpose-bound capabilities for Payment + ExternalOperation, one physical connection/transaction, no nested UoW, no network in transaction; separate read-only readiness purpose. | Read-only readiness must expose no mutating methods and reject write access before SQL. No unrelated AI/product/reminder/lifecycle capabilities in payment UoW. |
| O150-08 — audit | Minimal append-only transition facts during an explicitly approved retention period. | No indefinite retention; no raw charge IDs, payloads, secrets, financial answers or chat text. Approval is conditional on separate legal/owner retention and deletion decisions; does not close O-113 or G34. |

## 2. What this approval closes

- Owner policy choices O150-01..08 are approved as stated in G151.
- Option A from G148 remains the approved architecture direction: one generic ExternalOperation mechanism, not a separate payment-specific journal.
- The recommendations are now owner-approved design constraints for subsequent contract refinement.

## 3. What remains unresolved

Approval of the eight recommendations does not itself settle every implementation detail found in G152. The following technical clarifications remain mandatory before a safe source-contract freeze:

1. **HMAC key rotation and stable lookup:** define how operations indexed under prior key versions remain discoverable without allowing a second operation for the same provider effect. Keep secret material out of code and chat.
2. **Trusted evidence boundary:** define an application service/verifier boundary that proves evidence provenance, complete pagination/query coverage and exact provider identity/amount/recipient match. A frozen dataclass alone is insufficient.
3. **CLAIMED recovery:** define the durable proof and exact CAS transition for a CLAIMED operation whose provider call demonstrably never began. Expired RUNNING remains UNKNOWN.
4. **Digest version metadata:** define separate canonicalization/version metadata for reference pseudonymization and operation fingerprinting; no guessed refund amount normalization.
5. **Read-only readiness capability:** define a separate read-only Protocol/view with no mutating methods; prohibit write UoW for readiness.
6. **Workflow retention/deletion:** define how correlation is retained, anonymized or deleted under future approved retention policy.
7. **Telegram chain identity:** verify authoritative provider semantics and local chain mapping before choosing the immutable reference for auto-renew cancellation.

These are contract/technical clarifications, not additional owner policy choices. They must be resolved in the next static design packet; no implementation should guess them.

## 4. Independent approval gates remain

This decision record does NOT authorize:
- source-code changes;
- schema/DDL or migrations;
- test authoring, compilation or test execution;
- GitHub Actions (existing restriction before 2027-01-01 remains);
- database inspection or modification;
- Telegram API calls, live payments or provider integration;
- production, Infrlo, Neon production, deployment, merge or PR workflow changes;
- paid services or billing changes.

Separate gates remain:
- G34 lifecycle/procedure registry owner decisions;
- O-113 legal basis, retention periods/triggers and deletion approval;
- separate source-change approval with exact file/method/SHA scope;
- separate test-authoring and test-execution approvals;
- separate schema/migration approval;
- separate non-production integration and production release approvals.

## 5. Next action

Prepare G154 as a source-independent contract refinement for the seven G152 findings, then produce an exact P0 source delta list only after those findings are closed. The source delta list will be presented for separate explicit approval; this G153 approval is not source authorization.

**Conclusion:** O150-01..08 are approved without amendment. The generic ExternalOperation architecture direction is confirmed, but implementation and payment readiness are not certified.
