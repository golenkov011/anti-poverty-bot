# G467 — AI /ask and admin reconciliation migration boundary

Date: 2026-12-29
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: e192d57a5cd6bf2bd1c3ce3a8c8531c7b2443cda
Status: source-backed migration contract; documentation-only.
Related: G42, G181, G198, G203–G207, G214, G459–G466.
Scope: define the safe transition from current /ask and admin AI reconciliation helpers to AI_DISPATCH/AI_EVIDENCE/AI_DELIVERY without losing unresolved legacy reservations or double-counting costs. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

The current /ask flow is not safe to migrate by simply replacing the storage calls one at a time. Its request state does not persist the provider invocation boundary:

- reservation creates a legacy ai_requests row in status reserved;
- dispatch authorization only checks consent, entitlement and that the row is still reserved;
- provider call then happens outside the transaction;
- successful settlement uses a separate legacy helper;
- any provider exception leaves the reserve pending for manual reconciliation.

Therefore every legacy reserved row is ambiguous: it may be before dispatch, in-flight, accepted by provider or completed with a lost response. The database cannot distinguish those states.

**Do not auto-release, mark failed, synthesize a RUNNING ExternalOperation or silently adopt a legacy row as a new canonical operation.** Legacy reserved rows remain in their current conservative review path until exact evidence or an explicitly approved operator attestation resolves them.

New requests should cut over atomically to the AI_DISPATCH → provider call → AI_EVIDENCE → AI_DELIVERY sequence, with one canonical ExternalOperation and project-owned accounting. No dual write to old and new ledgers.

## 2. Current source behavior

### 2.1 Current legacy schema

- ai_requests: request_id, user_id, period, reserve_kopecks, status, created_at, settled_at, input_tokens, output_tokens, actual_cost_kopecks.
- ai_request_reconciliation_confirmations: request_id, admin_id, created_at, status, outcome, input_tokens, output_tokens, actual_cost_kopecks.
- ai_usage: (user_id, period), request_count, input_tokens, output_tokens, cost_kopecks.

There is no persisted provider operation ID, model/pricing version, authorization version snapshot, invocation-start timestamp, durable provider result evidence or canonical ExternalOperation ID in the legacy request row.

The ai_usage row combines user quota and cost aggregation. It is not a project-owned immutable accounting ledger.

### 2.2 Current /ask sequence

1. USER_DATA UoW reads current privacy consent, AI consent, paid entitlement and completed profile under the Authorization Fence.
2. The handler builds a summary and estimates reserve.
3. USER_DATA UoW reserves through the legacy AI consent capability. It updates ai_usage and inserts ai_requests with status reserved.
4. A second USER_DATA UoW checks consent, entitlement and that the request remains reserved. It does not write an invocation marker.
5. The provider adapter is called outside the transaction.
6. On success, settle_ai_request_by_id() directly updates ai_usage and ai_requests without Authorization Fence or ExternalOperation.
7. A further USER_DATA UoW checks whether answer delivery is still permitted.
8. The handler sends the answer directly through Telegram.

On provider exception, the handler keeps the reserve and asks the user not to retry immediately. This is conservative, but no exact provider operation evidence is persisted.

### 2.3 Current admin reconciliation

- The queue lists legacy rows whose status is reserved.
- Prepare locks the exact request and creates/reopens a two-step confirmation.
- Claim changes the confirmation to processing with an operator-entered outcome and usage/cost.
- Reconcile locks the request, confirmation and ai_usage; it changes the usage aggregate and closes the request/confirmation.
- These operations open direct storage transactions and do not acquire Authorization Fence.
- The current confirmation records admin ID and entered outcome/usage, but no durable provider receipt ID or independently verifiable provider evidence.

The handler authenticates the admin before calling the functions. That does not replace the missing user lifecycle fence inside the transaction.

## 3. New /ask target flow

### T0 — read context

Use a short USER_DATA read UoW:
1. lock Authorization Fence;
2. capture authorization version;
3. verify privacy consent, AI consent and paid entitlement;
4. read only the required financial context;
5. commit.

The context snapshot is in-memory only. Do not persist the question, answer or financial profile in the AI accounting journal.

### T1 — reserve

Use AI_DISPATCH UoW:
1. lock the same user's Authorization Fence first;
2. require the captured authorization version to still match the T0 snapshot; if it changed, discard the snapshot and restart authorization/context read;
3. re-check current consent, lifecycle and entitlement;
4. acquire the global provider/model/period budget serialization resource;
5. reserve user quota under the final O203-06 policy;
6. create/resolve one stable AI request identity;
7. prepare exactly one canonical AI ExternalOperation;
8. append one project reservation event and update the project budget projection;
9. commit once.

If a retry occurs before T2, resolve the same logical reservation or explicitly expire it only with durable proof no provider invocation started. Do not create another operation because a Telegram update or handler retry happened.

### T2 — invocation-start marker

Use a second AI_DISPATCH UoW:
1. lock the same Authorization Fence first;
2. verify the exact authorization version and current consent/lifecycle;
3. lock exact request then exact ExternalOperation;
4. verify PREPARED/CLAIMED state, lease/fencing version and no existing invocation marker;
5. persist RUNNING, minimal provider/model/pricing version and invocation-start evidence;
6. append operation audit;
7. commit.

Only after commit may the handler call the provider.

If revoke/close commits before T2, T2 must fail and the provider must not be called. If T2 commits first, the operation is potentially billable and its minimal evidence must survive later revoke/close.

### N — provider call

Call the provider outside all transactions and locks. The adapter should return a typed result:
- confirmed usage with provider/model/pricing identity and authoritative token/cost evidence;
- authoritative no-charge/not-started result;
- ambiguous/unknown result.

The current tuple of answer, token counts and cost is not sufficient as a durable evidence contract by itself. A provider request ID may be used for reconciliation only under a separately approved minimal retention policy; never place raw provider IDs in generic fingerprints.

### T3 — accounting completion

Use AI_EVIDENCE UoW:
1. lock the retained user's Authorization Fence first, even if dispatch is blocked;
2. acquire the same global budget period resource;
3. lock exact request → optional reconciliation confirmation → exact ExternalOperation;
4. verify durable T2 marker and typed provider evidence;
5. append exactly one usage/no-charge/UNKNOWN accounting event;
6. update project bucket and user quota projection atomically under their separate policies;
7. transition ExternalOperation with exact expected state/fencing version;
8. commit.

A blocked fence allows only this exact evidence-only completion. It does not allow new request creation, dispatch, consent restoration, entitlement changes or answer delivery.

### T4 — answer delivery

Use AI_DELIVERY UoW:
1. lock fence first;
2. re-check current privacy/AI consent, lifecycle and exact settled request;
3. claim one delivery attempt if the durable delivery capability is approved;
4. commit;
5. send Telegram outside transaction;
6. record confirmed or UNKNOWN delivery.

If revoke/close wins before delivery authorization, do not send the answer. Delivery uncertainty must not cause another provider call.

## 4. Legacy request classification at cutover

### 4.1 Legacy status = reserved

Treat as unresolved/UNKNOWN for cost exposure, regardless of age.

- Do not mark failed based on process restart, elapsed time, missing logs, missing provider history or account deletion.
- Do not synthesize an ExternalOperation with RUNNING status to make the new system appear complete.
- Do not create a new provider operation or reissue the question.
- Do not release the reserve without authoritative proof the provider did not accept the request.
- Preserve the existing request and confirmation until reconciliation or a separately approved retention action.
- If the user fence is blocked, only the exact evidence-only reconciliation path may proceed.

The current admin flow may be retained temporarily as a legacy operator path, but it must be visibly labeled as operator attestation, not provider-verified evidence. Moving it to AI_EVIDENCE is a separate approved source change.

### 4.2 Legacy status = settled

- Preserve historical terminal status and recorded values.
- Do not replay old cost into the new project bucket unless an authoritative migration source and exact idempotency key are approved.
- Do not infer missing cost or provider model from current configuration.
- Mark migration provenance as legacy only if a future schema/retention decision approves such metadata.

### 4.3 Legacy status = failed

- Preserve the terminal legacy record.
- Do not assume it means provider confirmed no charge; old failure may have been written by the handler's local dispatch-denial path.
- Do not convert to a canonical no-charge event without proof of which code path produced the failure.

### 4.4 Missing/deleted legacy row

Absence is not proof of no provider call or zero cost. If the operation cannot be correlated to retained evidence, classify as unresolved/manual review. Never recreate the request from a prompt or guessed metadata.

## 5. Admin reconciliation target

The admin workflow remains two-step but changes its evidence contract.

### Prepare
- Handler authenticates admin.
- AI_EVIDENCE UoW locks Authorization Fence first.
- Resolve one exact existing legacy or canonical request.
- Lock request before confirmation.
- Do not expose prompt, answer or financial profile.
- If fence is blocked, only allow exact evidence completion; do not allow dispatch or user-data reads.

### Claim
- Claim one confirmation with admin identity and an immutable evidence kind.
- Distinguish:
  - provider-verified receipt;
  - operator attestation based on manual provider console inspection;
  - ambiguous/conflicting evidence.
- Operator attestation must never be displayed or stored as provider verification.
- Claim does not itself settle quota or global spend.

### Reconcile
- Re-lock fence → request → confirmation → ExternalOperation → accounting resources in the G463 order.
- Verify claim ownership, exact outcome, immutable usage/cost values and operation state.
- Append one accounting event and update the project bucket once.
- No provider call, refund, entitlement change or answer delivery occurs in this command.
- Conflicts or missing proof remain NEEDS_REVIEW.

## 6. Cutover strategy

1. Keep current legacy /ask path unchanged until AI_DISPATCH, AI_EVIDENCE and AI_DELIVERY have real SQLite adapters and focused tests.
2. Implement and verify the new flow behind a server-side route/config gate that fails closed when any required capability is missing. Do not use a client-supplied flag.
3. New requests go only to the new canonical request + ExternalOperation + project accounting path. No dual writes.
4. The legacy admin queue remains read-only for identifying legacy reserved rows; no automatic conversion.
5. Resolve legacy reserved rows one at a time with evidence. Preserve settled/failed history.
6. Once no new legacy rows can be created and the queue is empty or explicitly retained under policy, remove old /ask settlement/reconciliation callsites in a separate reviewed change.
7. Keep legacy helper definitions until all runtime, test, maintenance and scheduled callsites are migrated.
8. PostgreSQL remains disabled for this flow until real adapters and independent-connection parity tests exist.

No schema/backfill is approved by this document.

## 7. Required test cases before implementation can be accepted

- T0 snapshot version changes before T1: old snapshot rejected; no reservation/provider call.
- Two identical T1 retries: one request, one ExternalOperation, one reservation.
- Two concurrent different-user T1 requests at global budget boundary: no overrun.
- Revoke wins before T2: marker rejected and provider call count remains zero.
- T2 wins before revoke: exact operation evidence retained; T3 can complete evidence only.
- Provider success + T3 commit failure: no answer sent; reserve/UNKNOWN exposure preserved for reconciliation.
- Provider timeout after possible acceptance: UNKNOWN; no automatic release or retry.
- Provider authoritative no-charge: one release event only.
- Duplicate provider evidence: one settlement event only.
- Admin attestation vs provider receipt: different evidence type and audit.
- Admin reconciliation racing with revoke/close: fence-first order; no new dispatch or answer delivery.
- Missing/deleted legacy request: no synthetic NO_EFFECT or zero-cost record.
- Legacy reserved row: never auto-released at cutover.
- T3 blocked fence: exact evidence settlement only; no consent/entitlement/delivery changes.
- T4 revoke before authorization: answer suppressed; no provider retry.
- T4 Telegram ambiguous send: delivery UNKNOWN; no provider call repeated.
- SQLite and PostgreSQL independent-connection parity before enabling PostgreSQL.

Tests are not authored or run by this document.

## 8. Open gates

- O203-06 user quota semantics.
- D-05/O-113 purpose, linkage and retention.
- Provider evidence source and pricing/model version.
- AI ExternalOperation domain, identity/fingerprint allowlist and additive schema version.
- Project bucket/event schema and migration/backfill provenance.
- Answer payload retention and Telegram delivery UNKNOWN semantics.
- Exact legacy reserved row reconciliation evidence and legal treatment.
- PostgreSQL capability adapters and independent-connection tests.

## 9. Non-actions

No application source, tests, SQL, schema or migrations changed. No tests, compile, lint or Actions were run. No SQLite/PostgreSQL/Neon database was opened. No AI provider or Telegram API was called. No production, service, PR, merge or deployment action was performed.

**Conclusion:** the safe migration is a clean cutover for new requests plus conservative one-by-one reconciliation of legacy reserved rows. The old request state cannot tell us whether the provider call began, so any automatic adoption or release would manufacture evidence the system does not have.
