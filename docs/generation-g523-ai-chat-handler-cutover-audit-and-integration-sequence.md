# G523 — AI chat handler cutover audit and safe integration sequence

Status: SOURCE AUDIT ONLY. No handler, runtime, provider, quota, schema, database, or production configuration changes in this increment.

## 1. Finding

The AI chat handler in `commercial.py` is still wired to the legacy AI request ledger and is not yet using the approved HMAC identity / ExternalOperation contracts. The new contracts from G519/G520/G521 are currently isolated foundations.

This is an important release boundary: do not switch the handler to the new operation factory alone. The factory only prepares a typed envelope and HMAC aliases; it does not persist them, reserve a durable project budget, lock the authorization fence, or create a RUNNING marker.

## 2. Current handler flow

The current handler performs these actions:

1. Reads the user's active subscription and financial profile.
2. Builds a summary from the diagnostic profile.
3. Redacts and bounds the question.
4. Estimates a maximum cost using the configured model tariff.
5. Reserves quota/cost and inserts an `ai_requests` row through `USER_DATA`.
6. Opens another `USER_DATA` transaction and calls `authorize_ai_dispatch`.
7. Calls `answer_financial_question` outside the transaction.
8. Settles through `settle_ai_request_by_id`, which uses a separate storage transaction.
9. Rechecks consent and settled status before sending the answer.

The check in step 6 is not a durable invocation marker. A crash after it commits but before the provider call, or a timeout after the provider accepted the call, cannot be distinguished safely by the current request row alone. The random request ID also means a repeated Telegram update can reserve a second request.

## 3. Concrete integration gap

The new identity builder already supports a stable HMAC identity derived from:
- Telegram user ID;
- Telegram chat ID;
- Telegram message ID.

The commercial handler has access to a Telegram `Message`, so the stable identity can be derived at the handler boundary without placing raw identifiers in the alias table. The user question, profile summary, provider response, and credentials must remain outside the identity.

The new pure `prepare_ai_external_operation` factory can create a typed AI operation envelope and aliases, but the current SQLite repository is deliberately PAYMENT-only. Its methods enforce PAYMENT domain and payment lock ownership. Reusing it for AI would violate its capability boundary.

The current schema manifest is v6 and its three ExternalOperation domain constraints do not admit AI. Therefore runtime persistence cannot be added safely until the v7 schema migration is authored and tested.

## 4. Required new transaction boundary

Introduce a dedicated `AI_DISPATCH` purpose, not an extension of generic `USER_DATA` and not a PAYMENT purpose.

Its final capability set must be purpose-minimal and include:
- Authorization Fence lock and current fence snapshot;
- privacy-consent authorization;
- AI-consent and paid-entitlement authorization;
- AI ExternalOperation repository (AI domain only);
- durable per-user quota reservation;
- project-wide budget reservation and append-only project accounting;
- explicit prepare / claim / RUNNING / settle / UNKNOWN / reconcile transitions.

The caller-owned UoW must make the order enforceable:
1. open write transaction;
2. lock Authorization Fence for the same user;
3. validate current privacy consent, AI consent, and paid entitlement;
4. resolve all retained HMAC aliases and compare fingerprint;
5. create or return the single durable operation;
6. atomically reserve quota and project budget;
7. commit the PREPARED state;
8. in a separate fenced UoW, claim and persist RUNNING before returning permission for provider I/O.

The provider call must occur only after the RUNNING commit succeeds. Any failure after that commit is UNKNOWN unless trusted evidence proves no request was sent. A repeated Telegram update must resolve to the same operation and must never trigger a second provider call while the first outcome is uncertain.

## 5. Lifecycle integration

Current lifecycle deletion removes `ai_usage` and `ai_requests`. A future AI operation must not be stored only in those deletable rows.

On AI consent revoke:
- prevent any new AI dispatch by deleting AI consent;
- delete the user's AI identity aliases in the same transaction;
- anonymize any retained AI operation user link only after the operation is in a safe terminal/review state; a RUNNING operation must not lose the linkage required for safe recovery.

On account close / privacy deletion:
- remove AI user content and account linkage;
- retain only minimal external-operation evidence;
- keep the retention duration unselected pending the separate legal/privacy decision;
- do not delete or rewrite immutable operation audit events.

## 6. Implementation order

1. Author and test SQLite schema v7; preserve all v6 data, reminder foreign keys, indexes, triggers, and migration receipts.
2. Implement a dedicated SQLite AI ExternalOperation repository. Do not reuse the PAYMENT repository.
3. Add AI_DISPATCH purpose, backend session capability, and composed UoW; fail closed if any capability is missing.
4. Add durable project budget bucket / append-only accounting and per-user quota semantics, with concurrency/race tests.
5. Add AI invocation marker and fenced state transitions.
6. Integrate the handler with stable `message.from_user.id + message.chat.id + message.message_id` identity.
7. Replace legacy reservation/settlement path only after the new path passes focused and full tests.
8. Preserve existing operator reconciliation evidence; add an explicit migration/reconciliation plan for any legacy `ai_requests` still pending before cutover.

## 7. Required test coverage

- Duplicate Telegram update resolves to one operation and one reservation.
- Same identity with a different provider/model fingerprint fails closed.
- Concurrent duplicate updates cannot create two operations or reserve quota twice.
- AI dispatch is rejected when fence is blocked, privacy consent is stale/missing, AI consent is absent, or paid entitlement expired.
- RUNNING is committed before provider I/O; no provider call happens if commit fails.
- Timeout / unknown outcome is not automatically retried.
- Consent revoke races with preparation and RUNNING transition are serialized by the same fence.
- Lifecycle deletion removes aliases and user content without deleting immutable technical evidence.
- A running/unknown operation remains recoverable and is not anonymized prematurely.
- Global budget remains enforced after deleting per-user `ai_usage` rows.
- Full existing Python suite remains green; focused contract tests alone are insufficient.

## 8. Source files reviewed

- `commercial.py` — live AI chat handler and current preflight / dispatch / settlement flow.
- `ai_assistant.py` — provider call and token/cost calculation.
- `ai_request_identity.py` — stable HMAC identity builder.
- `ai_external_operation.py` — pure AI ExternalOperation factory.
- `external_operation.py` — shared operation domain and envelope contracts.
- `sqlite_payment_capabilities.py` — PAYMENT-only ExternalOperation repository and capability builder.
- `sqlite_user_data_capabilities.py` — current AI consent, reservation, lifecycle deletion.
- `transaction_uow.py`, `transaction_manager.py`, `sqlite_transaction_session.py` — transaction purpose/session boundaries.
- `migrations/sqlite_manifest.json` and v1/v3 schema artifacts — current schema v6 and ExternalOperation constraints.

## 9. Explicit non-goals

This audit does not enable AI, change the provider, configure credentials, alter model/tariffs/quotas/budget, call a provider, modify a database, apply a migration, change production settings, merge, deploy, or claim commercial readiness.
