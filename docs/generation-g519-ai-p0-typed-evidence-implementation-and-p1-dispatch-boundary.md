# G519 — AI P0 typed evidence implementation and P1 dispatch boundary

- Date: 2027-01-02
- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Parent baseline: G509 / G501 / G463 / G464 / G504
- Owner authorization: P0 pure contracts + P1 SQLite AI_DISPATCH foundation, as confirmed 2027-01-02.
- Status: P0 source/tests authored; CI pending. P1 runtime implementation not safe to wire until the explicit schema/retention and commercial/identity gates below are closed. No production behavior changed.

## 1. P0 delivered

Added `ai_provider_contracts.py`, a pure typed contract layer that performs no SQL, provider I/O, settlement, quota release or operation mutation.

It separates:
- local invocation-marker state (`NOT_STARTED` / `COMMITTED`) from provider call outcomes;
- provider call outcome (`NOT_SENT_CONFIRMED`, `RESPONSE_RECEIVED`, `OUTCOME_UNKNOWN`);
- usage evidence completeness (`COMPLETE`, `PARTIAL`, `MISSING`, `CONFLICTING`, `NOT_APPLICABLE`);
- cost provenance (`RESERVATION_ESTIMATE`, `LOCAL_TARIFF_CALCULATION`, `PROVIDER_REPORTED_AMOUNT`, `PROVIDER_BILLING_CONFIRMED`, `UNKNOWN_AMOUNT`);
- human evidence (`NONE`, `PROVIDER_VERIFIED`, `OPERATOR_ATTESTED`, `AMBIGUOUS`).

Validation invariants:
- explicit zero usage is distinct from missing usage;
- token counters reject booleans, negative values, strings and fractional values;
- complete/partial usage must have the exact required counter shape;
- local tariff calculation requires complete usage and an exact reported-model match;
- reservation estimates and local calculations are never relabeled as provider billing confirmation;
- provider billing confirmation requires provider-verified evidence and a safe opaque reference;
- operator attestation cannot become provider verification;
- UNKNOWN cost carries no fabricated amount, including zero;
- actual cost may exceed reservation and is preserved as-is;
- evidence replay classification accepts only canonical SHA-256 digests and distinguishes first-seen, duplicate and conflict.

Added 23 tests in `tests/test_ai_provider_contracts.py`. Existing `tests/test_ai_cost_evidence.py` has 21 tests and is now included in the focused workflow together with the new 23 tests.

The focused workflow now runs both AI evidence test files when `test_suite=user_data`. The combined expected focused count is 147: the previously verified 103 USER_DATA adapter tests plus 44 AI evidence tests. This is an expected count, not a test result; CI must confirm it.

## 2. P1 source audit — why no unsafe partial adapter was wired

The current live implementation does not yet satisfy T1/T2:

1. `SQLiteUserDataAIConsentCapability.reserve_ai_request()` creates a random request ID on each call. There is no stable caller-supplied logical identity or idempotent resolve-or-create contract.
2. The live global cap is calculated by summing per-user `ai_usage` rows. There is no project-owned append-only accounting event or durable project budget bucket.
3. `authorize_ai_dispatch()` only reads consent, entitlement and `ai_requests.status='reserved'`; it does not persist an invocation marker or change the request state.
4. The live handler commits that boolean check and then calls the provider. Provider I/O is outside the transaction, which is correct, but there is no durable T2 linearization point before the call.
5. The live handler settles through legacy `settle_ai_request_by_id()` outside the USER_DATA UoW. This is not a complete T3 evidence boundary.
6. Both lifecycle table allowlists (`_REVOKE_TABLES` and `_CLOSE_TABLES`) delete `ai_usage` and `ai_requests`; the revoke path also deletes matching AI reconciliation confirmations. A marker stored only on those rows would be erased by the current lifecycle operation.
7. No concrete AI ExternalOperation domain, fingerprint schema, persistent AI operation adapter or project-owned accounting event/bucket implementation exists. The current ExternalOperation domain/schema contract does not yet include AI.

Therefore, adding only a `dispatching` status to the existing `ai_requests` row would create a false sense of safety: lifecycle revoke/close could delete the very evidence that must survive after a committed invocation marker. A T2-only patch would also leave T1 non-idempotent and the global cap backed by deletable user rows.

## 3. Explicit gates before P1 runtime/schema work

G504 records these as unresolved and not implicitly approved:

- stable logical request identity and its idempotency scope;
- project accounting identity and complete budget key `(period, provider, route, currency_basis)`;
- exact internal budget currency, cap and period;
- numerical user quotas and quota-cycle rules;
- approved provider/route/model/tariff registry and provider evidence semantics;
- legal purpose, minimum retained linkage and retention duration under D-05/O-113;
- AI ExternalOperation domain, fingerprint, aliases and additive schema design;
- lifecycle evidence handoff that preserves only the exact minimum evidence for already-started operations.

The current owner authorization covers P0 and the P1 SQLite AI_DISPATCH work package, but G504's separate physical-schema/retention and production commercial gates remain open. No missing value is invented here.

## 4. Safe next implementation sequence

1. Run the updated focused `user_data` workflow and confirm the 147 expected tests (or inspect any exact discrepancy).
2. Prepare a bounded P1 decision/design packet for the owner: stable request idempotency input, test-only policy fixture shape, budget key, evidence table purpose/retention, and exact lifecycle handoff.
3. Once the physical schema and evidence-retention boundary are explicitly approved, implement T1 request+reservation+operation+project accounting atomically.
4. Implement T2 marker with the same user-fence-first transaction order and independent-connection SQLite barriers.
5. Prove revoke-before-marker prevents provider invocation and marker-before-revoke preserves exact evidence.
6. Keep PostgreSQL fail-closed until a concrete adapter and independent-connection parity tests exist.

## 5. Verification and non-actions

- Source files and tests were committed to the integration branch.
- No local pytest result is claimed; the repository could not be executed in this environment.
- GitHub Actions was not dispatched by the assistant. The user must run the updated focused workflow.
- No SQL, schema, migration, Neon/production database, provider, Telegram, secrets, production config, merge or deployment was changed.
- No live AI provider or Telegram API was called.

**Conclusion:** P0 typed evidence contracts are implemented pending CI. P1 has a source-backed blocker report; a partial marker implementation on rows that current lifecycle deletes would violate the already-approved evidence-preservation invariant and is deliberately not shipped.
