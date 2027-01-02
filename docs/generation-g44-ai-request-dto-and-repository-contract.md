# G44 — AI request DTO, repository/UoW и канонический lifecycle contract

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: архитектурная спецификация интерфейсов; owner review required; implementation blocked by G34 and D-02/D-03/D-05/D-08/D-09/D-10.

## 1. Назначение и границы

G44 переводит выводы G41 (AI lifecycle), G42 (global provider accounting) и G43 (caller inventory) в единый контракт типов, команд, результатов и repository/UoW.

Цель — не просто заменить функции `begin_ai_request` и `settle_ai_request_by_id`, а определить одну логическую операцию AI-запроса, которая согласованно связывает:
1. immutable пользовательский контекст и поколение данных;
2. доказательство актуального primary privacy consent и отдельного AI consent;
3. entitlement и generation-scoped quota;
4. глобальный лимит расходов провайдера;
5. AI request ledger;
6. external side-effect journal;
7. provider usage evidence и reconciliation;
8. окончательный delivery fence перед Telegram.

G44 — design-only. Он не разрешает реализацию до owner review G34 и требуемых D-решений. Не изменять production handlers/storage, не создавать DDL или migrations, не удалять legacy API.

## 2. Основание и исходные ограничения

Проверенные исходные контракты:
- `UserDataContext` в `generation_models.py`: immutable `user_id`, `generation_id`, `generation_no`, primary `consent_version`, aware `captured_at`.
- `ExternalOperationEnvelope` в `external_operation.py`: stable UUID `operation_id`, domain, operation_type, provider, fingerprint, created_at, scope and optional opaque external reference hash.
- `ExternalOperationRecord`: status, attempts, fencing_version, lease owner/token/expiry.
- Current `begin_ai_request(user_id, user_limit, reserve_kopecks, period)` reserves monthly aggregate and creates a string request_id, but has no generation/consent context.
- Current `ai_requests` terminal lifecycle supports reserved/settled/failed; no proven durable UNKNOWN lifecycle integrated with provider call.
- Current consent projection is mutable and keyed only by user_id.
- Current global spend derives from user-owned `ai_usage`; account deletion/privacy revoke can erase source rows.
- Current provider adapter does not receive request_id/operation_id; no idempotency guarantee is established.
- PostgreSQL admin prepare/claim/reconcile parity is not demonstrated by current tests.
- G34 aggregate lifecycle/procedure proposal remains owner-review prerequisite.

The above are current source observations, not an assertion that production has suffered a failure.

## 3. Canonical domain identifiers

One logical user-visible AI attempt has:
- `operation_id: UUID` — canonical stable identity for one logical external provider attempt and its external-operation journal record.
- `ai_request_id: UUID` — stable AI ledger identity. Preferred v2: same UUID value as operation_id, represented as a separate typed field at boundaries; legacy string IDs remain readable during migration.
- `quota_entry_id: UUID` — idempotent identity of one generation-scoped user quota reservation/consumption.
- `accounting_entry_id: UUID` — unique immutable global accounting event identity.
- `provider_event_key: str | None` — stable provider usage/charge identity only where authoritative provider evidence supports it.
- `consent_evidence_id: UUID` — immutable grant/revoke evidence identity; not a mutable row timestamp.
- `delivery_id: UUID` — stable intent for one Telegram answer delivery.

Identifiers must not embed Telegram user IDs, prompt text, financial values, or other personal data. Do not generate a new operation_id for retries/reconciliation of the same provider attempt. A genuinely new provider attempt requires a new operation_id and an explicit policy decision about prior UNKNOWN exposure.

## 4. Proposed immutable DTOs

The following are interface contracts, not source declarations yet.

### 4.1 Consent evidence and authorization snapshot

`AiConsentEvidence`:
- `consent_evidence_id: UUID`
- `user_id: int` (only in protected product/consent bounded context)
- `generation_id: UUID`
- `scope: "primary_privacy" | "ai_processing"`
- `policy_version: str`
- `decision: "granted" | "revoked"`
- `effective_at: aware datetime`
- `source: approved enum` (e.g. explicit user action)
- `evidence_fingerprint: SHA-256`

Append-only evidence; no silent overwrite. The current effective consent is a projection derived from ordered evidence. A revoke must be serialized through the same per-user lifecycle fence as reservation and final delivery. Exact evidence contents, retention and lawful basis require D-03/D-09/D-10 approval.

`AiAuthorizationSnapshot`:
- immutable `UserDataContext`
- `ai_consent_evidence_id`
- `ai_policy_version`
- `entitlement_reference` (opaque internal reference)
- `tariff_code` and `tariff_version`
- `quota_period`
- `captured_at`

It is an in-memory authorization snapshot; only approved opaque references/fingerprints may be persisted. It must not contain prompt, answer, profile, credentials or payment secrets.

### 4.2 Request command

`BeginAiRequestCommand`:
- `operation_id: UUID`
- `authorization: AiAuthorizationSnapshot`
- `provider_route: str` and `pricing_version: str`
- `reserve_kopecks: int > 0`
- `user_quota_limit: int > 0`
- `max_input_tokens: int > 0`
- `max_output_tokens: int > 0`
- `request_fingerprint: SHA-256` over non-sensitive stable policy/operation metadata only
- `requested_at: aware datetime`

Prompt and user financial summary are passed only to the provider execution boundary in memory. They must not be stored in this command's durable journal, fingerprint, logs or audit events.

### 4.3 Reservation result

`AiReservation`:
- `operation_id`
- `ai_request_id`
- `quota_entry_id`
- `external_operation_id`
- `accounting_reservation_entry_id`
- `user_context_fingerprint`
- `provider_route`
- `pricing_version`
- `reserved_kopecks`
- `quota_period`
- `status`
- `created_at`

The result confirms all required reservations/records committed. If any bounded context fails, no partial success may be returned. If a single DB transaction cannot span the required writes, an explicitly specified durable saga must provide exact compensation and UNKNOWN handling; sequential commits must not be described as atomic.

### 4.4 Provider outcome

`AiProviderOutcome` is an in-memory result:
- `operation_id`
- `outcome: "success" | "known_no_charge" | "unknown"`
- `input_tokens: int >= 0 | None`
- `output_tokens: int >= 0 | None`
- `actual_cost_kopecks: int >= 0 | None`
- `provider_event_key: str | None`
- `provider_evidence_fingerprint: SHA-256 | None`
- `provider_request_reference_hash: SHA-256 | None`
- `completed_at: aware datetime`

No raw provider request/response, prompt, answer, API key, or full provider reference is written to generic operation audit. Provider evidence required for accounting is stored only in the separately approved restricted accounting/evidence boundary.

Rules:
- success requires enough evidence to settle actual usage, or a separately approved provisional state;
- known_no_charge requires authoritative proof that no charge occurred;
- timeout/disconnect after request may have been sent is unknown, not failed;
- unknown keeps conservative exposure and blocks blind retry.

### 4.5 Final delivery intent

`AiDeliveryIntent`:
- `delivery_id`
- `operation_id`
- `user_id` and `generation_id` in protected product scope
- `answer_fingerprint` only; no answer text
- `target_chat_reference` in protected messaging boundary
- `status: "prepared" | "sending" | "delivered" | "delivery_unknown" | "cancelled"`
- `fencing_version`
- `created_at`, `updated_at`

The answer itself remains transient in process memory until Telegram delivery. Whether encrypted short-lived answer persistence is needed for reliable retries is an unresolved D-08 decision; G44 does not authorize it. A delivery timeout is DELIVERY_UNKNOWN; it must not rerun provider generation or financial settlement.

## 5. Canonical state model

AI request ledger v2 proposes these states:

| State | Meaning | Allowed next states |
|---|---|---|
| RESERVED | user quota + global budget reserve committed; provider not yet claimed | PROVIDER_STARTED, RELEASED_KNOWN_NOT_SENT, NEEDS_REVIEW |
| PROVIDER_STARTED | external operation claimed and provider call may begin | SETTLED, RELEASED_KNOWN_NO_CHARGE, UNKNOWN, NEEDS_REVIEW |
| SETTLED | authoritative usage accounted and quota settled | terminal |
| RELEASED_KNOWN_NOT_SENT | evidence proves provider request was not sent | terminal |
| RELEASED_KNOWN_NO_CHARGE | authoritative evidence proves no charge | terminal |
| UNKNOWN | provider may have processed/charged; conservative exposure retained | SETTLED, RELEASED_KNOWN_NO_CHARGE, NEEDS_REVIEW |
| NEEDS_REVIEW | identity, evidence, amount or state mismatch | only explicit evidence-backed reconciliation |
| CANCELLED_BEFORE_START | request cancelled before external claim; reservation released atomically | terminal |

Do not map current legacy `failed` automatically to RELEASED_KNOWN_NO_CHARGE. Existing failure may mean a known local failure, provider rejection, timeout or unknown network outcome; classify only with evidence. Legacy rows with ambiguous status require quarantine/review under an owner-approved migration policy.

The external-operation journal remains authoritative for lease/fencing and UNKNOWN side-effect execution. AI request ledger remains authoritative for AI request/quota/accounting linkage. Neither journal substitutes for the other.

## 6. Repository and Unit-of-Work interface proposal

One application-facing `AiRequestCoordinator` is the only future orchestration entry point. Handlers must not call storage functions directly.

### 6.1 Repository ports

`AiConsentRepository`:
- `append_consent_evidence(event)`
- `get_effective_consent(context, scope)`
- `get_consent_evidence(evidence_id)`

`AiRequestRepository`:
- `insert_reserved_request(reservation)`
- `get_request_for_update(operation_id)`
- `compare_and_set_request(operation_id, expected_status, expected_version, replacement)`
- `list_unresolved_requests(cursor, limit)`
- `append_request_audit(event)`

`AiQuotaRepository`:
- `reserve_quota(context, quota_entry_id, period, limit)`
- `settle_quota(quota_entry_id, actual_usage)`
- `release_quota(quota_entry_id, evidence)`
- `get_quota_projection(context, period)`

`AiGlobalAccountingRepository`:
- `reserve_global_budget(operation_id, entry_id, provider_route, period, amount)`
- `append_usage_confirmed(entry)`
- `append_no_charge_confirmed(entry)`
- `move_reserve_to_unknown(entry)`
- `reconcile_unknown(entry, evidence)`
- `get_budget_projection(provider_route, period)`
- `verify_projection_against_events(provider_route, period)`

The global repository contract must not expose user_id, generation_id, prompt, answer or raw provider references. If reconciliation requires correlation to a product request, use a separately approved opaque mapping service/identifier under D-02/D-09; no direct user identity in global accounting rows.

`ExternalOperationRepository` continues to own prepare/claim/lease/finish/unknown/fencing/audit semantics from G15–G35. AI coordinator uses its exact contract; it does not duplicate lease state.

`AiDeliveryRepository`:
- `prepare_delivery(intent)`
- `claim_delivery(delivery_id, lease)`
- `compare_and_set_delivery(expected_status, expected_fencing_version, replacement)`
- `list_delivery_unknown(cursor, limit)`

### 6.2 UoW boundary

`AiRequestUnitOfWork` exposes the repository ports under one transaction boundary where supported:
- `consent`
- `requests`
- `quota`
- `global_accounting`
- `external_operations`
- `audit`

Required properties:
- one commit/rollback for reservation writes when all records share one transactional database;
- no network call inside UoW;
- explicit isolation/locking contract for SQLite and PostgreSQL;
- exact rowcount/CAS checks on every transition;
- rollback if any required insert/update/audit fails;
- stable lock order and per-user lifecycle mutex;
- no hidden environment lookup/default DB connection in adapter constructor;
- repository methods receive explicit immutable context/connection/UoW, never re-read active generation mid-operation.

If global accounting is isolated into a separate physical store, a single relational transaction cannot be assumed. The coordinator must instead persist a durable reservation saga with deterministic operation identity, compensating events and recovery rules before provider call. That alternative needs a separate design/owner decision; G44 does not choose cross-database distributed transactions.

## 7. Coordinator protocol

Proposed sequence:

1. Capture one immutable UserDataContext and current consent/entitlement snapshot at user-operation boundary.
2. Enter shared per-user lifecycle fence.
3. Validate generation ACTIVE, primary consent, AI consent, tariff entitlement, quotas and provider route.
4. Create stable operation_id and fingerprint.
5. In reservation UoW, atomically create quota reservation, AI request, external operation PREPARED and global budget reservation/event.
6. Commit; return AiReservation only after every required write is verified.
7. Claim external operation using lease owner/token/fencing; persist PROVIDER_STARTED before network call.
8. Exit DB transaction and lifecycle locks; call provider outside transaction.
9. Convert provider result to success/known_no_charge/unknown with evidence. Never infer no-charge from generic exception.
10. Settle or move reserve to UNKNOWN under global bucket lock and exact request/operation CAS. Preserve real cost even if user generation is closing/deleted.
11. Re-enter lifecycle fence for final delivery decision. Recheck exact generation, primary and AI consent evidence, entitlement policy and delivery cancellation semantics.
12. If allowed, persist delivery intent, send Telegram outside DB transaction, then mark delivered or delivery_unknown by exact lease/fencing CAS.
13. Reconcile UNKNOWN provider operations and delivery_unknown independently. Reconciliation never repeats provider call or financial calculation.

A revoke/delete racing with provider call must follow D-05. A revoke/delete racing with final delivery must follow D-08. Until approved semantics exist, fail closed and do not deliver an answer when the final authorization cannot be verified.

## 8. Lock order and concurrency

G41/G42 proposed global budget bucket → per-user lifecycle mutex → generation → consent → entitlement/quota → AI request → external operation → accounting rows. G44 clarifies:
- Global bucket lock is required only for transactions changing global reservation/settlement/unknown exposure.
- Revoke does not acquire global bucket lock unless it mutates a global balance.
- Operations requiring both domains follow one canonical order; no reverse acquisition.
- Provider network and Telegram network calls happen without DB locks/transactions.
- All lock acquisition, CAS, and retry semantics must be proven equivalent in SQLite BEGIN IMMEDIATE and PostgreSQL row/advisory locks.
- Lease expiry of a possibly sent provider operation becomes UNKNOWN, never auto-retry.
- A stale generation context cannot be refreshed silently from current user state; abort/restart only as a new explicit user operation with a new operation_id.

## 9. Error taxonomy and fail-closed behavior

Typed domain outcomes:
- `ConsentMissing`: no current explicit consent evidence.
- `GenerationClosed`: captured generation no longer accepts new work.
- `EntitlementInactive`: no paid AI entitlement.
- `UserQuotaExceeded`: per-generation quota exhausted.
- `GlobalBudgetUnavailable`: global budget exhausted/unconfigured/projection mismatch.
- `ProviderRouteUnavailable`: no approved provider/pricing version.
- `ReservationConflict`: duplicate operation identity with different fingerprint or already-reserved request.
- `ProviderOutcomeUnknown`: request may have reached provider; reserve retained.
- `AccountingEvidenceMismatch`: do not mutate balances; needs review.
- `DeliveryNotAuthorized`: final generation/consent/entitlement fence failed.
- `DeliveryOutcomeUnknown`: Telegram may have accepted message; reconcile delivery only.
- `StorageUnavailable` / `SchemaNotReady`: fail closed; no provider call.

No error path may:
- release unknown provider exposure;
- repeat provider call with same logical operation unless provider idempotency is documented and approved;
- send a response after final authorization fails;
- fabricate token/cost evidence;
- decrement global spend because user quota data was deleted;
- delete pending provider reconciliation identity during privacy deletion.

## 10. Legacy compatibility and migration

G43 established that legacy aggregate functions remain used by tests but have no direct production callsites in the scanned Python tree. Do not remove them yet.

Before removal:
1. owner confirms external/downstream API compatibility policy;
2. define versioned v1-to-v2 mapping; no invented operation_id for old aggregate-only rows;
3. migrate SQLite and PostgreSQL tests to generation-aware quota and global accounting event contracts;
4. replace old PostgreSQL concurrency test with a global bucket + user quota concurrency test;
5. add PostgreSQL admin reconciliation parity tests;
6. classify old `failed` and `reserved` rows; ambiguous in-flight rows go to review, not auto-release;
7. verify repository-wide references and migration rollback;
8. only then remove legacy functions and obsolete schema paths.

## 11. Acceptance criteria for later implementation

- Duplicate Begin command with same operation_id and same fingerprint returns the same reservation; changed fingerprint conflicts.
- Same operation cannot reserve twice or increment quota twice.
- Global budget remains correct after privacy revoke/account deletion.
- User quota is isolated by generation and tariff period.
- Revoke vs reservation serializes on shared lifecycle fence in SQLite and PostgreSQL.
- Revoke vs provider completion and revoke vs Telegram delivery follow approved D-05/D-08 semantics.
- Provider timeout after send becomes UNKNOWN; no blind retry and no reserve release.
- Authoritative provider usage settles once by provider_event_key/operation_id.
- Authoritative no-charge evidence releases once.
- Duplicate provider event is idempotent.
- Accounting projection equals immutable event replay; mismatch blocks new reservations.
- Global ledger contains no user_id/generation_id/prompt/answer/raw provider reference.
- Deleted product data cannot erase global usage or reconciliation identity.
- PostgreSQL admin prepare/claim/reconcile parity proven.
- Final delivery is fenced and idempotent under the approved Telegram duplicate policy.
- SQLite/PostgreSQL contract tests and fault-injection tests pass after explicit permission.
- Restore/replay preserves deletion tombstones and unknown provider exposures.

## 12. Owner decisions required before implementation

G44 cannot resolve the following by engineering inference:
- **G34:** approve lifecycle aggregate states, procedure graphs, skip rules, notification boundary and ambiguous legacy APPLIED handling.
- **D-02:** approve global accounting boundary, opaque correlation, access and retention.
- **D-03:** approve consent evidence model, AI consent scope and policy versioning.
- **D-05:** define in-flight provider call, unknown charge and revoke/delete semantics.
- **D-08:** define final delivery linearization, duplicate-send and transient answer retention.
- **D-09:** approve identifier/key custody, backup/restore and deletion replay.
- **D-10:** legal basis, controller/operator, retention, provider processors, consumer/tax obligations.

Until those decisions are explicitly approved, G44 is a proposal only. No source adapter, handler integration, DDL, migration or provider behavior change is authorized.

## 13. Verification and non-changes

- Source snapshots re-read on branch head `83308824591548a6930c0a2396e96ef3d086b611`.
- G41/G42/G43/G34, current generation/external operation models and AI storage/handler source inspected.
- G44 is documentation-only.
- No Python source, tests, imports, SQL or runtime behavior changed.
- No pytest/runtime tests or GitHub Actions were run.
- No SQLite/Neon/production DB connection, DDL, migration or backfill.
- No AI provider or Telegram API call.
- No Infrlo, production environment, secrets, deployment or PR workflow changes.
- PR #8 remains Draft/open/unmerged; branch topology unchanged.
