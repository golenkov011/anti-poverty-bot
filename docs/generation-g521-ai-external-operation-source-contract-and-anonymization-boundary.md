# G521 — AI ExternalOperation source contract and anonymization boundary

Date: 2027-01-02  
Status: SOURCE CONTRACT ONLY — NOT RUNTIME-WIRED, NOT MIGRATED, NOT APPROVED FOR PRODUCTION

## Decision captured

The owner approved an AI technical-evidence design that separates user content from the minimum evidence required to prevent duplicate external calls and reconcile uncertain outcomes.

- User content, prompt text, financial context, provider response, and direct account linkage remain subject to the existing consent-revoke and account-close deletion flow.
- Minimal external-operation evidence is kept outside deletable AI request/content rows.
- The retention duration is deliberately not selected here. It remains a separate legal/privacy decision and must not be hard-coded into a migration or runtime cleanup policy before review.
- No live provider calls, provider credentials, AI budget settings, Telegram calls, production configuration, or production database were changed.

## Source changes in this slice

- Added `ExternalOperationDomain.AI` to the pure domain enum.
- Allowed an AI envelope to have no product-generation scope and to be represented with `user_id=None` after an approved anonymization transition. AI envelopes cannot embed a raw or HMAC message identity in the envelope reference fields.
- Added `ai_external_operation.py`, a pure preparation factory:
  - derives all aliases from the active and retained AI HMAC keyring;
  - uses the stable Telegram message identity (user, chat, message) only as transient HMAC input;
  - stores no raw Telegram identifiers, prompt, financial data, response, or key material in the envelope or fingerprint;
  - creates a PREPARED candidate with zero attempts and zero fencing version;
  - fingerprints only the non-sensitive operation contract and selected AI provider/model route.
- Added focused tests for retained-key aliases, duplicate identity stability, new-message identity, route fingerprint changes, invalid inputs, and the anonymized envelope representation.
- Added the tests to the manual `user_data` workflow suite.

## Important boundaries

This is not yet a durable AI dispatch implementation.

- The SQLite schema remains at manifest version 6. The current schema CHECK constraints in `external_operations`, `external_operation_identity_aliases`, and `external_operation_audit_events` do not yet admit the AI domain.
- No migration artifact, manifest entry, DDL, database change, adapter, transaction UoW, or runtime handler integration was added.
- The new pure factory does not reserve quota, persist aliases, claim a lease, transition to RUNNING, call a provider, settle usage, or reconcile outcomes.
- The current PAYMENT and reminder adapters remain domain-restricted; they must not be reused as an AI persistence adapter.

## Required next implementation slices

1. **Schema contract and migration proposal (design only until separately authorized):**
   - add AI to the domain constraints for operations, aliases, and audit events;
   - preserve the existing PRODUCT, PAYMENT, and OPERATIONAL invariants;
   - permit an AI operation's user link to be anonymized to NULL while retaining operation ID, fingerprint, status, attempt/fencing state, and timestamps;
   - remove user-scoped AI identity aliases on revoke/close so the retained operation cannot be re-associated with the account;
   - preserve immutable audit events without placing user IDs, Telegram IDs, prompt data, or response data in them.
2. **Dedicated AI_DISPATCH capability:** acquire the Authorization Fence first, validate current AI consent and account state, then atomically resolve/insert all retained-key aliases and the operation in the same caller-owned transaction.
3. **T2 invocation boundary:** durably transition to RUNNING before provider I/O. Any restart or duplicate delivery that sees RUNNING/UNKNOWN must not issue another provider call automatically.
4. **Project-owned budget ledger:** add an append-only accounting event stream and a durable serialized budget bucket. Do not derive the global project cap only from per-user `ai_usage` rows, because those rows are deletable.
5. **Anonymization and retention:** delete aliases and user linkage on revoke/close while retaining the minimum operation/accounting evidence for a separately approved retention period. Define unlinkability and deletion tests before runtime wiring.
6. **Verification:** prove same-message concurrency, key rotation, consent-revoke race, crash before/after provider invocation, UNKNOWN recovery, project-budget serialization, and evidence replay conflict behavior.

## No-go conditions

AI runtime dispatch must remain disabled until the schema/migration is authorized and applied to an isolated test database, the dedicated capability and handler are integrated, all failure/race tests pass, and the provider/budget/legal controls are independently approved. This report does not authorize any production change.
