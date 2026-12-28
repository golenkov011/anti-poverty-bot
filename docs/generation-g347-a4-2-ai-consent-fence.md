# Generation G347 — A4.2 purpose-bound AI consent and request reservation

Date: 2026-12-28

## Scope

This increment closes the AI-consent race between a separate consent read and durable AI request reservation. It is source-code and test only on the active integration branch.

## Design

- The existing `ai_consents` row is the purpose-specific AI consent fence: row present means explicit AI consent is active; row absent means revoked.
- This fence is deliberately separate from the general `user_authorization_fences` state. Revoking AI consent does not block payment, reminders, or other non-AI product operations.
- AI consent operations are exposed through a narrow `UserDataAIConsentCapability` inside the USER_DATA UoW. The same user's existing Authorization Fence must be locked first to preserve the established lock order.
- SQLite is the only implemented adapter for this capability. PostgreSQL remains fail-closed until its own adapter and concurrency tests are separately implemented.

## Implemented

- `set_ai_consent` stores explicit AI consent only if the general fence is unblocked and privacy consent exists.
- `revoke_ai_consent` deletes the AI-consent row atomically without changing the general Authorization Fence.
- `reserve_ai_request` checks, in one transaction:
  - general Authorization Fence is present and unblocked;
  - exact current privacy-consent version exists;
  - explicit AI-consent row exists;
  - active paid subscription has not expired;
  - per-user request quota, global request quota and monthly ruble budget allow the reservation.
- The same transaction inserts the durable `ai_requests` reservation and updates `ai_usage`.
- `authorize_ai_dispatch` performs a second consent, entitlement and reservation check immediately before the provider call.
- `/ai_consent`, `/ai_revoke`, and `/ask` use the purpose-bound capability for consent writes, quota reservation and dispatch authorization.
- If the final dispatch authorization fails, the provider is not called and the known-not-dispatched reservation is released through the existing AI request finalizer.

## Dispatch boundary

The final `authorize_ai_dispatch` transaction commit is the dispatch authorization linearization point. A revocation committed before that point prevents the provider call. A revocation committed after that point cannot recall a request already authorized/in flight; no database transaction is held open across the provider network call. The next increment (A4.3) adds a fresh consent check after the provider returns and before the answer is delivered to Telegram.

## Tests authored

New file: `tests/test_ai_consent_uow.py`.

Nine test functions cover fifteen execution cases:
- missing AI consent, missing privacy consent, blocked general fence and missing entitlement;
- atomic AI reservation plus usage aggregate;
- AI-only revoke does not block the general fence or later product access;
- explicit AI consent can be recorded only with privacy consent;
- dispatch denied after AI revoke;
- quota and budget fail-closed behavior;
- same-user fence lock order;
- dispatch denied after paid entitlement expires;
- consent cannot be restored while the general fence is blocked.

Tests were authored but not executed.

## Verification and limitations

- No local checkout/test runtime was available during this increment.
- GitHub Actions was not run; the previously exhausted Actions quota must be checked after its reset.
- No PostgreSQL adapter, DDL, schema migration, database connection, production setting, Telegram API call, provider call, merge or deployment was performed.
- Legacy low-level storage helpers remain for compatibility; the three user-facing AI consent/request paths in `commercial.py` now use the UoW capability.
- AI answer delivery after provider completion is not yet rechecked here; that is the next A4.3 increment.

## Commits

- Regression tests first: `d42e28a465fa860fe9b0aec5b172518a125beb06`
- AI capability contract: `7a1aaf31f9ffccdb20892acfea1f1ad19dffb94d`
- UoW manager validation: `4c51e3c933a7c5af66c206e485f37e894ca27cc9`
- SQLite AI capability: `eab7e4c66edbdf4a282b944d6b0b25f35d7415db`
- SQLite capability wiring: `010a20e34039942ebd215ff5008ecb4e3879d3c1`
- AI command and request integration: `c4e407afdd4a4fe29febcce59333423087771b17`
- Dispatch entitlement check: `56600c1fefcf83230f0dd0ca64394909fd8d41b4`
- Handler dispatch timestamp: `a7fba35f3f3f4ebffceefd366a5f130b4b8b45b2`
- UoW AI consent preflight: `88c3b8fe96cad768c631ab9ffa060ba2f3508c7a`
- Additional regression tests: `385f3a4c0ec5465a84439e78a341300277fc7e5f`


## Follow-up contract corrections

The final implementation also includes the explicit `UserDataCapabilitySet.ai_consent` field and the composed UoW exposure/validation, with the dataclass boundaries preserved:
- Capability-set field: `f94524b47d2feec7489fecf4fb5585c6cc2047d9`
- Manager composition: `8f5ce9a07cc8ca688217168b581870b662e87da2`
- Dataclass decorator placement correction: `4fc84cac87775d928a2fce65aaaf46f5f2666f9c`
- Exact privacy notice version on opt-in: `9cc23c5da5acff2413f2ff92edfc4b6b2f6d7cae`, `426c45d42c4c62576d4a0ce3bba98db7903e9db6`, `96ebb13f1ce0b19b7e4f36d5916b6f497c333586`, `decd4da89049257018c14aaf968f6aa23f02cd63`
