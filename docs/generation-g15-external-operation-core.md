# G15 — pure external-operation lifecycle core

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`

## 1. Added implementation

- `external_operation.py` — pure immutable envelope/record, operation domains, state machine, lease and fencing checks, explicit unknown-outcome reconciliation.
- `tests/test_external_operation.py` — 17 test functions for domain scope, lease ownership, stale fencing, expired-lease recovery, unknown outcomes, explicit reconciliation and cancellation safety.

Source has no DB, Telegram, AI provider, network or filesystem calls. It imports only Python standard library and existing `generation_models.py`.

## 2. Domain separation

- PRODUCT operations require `user_id + generation_id`.
- PAYMENT operations require `user_id` and explicitly reject `generation_id`; payment identity/locks remain separate.
- OPERATIONAL operations may be global or user/generation-associated, but the two user-scope fields must be supplied together.
- Provider reference is represented as a SHA-256 digest in the generic envelope; raw charge IDs, user prompts, financial answers, credentials and tokens must not be copied into generic fingerprints/logs.

## 3. State machine

`prepared → claimed → running → succeeded`

Alternative outcomes:
- `claimed/running → retryable_failure` only when caller knows the external effect did not happen or is safely retryable;
- `claimed/running → unknown` when provider outcome cannot be established;
- `claimed/running → needs_review` for conflicting evidence;
- `unknown/needs_review → succeeded` or `retryable_failure` only with explicitly verified external evidence;
- `prepared/retryable_failure → claimed` for a new attempt with a new lease token and incremented fencing version;
- `prepared/retryable_failure → cancelled` before an external call is claimed.

UNKNOWN cannot be automatically claimed again. Expired CLAIMED/RUNNING leases are explicitly converted to UNKNOWN (never directly to retryable); reconciliation is a required explicit step. A stale/expired lease or mismatched fencing version cannot start or finalize work. Cancellation is limited to PREPARED or confirmed RETRYABLE_FAILURE; claimed/running/unknown work cannot be cancelled as if no external effect occurred.

## 4. Important implementation limits

- This is a pure domain core, not a durable journal or distributed lock.
- Lease expiry alone does not prove that the external operation did not happen.
- The caller/reconciler must provide trustworthy evidence before moving UNKNOWN to retryable_failure.
- No provider idempotency key is assumed or fabricated.
- No production code, Telegram/AI integration, DB schema, adapter or worker has been changed to use this core yet.
- Generic PAYMENT envelopes are deliberately not tied to product generations; a separate cross-domain handoff policy is still required.

## 5. Verification status

Files were written and then fetched back from the target branch. Final source blob SHA: `1802e26b59802a3f02729f3166a5a8fcf625c2e8`; test blob SHA: `a9f95f5c5a89eb74a88e0fe55c1102e3fee179d4`. The test file contains 17 test functions. Tests were authored but not executed due the existing test/Actions permission gate. No runtime, DB, DDL, migration, Telegram/AI API, production or deployment was run.


Дополнительная safety-проверка: истечение lease переводит операцию в UNKNOWN; оно не доказывает, что запрос не был принят внешним сервисом. Отмена разрешена только для PREPARED или подтверждённо RETRYABLE_FAILURE. Проверки частично заполненной lease и lease-полей вне CLAIMED/RUNNING добавлены в модель и тесты.
