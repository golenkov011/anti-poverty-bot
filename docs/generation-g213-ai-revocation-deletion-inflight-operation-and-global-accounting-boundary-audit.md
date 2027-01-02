# G213 — AI revoke, account deletion, in-flight operation and global accounting boundary audit

**Status:** read-only static source audit  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Source baseline:**
- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `ai_assistant.py`: `09dde00bc9ecdabc917d8b17958996670fce72e0`
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9`
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`

**Non-actions:** no source/test/schema/migration changes; no compile or test execution; no Actions, DB/Neon, provider/Telegram API, production, deployment, merge or PR workflow changes.

## 1. Executive conclusion

The current AI path has a durable reservation record, but it does not yet have a durable invocation-start boundary or an independent project-owned accounting record. Consent revocation and account deletion can erase the reservation and its reconciliation metadata while a provider call may still be running or may already have been accepted. The global monthly ceilings are calculated from user-owned `ai_usage` rows, so deleting those rows can also lower the project's recorded usage.

These are source-confirmed structural gaps. This audit does not claim that a live provider request was lost or that a billing discrepancy has occurred.

## 2. Current AI request path

The inspected `commercial.py` /ask path performs the following sequence:

1. Validates the user's current privacy consent, active subscription, AI consent, provider configuration and relevant request constraints.
2. Selects the plan quota and uses `utc_now().strftime("%Y-%m")` as `reservation_period`.
3. Calls `begin_ai_request(user_id, limit, reserve_kopecks, reservation_period)`.
4. The storage function atomically checks global monthly request/cost ceilings and per-user request count, increments `ai_usage`, and inserts `ai_requests(status='reserved')`.
5. Calls `answer_financial_question(...)` outside the database transaction.
6. On any provider exception, keeps the request reserved for manual reconciliation. The handler explicitly notes that an exception may be a timeout after provider acceptance.
7. On provider success, calls `settle_ai_request_by_id(...)`, then sends the answer through `message.answer(answer)`.

Important distinction: `reserved` currently means the quota/cost reservation exists. It does not prove that the provider call has started, nor does the source show a durable marker committed immediately before invocation. Thus the current record cannot safely distinguish a process crash before provider dispatch from a crash after provider acceptance.

## 3. Current revoke and delete behavior

### 3.1 AI-only consent revoke

`revoke_ai_consent(user_id)` deletes the user's row from `ai_consents` and commits. It does not locate or fence an in-flight `ai_requests` row, does not advance an authorization generation, and does not prevent an already-running handler from later settling and sending its answer.

### 3.2 Full privacy revoke

`revoke_privacy_consent(user_id)` removes associated reconciliation confirmations, then deletes `ai_consents`, `ai_usage`, and `ai_requests` together with other user-scoped data in one transaction. It does not first establish that no provider invocation is in flight or ambiguous. It also deletes the user rows from which global monthly totals are calculated.

### 3.3 Account deletion

`delete_account_data(user_id)` likewise deletes reconciliation confirmations, `ai_usage`, and `ai_requests`; it then marks subscriptions cancelled and auto-renew disabled while retaining the payment ledger. The function itself has no AI-operation close fence, no provider reconciliation handoff, and no separate global AI accounting ledger.

The account-deletion Telegram cancellation path is handled elsewhere and is not made atomic with this storage deletion by the inspected function. This document does not modify or re-evaluate the approved G34/ExternalOperation design.

## 4. Failure and race matrix

| Interleaving | Current source behavior / risk | Required target invariant |
|---|---|---|
| AI consent revoked before request reservation | The handler's preflight consent check can reject if revoke commits first; there is no shared fence shown between check and reservation | Reservation authorization and revoke must serialize at one durable per-user authorization boundary |
| AI consent revoked after reservation, before provider dispatch | No durable invocation marker identifies this safe-to-stop interval; revoke only deletes consent | If revoke wins before the invocation marker, provider dispatch must be prevented and the reservation resolved safely |
| AI consent revoked after provider dispatch starts | In-flight handler can continue; AI-only revoke does not fence response delivery | Preserve minimal potentially billable evidence; suppress response delivery if the approved policy requires |
| Full privacy revoke during provider call | Deletes request and usage rows; later settlement cannot find the reservation | Close/revoke must preserve or transfer unresolved operation evidence before deleting user-owned rows |
| Account deletion during provider call | Same AI evidence deletion risk; account close and AI settlement are not shown to share a fence | G34 close must wait for or durably hand off the AI operation before final cleanup |
| Provider timeout after acceptance | Current handler leaves request reserved; this is conservative while the row exists | UNKNOWN/NEEDS_REVIEW retains reserve; no blind provider retry |
| Provider success followed by settlement failure | Handler does not send answer and retains the reserve for reconciliation | Idempotent settlement against exact request; no second provider invocation |
| Provider success and settlement, then Telegram send failure | Settlement already committed; no durable answer-delivery state in inspected path | Retry delivery from a durable delivery record without a second provider call |
| Deletion removes ai_usage after settlement | Project aggregate is reduced because totals sum user-owned rows | Global ledger must be independent of deletable per-user quota/profile rows |

## 5. Global accounting coupling

`begin_ai_request()` reads `SUM(request_count)` and `SUM(cost_kopecks)` from `ai_usage` for the supplied period. It then increments the current user's row and inserts the request reservation in the same transaction.

`_finish_ai_request()` locks the request row in PostgreSQL (or starts an immediate SQLite transaction), then updates the corresponding `ai_usage` row and finalizes the request. This is locally atomic while both records exist. It does not protect the aggregate from later deletion of the user-owned row.

The global accounting invariant cannot be met by merely changing the order of deletion statements. The accounting owner must be separated from user-profile deletion. A project-owned period aggregate and a minimal operation ledger are candidate components, but physical schema, retention, access and legal purpose require separate approval.

## 6. Required cross-context handoff

The target flow must preserve distinct state machines:

1. **User authorization fence:** serializes consent changes, account close initiation, and authorization to reserve/start an AI operation.
2. **AI operation/accounting:** records reservation, invocation boundary, provider outcome and global budget transition.
3. **Answer delivery:** records whether a completed answer may be delivered, was delivered, or needs delivery reconciliation.
4. **G34 lifecycle:** owns account-close procedure, cleanup checkpoints and final close.
5. **ExternalOperation:** owns provider side-effect identity and recovery where applicable; it must not be bypassed by a parallel AI-specific generic side-effect journal without an explicit design decision.

Required ordering:
- authorization and reservation commit before any provider call;
- a durable invocation-start marker commits before the provider call;
- network I/O occurs outside database transactions;
- after the marker, timeout or process crash is treated as potentially billable/UNKNOWN;
- provider result settlement and global ledger adjustment are atomic and idempotent;
- response delivery is separately authorized and separately recorded;
- revoke/close cannot delete unresolved operation evidence;
- final deletion removes user-owned content/profile data only after the minimum operation/accounting evidence has been safely retained or transferred under an approved policy.

This is a target contract, not an implemented mechanism. The global lock order and transaction composition must still be proven against G202/G203 and the concrete adapters do not yet exist.

## 7. Additional gaps requiring separate treatment

- The current `/ask` handler catches all provider exceptions in one branch. It does not currently call `fail_ai_request_by_id()` for a definitively rejected provider call. Therefore the code conservatively retains reservations even when some provider failures might be definitive. Whether to release request allowance is still O203-06.
- `_finish_ai_request(status='failed')` releases reserved cost but does not decrement `ai_usage.request_count`. This is a policy/implementation mismatch that must not be silently changed.
- The active quota period is calendar-month UTC, despite 30-day subscription descriptions. No period change is authorized.
- Existing legacy aggregate quota functions remain in the storage module and tests; G212 is only a bounded inventory, not proof that all callsites have been classified.
- Provider billing evidence, actual-cost semantics, AI payload minimization, consent wording and retention rules remain open legal/technical gates.
- `ai_request_reconciliation_confirmations` and operator workflows need to retain only the minimum evidence required for reconciliation; no retention duration is invented here.

## 8. Acceptance criteria for a future approved implementation

- Revoke before reservation/authorization prevents the reservation.
- Revoke after reservation but before invocation marker prevents provider dispatch and resolves the reservation exactly once.
- Revoke after invocation marker preserves minimum billable evidence and prevents unauthorized answer delivery.
- Account close racing with provider success cannot erase the request before settlement/handoff.
- Provider timeout and process crash after marker become UNKNOWN, never auto-retried.
- A definitive unbilled failure follows the explicitly approved quota policy and releases monetary reserve exactly once.
- Settlement is idempotent and updates global accounting exactly once.
- User-data deletion cannot reduce the project-owned global monthly totals.
- Telegram delivery retry reuses the already-generated answer and never invokes the AI provider again.
- SQLite and PostgreSQL have equivalent outcomes under reservation/revoke/settlement/delete races.
- G34 close, AI accounting, and ExternalOperation share a proven lock/transaction contract without nested transactions or network I/O under locks.

## 9. Explicit owner decisions and permissions still open

- O203-06 remains open. This audit does not approve the proposed rolling 30-day cycle or a rule for restoring quota after provider failure.
- G34-O1..O5, D-01/D-02/D-04/D-05/D-08/D-09/D-10 and O-113 legal/retention decisions remain open as previously tracked.
- No source/test/schema/migration change is authorized by this audit.
- No compile, tests, Actions, DB/Neon, provider/Telegram API, production, deployment, merge or PR workflow operations were performed.
