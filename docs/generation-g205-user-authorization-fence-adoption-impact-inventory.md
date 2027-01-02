# G205 — User Authorization Fence Adoption Impact Inventory

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only source/callsite inventory; no implementation.  
**Owner decisions:** O203-01..05 approved as qualified design directions; O203-06 quota semantics remain open at the detail level (G204).  
**Related:** G169–G175, G180–G184, G192–G201, G202–G204.  

## 1. Purpose and evidence baseline

This inventory maps the current runtime entry points and storage functions that must participate in the approved per-user authorization/close fence, or be explicitly classified as read-only, operator-only, provider-side, or exempt. It also distinguishes live storage functions from Protocol-only future surfaces.

Current source files were fetched from the approved working branch before this audit. Relevant blob SHAs:

| File | Blob SHA |
|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` |

Line numbers below refer to these fetched snapshots. This is static source evidence, not proof of runtime execution or a complete dynamic call graph.

## 2. Current runtime topology

`main.py` initializes SQLite/PostgreSQL storage, includes `bot.router` and `commercial.router`, and runs Telegram polling with `handle_as_tasks=False`. It also starts `reminder_worker(bot)` as a separate asyncio task. Inbound updates are serialized within that polling loop, but reminder delivery can interleave with handlers. A second process would not share this in-process serialization.

`storage.py::get_db()` owns a connection lifecycle (open/yield/close) but does not implement a common explicit commit/rollback transaction manager. Current high-level storage functions open and commit their own connections. The new TransactionManager is a Protocol only.

## 3. User-fence adoption matrix

| Runtime path | Entry point / source | Current storage calls or effects | Required fence treatment |
|---|---|---|---|
| Privacy consent grant | `bot.py:504–534` | `accept_privacy_consent()` | Fence/CAS and exact notice challenge must serialize consent grant against revoke/close; stale notice challenge must not grant a newer version. |
| Privacy revoke | `bot.py:537–612` | `revoke_privacy_consent()` | First operation: close/revoke authorization under fence; then cleanup via G34 ledger/steps. Must not cancel subscription. |
| Account deletion | `bot.py:688–770` | Telegram auto-renew cancellation, `mark_subscription_cancelled()`, `delete_account_data()` | Fence must win before payment/lifecycle work; durable close procedure and ExternalOperation handoff required; no destructive cleanup before G34 receipt. |
| AI consent grant | `commercial.py:3460–3478` | `has_privacy_consent()`, `set_ai_consent()` | One transaction must validate current privacy consent and lifecycle state while granting AI consent. |
| AI consent revoke | `commercial.py:3480–3484` | `revoke_ai_consent()` | Fence AI dispatch first; preserve in-flight potentially billable accounting evidence. |
| AI request | `commercial.py:3487–3632` | consent/subscription checks, `begin_ai_request()`, provider call, `settle_ai_request_by_id()`, Telegram answer | Fence validation must be atomic with reservation and persisted authorization version; separate durable invocation marker; answer delivery gets a fresh authorization check. |
| Payment checkout | `commercial.py` invoice/checkout handlers; `commercial_storage.py:345–516` | payment intent creation, checkout claim, payment mutex | Must check lifecycle/close fence before creating/claiming checkout; preserve `payment_user_locks` and exact intent identity. |
| Successful payment | `commercial.py:823+` | persist payment event, validate intent, `activate_subscription()` | Always persist Telegram-confirmed evidence; fence decides whether entitlement may activate. If close already won, keep paid event in review/reconciliation without silently granting access. |
| Subscription cancellation | `commercial.py:1191–1252` | Telegram `edit_user_star_subscription()`, `mark_subscription_cancelled()` | Read/prepare exact operation under fence; provider call outside transaction; exact local sync with payment mutex and ExternalOperation. |
| Payment recovery | `commercial.py` admin recovery handlers; `commercial_storage.py:947–1165`, `3878–4031` | confirmation lease, `payment_user_locks`, exact payment/chain checks | Recovery must observe close fence; if close wins, evidence retained for review but no renewed entitlement. |
| Refund / chain cancellation | `commercial.py:1017–1188`, `1329+`; storage `1640–1770`, `3616–3770` | External Telegram cancellation/refund, payment records and chain | Each external effect gets canonical ExternalOperation identity; workflow correlation does not combine identities; close state cannot bypass UNKNOWN/reconciliation. |
| Reminder settings | `commercial.py:3382+`; storage `2599–2695` | interval/timezone/daily-time and enable/disable writes | Settings writes must be bound to active user generation and fence; disable/revoke must invalidate any not-yet-authorized occurrence. |
| Reminder delivery | `commercial.py:3635–3710` | due scans, consent/subscription checks, Telegram send, schedule advance | Claim occurrence, authorize under fence, commit, send outside transaction, persist receipt or UNKNOWN. Live worker does not yet use this protocol. |
| Product / plan writes | `bot.py` diagnostic and plan handlers; `product_repository.py` | current legacy storage functions; future context UoWs | Every user-owned write must capture immutable generation context and be rejected after close; current concrete adapter absent. |

## 4. Detailed storage-level impact

### 4.1 Consent and deletion

- `set_ai_consent(user_id)` (`commercial_storage.py:2793`) inserts/updates AI consent in its own transaction. It does not atomically recheck privacy consent or lifecycle fence.
- `revoke_ai_consent(user_id)` (`:2811`) deletes AI consent in its own transaction. It does not serialize with `begin_ai_request()`.
- `accept_privacy_consent(user_id, version)` (`:3409`) writes current version without a single-use notice challenge or fence.
- `revoke_privacy_consent(user_id)` (`:3432`) deletes AI reconciliation confirmations first, then user data including `ai_usage` and `ai_requests`, in one transaction. This is the G202 potential lock inversion and can erase potentially billable in-flight evidence.
- `delete_account_data(user_id)` (`:3459`) deletes confirmation rows and AI usage/request rows, then marks subscriptions cancelled and commits. It does not acquire `payment_user_locks` or a shared close fence.
- `bot.py` account deletion calls Telegram auto-renew cancellation first, then local subscription sync, then deletes account data. There is no durable G34 close ledger/checkpoint or integrated ExternalOperation receipt in this live handler.

### 4.2 AI accounting

- `begin_ai_request()` (`commercial_storage.py:2848`) takes PostgreSQL period advisory lock (or SQLite `BEGIN IMMEDIATE`), updates `ai_usage`, inserts `ai_requests`, commits. It does not check privacy/AI consent or close fence in that same transaction.
- `_finish_ai_request()` (`:2911`) locks `ai_requests`, then updates `ai_usage`, then terminally updates request.
- `prepare_ai_request_reconciliation()` (`:3033`) locks request before reading/upserting confirmation.
- `claim_ai_request_reconciliation()` (`:3086`) conditionally updates confirmation only.
- `reconcile_ai_request()` (`:3116`) PostgreSQL order is request → confirmation → usage (G181 fix). Preserve this exact order in future shared transactions.
- `/ask` checks privacy consent, AI consent, subscription and configuration before reservation, but those preflight reads are separate transactions. It reserves, calls provider, settles, then sends Telegram answer. There is no durable invocation marker or answer-delivery receipt.

Required target: user fence → AI period advisory lock (for reservation only) → request → confirmation (if reconciliation) → usage. No AI path may acquire the period advisory lock after an AI row lock. Revoke/delete must use the same request → confirmation → usage row order after the close/revoke fence is acquired. This ordering is a design target; it is not implemented.

### 4.3 Payment

- `create_payment_intent()` and checkout claim (`commercial_storage.py:345–516`) use payment-domain state; inspect exact helper subfunctions during implementation planning.
- `activate_subscription()` (`:517`) acquires `payment_user_locks` before checking payment, intent and subscription rows.
- `recover_confirmed_first_payment()` (`:1069`) initially reads confirmation/candidate, then locks `payment_user_locks`, then locks/re-reads confirmation and revalidates payment evidence. Initial read is not authoritative.
- `mark_subscription_cancelled()` (`:3484`) and `sync_subscription_auto_renew()` (`:3532`) use payment mutex and exact charge/payload identity.
- `successful_payment()` (`commercial.py:823+`) persists Telegram-confirmed event before business logic. That inbox-first property must remain. Close fence controls entitlement activation, not whether the payment event is recorded.
- `delete_account_data()` updates subscriptions without acquiring payment mutex; this is the G202-F02 race.

Target payment ordering must reconcile two rules: user fence first for authorization/close precedence; then payment mutex; then payment/intent/subscription/chain records; then ExternalOperation rows/aliases/audit in the approved adapter order. Current `PaymentComposedUnitOfWork` only exposes payment and ExternalOperation capabilities and intentionally excludes generation locks. O203-05 explicitly requires resolving this with G34 before implementation.

### 4.4 Reminders

- Legacy reminder settings functions (`commercial_storage.py:2599–2695`) own separate connections and commits.
- `reminder_worker()` (`commercial.py:3635`) scans due reminders, checks privacy consent and subscription, checks due state again, calls Telegram, then advances schedule. On generic send exception it also advances to avoid tight retry loops.
- Task reminders similarly advance after a send attempt even if Telegram result is ambiguous; failures before send attempt remain retryable.
- `ReminderQueueRepository` (`reminder_repository.py:116+`) already specifies occurrence identity, lease/fencing, delivery authorization, receipt, UNKNOWN and confirmed-unsent release. It is Protocol-only; the live worker does not use it.
- `main.py:22–40, 67–78` runs reminder worker as separate task; `handle_as_tasks=False` does not serialize it against inbound commands.

Required target: settings mutation and delivery authorization join the user fence. Occurrence claim and authorization are short transactions. Telegram send remains outside DB locks. Confirmed send commits receipt/schedule; ambiguous outcome persists UNKNOWN and is not automatically resent.

### 4.5 Product and generation

- `GenerationRepository` (`generation_repository.py:168+`) is a Protocol with `unit_of_work()` and read-only `schema_ready()`; no concrete adapter is present in the inspected module.
- `ProductRepository`, `ProductPlanRepository`, `ExpenseBreakdownRepository` and `ReminderSettingsRepository` (`product_repository.py:528–611`) are Protocols; module states these are not yet the current live bot runtime's storage path.
- Existing live product writes still use legacy user_id-based storage helpers. No demonstrated common transaction binds user fence + generation + product row.
- Future adapter must validate immutable `UserDataContext` (user, generation ID/no, consent version) and reject stale/closed generation without silently recapturing a replacement.

### 4.6 ExternalOperation and TransactionManager

- `ExternalOperationRepository`/UoW (`external_operation_repository.py:299+`) and coordinator are contracts around an injected repository; no persistent SQLite/Postgres adapter is present in this source baseline.
- `TransactionManager` (`transaction_uow.py:181+`) is a Protocol; it currently exposes payment and readiness UoWs, not a concrete generic user-fence/AI/product/reminder composition.
- Payment capability requires `lock_payment_scope()` before payment or operation rows and excludes generation locks/product outboxes. This is a deliberate isolation boundary that must be reconciled with O203-01/O203-05 by a documented cross-context composition, not by weakening the capability casually.

## 5. Required lock participation and exemption register

| Resource / operation | Must acquire user fence? | Additional order / notes |
|---|---|---|
| Grant/revoke privacy consent | Yes | Fence first; exact consent version/challenge; close/revoke transition CAS. |
| Grant/revoke AI consent | Yes | Fence first; AI grant checks privacy consent in same transaction. |
| AI reservation and invocation marker | Yes | Fence first, then period advisory lock, usage/request writes; marker is a separate short transaction. |
| AI settlement/reconciliation | Yes, for current authorization generation and evidence preservation | Lock request → confirmation → usage; accounting-only completion after revoke/close must be explicitly permitted by policy and cannot deliver answer. |
| Payment checkout/activation/recovery | Yes | Fence first, then payment_user_locks, then payment records, then ExternalOperation as applicable. |
| Subscription cancellation/refund | Yes | Fence + payment mutex; provider call outside transaction; ExternalOperation state survives uncertainty. |
| Account close | Yes | Fence first; G34 lifecycle owns procedure; no cleanup before ledger receipt; payment operation handoff. |
| Product/plan/expense writes | Yes | Fence → exact generation context → product rows; one composed UoW. |
| Reminder settings writes | Yes | Fence → generation/settings rows. |
| Reminder delivery authorization | Yes | Fence → occurrence lease/receipt state; no DB locks during Telegram send. |
| Read-only public/help/config queries | Usually no | Only exempt if they neither reveal user-owned data nor authorize a later write; revalidate before subsequent mutation. |
| Admin review preparation/claim | Conditional | Must bind to exact target user/operation and not bypass user fence for state-changing reconciliation. Admin authorization alone is not the user authorization fence. |
| Provider/Telegram network call | No DB lock held | Must be preceded by durable operation/authorization marker; outcome recorded after response. |
| Schema readiness | No user fence | Read-only global readiness UoW; no DDL/mutation. |

## 6. Gaps and conflicts to resolve before implementation

1. **Payment UoW vs user fence / G34:** `PaymentExternalOperationCapability` explicitly excludes generation locks. Decide how user fence and G34 close authorization are composed without acquiring generation after payment mutex or weakening payment isolation.
2. **AI completion after revoke:** the user fence can prevent new dispatch, but accounting settlement for a provider call already started may still be necessary. Define a narrow evidence-only completion capability that cannot mutate product state or send answers.
3. **Account-close payment event:** persist every confirmed Telegram payment event, but do not grant entitlement after close wins. Define durable review/refund path and its retention/legal basis.
4. **Reminder send after authorization:** fence authorization is the linearization point; once it commits, a revoke may follow while network send is in flight. Define whether one already-authorized send may complete and how that exception is disclosed/audited.
5. **Consent notice versioning:** current `accept_privacy_consent()` accepts a version argument but caller uses current default; challenge must bind user, exact version and notice hash.
6. **Multiple processes:** `handle_as_tasks=False` serializes updates only inside one poller; DB fence/leases must work across processes.
7. **No concrete adapters:** all new UoW contracts need implementation before runtime can satisfy this matrix.
8. **O203-06:** quota semantics still require a concrete owner proposal; do not design retry/answer outbox semantics around an assumed count.

## 7. Recommended implementation work packages

| Package | Scope | Primary files | Prerequisite |
|---|---|---|---|
| WP-AUTH-1 | User fence model, repository, transaction capability, CAS and migration/readiness design | new auth-fence modules; `transaction_uow.py`; schema docs | O203-01 placement decision and G34/O-113/D gates |
| WP-AI-1 | Consent+reservation atomicity, invocation marker, AI lock-order migration, evidence-only completion | `commercial_storage.py`, `commercial.py`, AI service | WP-AUTH-1; O203-03; O203-06 quota policy |
| WP-PAY-1 | Close/payment precedence and delayed paid-event review; compose fence + payment mutex + ExternalOperation | `commercial_storage.py`, `commercial.py`, payment adapters | WP-AUTH-1; G34; payment/provider evidence decisions |
| WP-REM-1 | Durable occurrence adapter and worker migration | `reminder_repository.py`, `commercial.py`, storage adapter | WP-AUTH-1; O203-04 details |
| WP-TX-1 | Concrete SQLite/Postgres TransactionManager with explicit rollback and capability composition | new adapters; `storage.py`; `transaction_uow.py` | global lock-order proof; schema approval |
| WP-TEST-1 | independent-connection concurrency, rollback, stale-fence, UNKNOWN and parity tests | focused test modules | separate test-authoring and test-run permissions |

Do not start schema-dependent adapters in parallel before WP-AUTH-1 placement and the cross-context lock graph are resolved. Static caller inventory and acceptance-test design can proceed independently.

## 8. Acceptance criteria derived from current callsites

- G205-A01: every consent grant/revoke and account-close entry point participates in one per-user fence.
- G205-A02: no stale consent challenge can grant a newer privacy-notice version.
- G205-A03: `begin_ai_request()` cannot reserve without same-transaction privacy/AI consent and active lifecycle fence.
- G205-A04: durable invocation marker linearizes before provider call; no provider call inside DB transaction.
- G205-A05: AI finish/reconcile/revoke/delete preserve request → confirmation → usage row order and in-flight evidence.
- G205-A06: delayed successful-payment event is persisted but cannot activate entitlement after close wins.
- G205-A07: account deletion and payment activation/recovery/cancellation share a deterministic fence/payment-mutex order.
- G205-A08: subscription and refund provider calls use ExternalOperation; timeout remains UNKNOWN without blind retry.
- G205-A09: reminder settings and send authorization serialize with revoke/disable/close.
- G205-A10: reminder UNKNOWN is durable; no automatic resend without authoritative confirmed-unsent evidence.
- G205-A11: product writes are bound to exact active generation context and cannot recreate data after close.
- G205-A12: every composed UoW uses one connection and explicit commit/rollback/close.
- G205-A13: all multi-process coordination relies on DB CAS/locks/leases, not only asyncio polling serialization.
- G205-A14: read-only readiness has no mutation capability and never performs schema changes.

## 9. Boundaries and conclusion

This audit is documentation/static source analysis only. No source or test files changed; no tests, compile, Actions, DB/Neon, Telegram/provider APIs, production, deployment, merge or PR workflow were used.

G205 turns the six approved design directions into a concrete adoption inventory. The next safe step is to resolve the payment-fence/G34 composition and AI evidence-only completion contract in a focused design packet, then request separate approval for implementation scopes. No implementation permission is inferred from O203 approval.