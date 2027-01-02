# G192 — Consent Revocation Race and AI Dispatch Authorization Gap

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Scope:** inspect the exact current branch implementations of privacy/AI consent, AI request reservation, provider dispatch and privacy revocation. No source or test changes, no compile, no Telegram/provider API, no database or production access.

## 1. Executive result

The current flow checks explicit privacy consent and separate AI consent before dispatching `/ask`. However, these checks and the later reservation/provider call are separate operations and are not serialized with consent revocation.

Two concrete race windows are visible in source:

1. **Privacy revocation can complete after `/ask` checks consent but before `begin_ai_request()` reserves a request.** The reservation function does not re-check privacy consent or AI consent inside its transaction. The handler then calls the external AI provider. Thus a request can be dispatched after the user's revocation transaction has removed the consent and deleted existing AI rows.
2. **AI consent can be re-created after privacy revocation.** `/ai_consent` checks privacy consent in one call, then `set_ai_consent()` performs an independent upsert without checking privacy consent. If revocation commits between these operations, the AI-consent row can be inserted after privacy revocation, leaving an orphan AI consent without current privacy consent.

These are race conditions inferred from the independent transaction boundaries, not observed live incidents. Existing G184 already identified the in-flight reservation deletion race; G192 isolates the earlier dispatch-authorization gap and the consent re-creation race.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | `/ai_consent`, `/ai_revoke`, `/ask` preflight and provider dispatch |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent`, privacy consent APIs, `revoke_privacy_consent`, `begin_ai_request`, settlement |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | Explicit consent, two-step privacy revocation and account deletion handlers |

## 3. Findings

### G192-F01 — HIGH: AI provider dispatch is not fenced by current consent at reservation boundary

Current `/ask` order:
1. `has_privacy_consent(user_id)`;
2. subscription check;
3. `has_ai_consent(user_id)`;
4. read profile and build financial summary;
5. call `begin_ai_request(user_id, ...)`;
6. call `answer_financial_question(...)`.

Current `begin_ai_request()` opens its own transaction and reserves quota/cost. It checks budget and quota, then writes `ai_usage` and `ai_requests`. It does **not** check `privacy_acceptances` or `ai_consents` inside that same transaction.

Current `revoke_privacy_consent()` separately deletes the user's privacy acceptance, AI consent, AI usage, AI requests and related data in one transaction. There is no shared per-user consent/AI-request lock or close-generation fence between the two functions.

A possible interleaving:
- T1 `/ask` reads privacy consent and AI consent as true.
- T2 privacy revoke deletes both consent rows and commits.
- T1 `begin_ai_request()` inserts a fresh AI reservation and commits.
- T1 dispatches the question and financial summary to the provider.

This would send financial data to the provider after revocation has completed. It is not enough to re-check consent only at the beginning of the handler; the check must be serialized with the durable dispatch authorization.

**Required design:** a per-user consent generation/close fence or equivalent transaction protocol. Reservation must atomically prove current privacy consent and AI consent and bind the request to their exact versions/generation. The dispatch boundary must be durable and ordered against revocation. If revoke wins, no provider call may begin. If dispatch has already begun, the operation must enter a defined in-flight/UNKNOWN handling path; revocation must not silently erase the evidence needed to account for a potentially billable call.

### G192-F02 — HIGH: `/ai_consent` can re-create AI consent after privacy revocation

Current handler:
- calls `has_privacy_consent(user_id)`;
- if true, calls `set_ai_consent(user_id)`.

The storage function `set_ai_consent()` only upserts `ai_consents`; it does not verify current privacy consent or bind the insert to the privacy-consent row in the same transaction.

Possible interleaving:
- T1 `/ai_consent` checks privacy consent and sees it.
- T2 `/revoke_privacy` deletes privacy and AI consent and commits.
- T1 `set_ai_consent()` inserts a new AI consent and commits.

Result: an AI-consent row exists while the current privacy-consent row is absent. `/ask` still checks privacy consent first and will currently deny dispatch, so this does not alone bypass the existing first check. It is nevertheless an inconsistent consent state and can undermine future code that trusts the AI-consent row independently.

**Required design:** make AI-consent acceptance a single conditional transaction that requires the exact current privacy consent version/generation. If privacy revocation commits first, the AI-consent insert must fail.

### G192-F03 — HIGH: revocation deletes in-flight AI evidence instead of coordinating with it

The privacy revoke loop deletes `ai_usage` and `ai_requests` for the user, and removes linked reconciliation confirmation rows. If an AI request is already in flight, its provider may still return and charge. The subsequent `settle_ai_request_by_id()` can no longer find its request/reservation and returns false; the handler suppresses the answer and logs a settlement failure. The system loses its local request-level evidence and the ability to perform the existing exact reconciliation against that deleted row.

This overlaps G184-F01 and G178's post-provider/revoke concern. The new cross-check confirms the same risk in the actual `revoke_privacy_consent()` and `_finish_ai_request()` implementations.

**Required design:** revocation must fence new dispatches and preserve a minimal, purpose-limited financial-operation record for already-started calls until their outcome is resolved, subject to owner/legal retention decisions. Do not retain answer content or unnecessary profile data merely to preserve cost evidence. D-05, D-09, D-10, G34 and O-113 decisions remain relevant.

### G192-F04 — MEDIUM: `/ai_revoke` is a standalone delete without in-flight dispatch coordination

`revoke_ai_consent()` deletes the AI-consent row in a transaction. The `/ask` handler checks consent before profile preparation/reservation and does not re-check it at reservation or immediately before provider dispatch. A user can therefore revoke AI consent after the handler's initial check but before the provider call. The same serialization gap exists even without full privacy revocation.

**Required design:** use the same per-user AI-dispatch fence for `/ai_revoke` and full privacy revocation. The two revocation scopes differ: AI revoke should stop future AI dispatch without deleting unrelated diagnostic/product data; full privacy revoke should also apply the broader data-deletion policy.

## 4. Positive controls retained

- Explicit privacy consent is required before diagnostics and the current AI path.
- Separate AI consent is required before the provider call.
- `/ai_revoke` deletes the AI-consent row.
- Full privacy revoke deletes privacy consent and AI consent in one local transaction.
- Provider timeout/uncertain errors retain the AI reservation rather than automatically releasing it.
- Settlement failure suppresses the answer rather than silently sending an unaccounted response.
- Existing privacy message states that Telegram chat history and external platform logs are outside this deletion command.

These controls do not close the cross-transaction race windows described above.

## 5. Required cross-context contract

A future implementation should define one serialized per-user authorization protocol:

1. **Consent identity:** current privacy notice version plus AI consent version and/or monotonically increasing consent generation.
2. **Reservation authorization:** atomically verify both current consent rows, active paid entitlement and request eligibility while creating a durable AI operation/reservation.
3. **Dispatch authorization:** persist a durable invocation-start marker before network I/O; no provider call from a stale or revoked authorization.
4. **Revocation:** acquire the same user-scoped fence, prevent new reservations/dispatches, revoke consent, and classify already-started requests as in-flight/UNKNOWN rather than deleting the evidence.
5. **Settlement/reconciliation:** preserve only the minimum accounting evidence necessary to resolve provider cost, with exact purpose and approved retention; never resurrect consent during settlement.
6. **Answer delivery:** independently apply the approved answer-delivery policy from G191; revoked consent must prevent new data processing and delivery as defined by owner/legal policy.

The protocol must work across SQLite and PostgreSQL, including multi-process PostgreSQL concurrency. Existing `get_db()` transactions and local advisory locks are not, by themselves, proof of a shared cross-context fence.

## 6. Acceptance matrix

- CONSENT-192-01: when privacy revoke commits before reservation authorization, `begin_ai_request` cannot create a reservation.
- CONSENT-192-02: when AI revoke commits before reservation authorization, no provider call can begin.
- CONSENT-192-03: AI consent acceptance cannot commit unless the exact current privacy consent version/generation exists in the same transaction.
- CONSENT-192-04: concurrent AI-consent acceptance and privacy revoke produce a deterministic serial order; no orphan AI-consent row remains.
- CONSENT-192-05: revoke after durable dispatch-start does not erase the request's minimum accounting/reconciliation evidence.
- CONSENT-192-06: provider success after revoke is accounted for without restoring either consent.
- CONSENT-192-07: revoke before dispatch prevents provider API invocation even if the handler passed earlier preflight checks.
- CONSENT-192-08: AI-only revoke does not delete diagnostic data or paid subscription state.
- CONSENT-192-09: full privacy revoke retains only explicitly authorized payment/operation evidence and deletes the rest according to approved policy.
- CONSENT-192-10: SQLite and PostgreSQL pass equivalent concurrent race/failure-injection tests.
- CONSENT-192-11: no network call occurs while a database transaction/lock is held.
- CONSENT-192-12: stale workers cannot dispatch after a newer consent generation/revocation fence.

## 7. Approval and non-action boundary

This document is an audit and design contract only. It does not authorize implementation. Source files, tests, schema and migrations remain unchanged. No compile or tests run. No DB/Neon branch, Telegram API, AI provider API, GitHub Actions, production service, deployment, merge or PR workflow was accessed or changed.

Owner decisions D-05, D-09, D-10, G34 O1–O5 and O-113-01..10 remain open where previously recorded. The already approved O150-01..08 and G148 Option A do not, by themselves, authorize this consent protocol's schema or source implementation.

**Conclusion:** the explicit consent checks are present but are not transactionally bound to AI request reservation and provider dispatch. A privacy or AI revocation can race with `/ask`, and `/ai_consent` can race into an orphan consent row. This is a release-critical authorization gap; do not treat AI dispatch after consent revocation as safe until the shared fence and concurrency acceptance cases are implemented and verified.
