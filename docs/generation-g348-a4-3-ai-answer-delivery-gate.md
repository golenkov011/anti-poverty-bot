# Generation G348 — A4.3 AI answer delivery consent recheck

Date: 2026-12-28

## Scope

This increment prevents a successfully generated AI answer from being sent to Telegram when privacy or AI consent was revoked while the provider request was in flight.

## Implemented

- Added `authorize_ai_answer_delivery` to the purpose-bound `UserDataAIConsentCapability`.
- SQLite implementation requires:
  - the caller-owned USER_DATA transaction;
  - the same user's Authorization Fence locked first;
  - the general fence present and unblocked;
  - the exact current privacy-consent version;
  - the explicit AI-consent row still present;
  - the exact AI request owned by the user and already in `settled` state.
- `/ask` now:
  1. reserves usage and the AI request atomically with current consent;
  2. checks consent and entitlement immediately before provider dispatch;
  3. calls the provider outside any database transaction;
  4. settles actual AI usage;
  5. checks current privacy and AI consent again before sending the answer to Telegram.
- If consent is revoked while the provider is working, the provider cost remains settled, but the answer is not delivered.
- If the delivery check fails or the storage is unavailable, the answer is withheld. The code does not claim the provider request was canceled.

## Delivery boundary

The successful `authorize_ai_answer_delivery` transaction commit is the delivery authorization linearization point. A revocation committed before that point prevents the Telegram send. A revocation after that point cannot recall a send already authorized/in flight; the database transaction is intentionally not held open across the Telegram network call.

## Tests authored

Four additional test functions cover:
- delivery allowed for a settled request with current consents;
- delivery denied after AI-consent revocation;
- delivery denied after privacy revocation and general-fence block;
- delivery denied for a request that has not settled.

Together with the A4.2 test file, 13 test functions are present. Tests have not been executed.

## Verification and limitations

- Source and tests only on the active integration branch.
- No local pytest, lint, build or runtime verification was possible in this turn.
- No PostgreSQL adapter, DDL, schema migration, production DB, Telegram API call, provider call, merge or deployment was performed.
- PostgreSQL remains fail-closed for this USER_DATA UoW.
- The delivery check is a final authorization checkpoint, not a way to recall a Telegram message after dispatch.

## Commits

- Delivery contract: `e3b43e633e6b47b0fe633fcd05b7a9eb2515bb23`
- SQLite delivery gate: `93f1f42f031f2aaa95c14a399fbfac9d69160658`
- Handler delivery gate: `57d70f1776ffc62197a6ad83e749e2709703027d`
- Delivery regression tests: `581d9dac224d8f6a65439dd0cf7b9b0c0422a6a5`
- Exact privacy version for AI opt-in: `9cc23c5da5acff2413f2ff92edfc4b6b2f6d7cae`
- Exact-version SQLite enforcement: `426c45d42c4c62576d4a0ce3bba98db7903e9db6`
- Handler and test updates: `96ebb13f1ce0b19b7e4f36d5916b6f497c333586`, `decd4da89049257018c14aaf968f6aa23f02cd63`
- Capability-set dataclass correction: `4fc84cac87775d928a2fce65aaaf46f5f2666f9c`
- Non-finite budget guard: `ecfd228967150c9607888d954803aad419d910cd`


## Follow-up corrections

The final branch state also contains these correctness fixes for the A4.2 contract used by this delivery gate:
- `UserDataCapabilitySet` dataclass boundary and composed UoW field: `f94524b47d2feec7489fecf4fb5585c6cc2047d9`, `8f5ce9a07cc8ca688217168b581870b662e87da2`, `4fc84cac87775d928a2fce65aaaf46f5f2666f9c`
- Exact privacy notice version for explicit AI opt-in: `9cc23c5da5acff2413f2ff92edfc4b6b2f6d7cae`, `426c45d42c4c62576d4a0ce3bba98db7903e9db6`, `96ebb13f1ce0b19b7e4f36d5916b6f497c333586`, `decd4da89049257018c14aaf968f6aa23f02cd63`
- Reject non-finite AI budget configuration: `ecfd228967150c9607888d954803aad419d910cd`
