# G133 — payment transaction, locking and external-outcome static review

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC REVIEW ONLY / NO SOURCE OR TEST CHANGES  
**Основание:** G131–G132; source blobs listed below.

## 1. Scope and evidence standard

G133 reviews the transaction and side-effect boundaries of the highest-risk payment paths. It is not a complete line-by-line audit of all 65 G54 PAYMENT rows; unreviewed paths remain open.

Exact source snapshots fetched from the target branch:

| File | Blob SHA |
|---|---|
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 |
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| G54 JSON | a3d3d098596e01ec71d072239bd4268b3213db2f |

Reviewed source regions:
- `commercial_storage.py`: payment intent creation/claim, activation, event inbox, chain cancel confirmation, subscription cancel/auto-renew sync, refund reservation/finalization, unresolved activity, orphan payment and stale event reconciliation.
- `commercial.py`: successful payment handler, user cancellation, admin chain cancellation and admin refund.
- `storage.py`: `get_db()` connection lifecycle and transaction behavior.

This is source-text review only. No imports, tests, compile, DB access, Telegram calls or production operations were run.

## 2. Transaction model observed

`storage.get_db()` yields a connection and closes it in `finally`; it does not auto-commit on normal context exit. Payment functions therefore explicitly call `conn.commit()` on successful state transitions. A return/exception before commit leaves the transaction uncommitted and connection close rolls it back under the database drivers' normal behavior. This is a relevant design invariant and should be made explicit in future repository/UoW contracts.

The payment functions generally use `payment_user_locks` as a per-user mutex:
- insert lock row with `ON CONFLICT DO NOTHING`;
- PostgreSQL uses `SELECT ... FOR UPDATE`;
- SQLite relies on its write transaction/locking behavior;
- exact payment/chain rows are then read or changed.

This is a sound intended pattern, but SQLite/PostgreSQL parity, transaction isolation and concurrent behavior have not been executed in this review.

## 3. Positive controls observed

### PAY-OBS-01 — invoice creation and checkout claim

Functions: `create_payment_intent` (around line 345), `claim_payment_intent_for_checkout` (around line 419).

Observed safeguards:
- per-user lock row serializes competing invoice creation/claim attempts;
- pending/checkout intents have bounded time windows;
- exact payload, user, currency and amount are checked;
- same Telegram pre-checkout query ID is idempotent;
- a different live intent blocks competing checkout;
- active subscription and unresolved activity prevent new checkout in the handler flow;
- successful claim is committed and returns only when exactly one row changed.

Open verification:
- concurrent behavior and expired-claim reclaim must be proven on both supported backends;
- the final UPDATE in checkout claim predicates by payload/user but not by an explicit expected prior status; lock serialization is the current protection. A future adapter should preserve the lock or add a CAS predicate and verify rowcount;
- confirm whether every path that creates invoice links marks the intent failed on Telegram link-creation failure.

### PAY-OBS-02 — payment activation is one local transaction

Function: `activate_subscription` (around line 517).

Observed safeguards:
- per-user lock;
- duplicate charge check;
- intent must match exact user, plan, currency and amount;
- first payment intent state must be payable;
- renewal checks original charge, latest paid charge, payload, plan, amount, current expiry and chain consistency;
- payment insert, intent transition, subscription entitlement and chain insert/update occur before one explicit commit;
- exact rowcount checks reject partial local state changes.

Open verification:
- first-payment subscription upsert can replace an existing user subscription row; the guard rejects an active auto-renewing/current subscription, but the acceptance suite must cover expired/cancelled/legacy rows and chain conflicts;
- renewal chain UPDATE treats rowcount 0 differently depending on whether a chain existed; prove the legacy-chain branch and race behavior;
- exact charge duplicate currently returns False before comparing the existing payment's full immutable fields. The caller must reliably leave a conflicting/unprocessed inbox event in review; add a collision test proving no false “already processed” user message;
- confirm transaction rollback on every raised validation error and each rowcount mismatch.

### PAY-OBS-03 — durable payment inbox

Functions: `record_telegram_payment_event`, `mark_telegram_payment_event_review`, `mark_telegram_payment_event_processed`, `reconcile_payment_event_as_processed`.

Observed safeguards:
- unique `charge_id` is used as the insert concurrency boundary;
- duplicate event is re-read and all immutable fields are compared;
- conflicting charge reuse is rejected;
- stale inbox reconciliation acquires the per-user payment lock, re-reads event and verifies exact payment, intent, subscription and chain relationships before marking processed.

Important contract gap:
- `mark_telegram_payment_event_processed(charge_id)` itself accepts only the charge ID and marks any received/review event processed; it does not verify the payment, entitlement or chain. The current successful-payment handler calls it only after `activate_subscription` returned true, but the storage API cannot enforce that precondition and another caller could misuse it.
- Preferred future correction: make “processed” transition evidence-bearing and atomic with exact reconciliation, or make the unchecked marker private/unavailable to general callers. Do not patch until explicit source approval.
- G54 row G12-131 is therefore not safe to close solely because the current handler ordering looks correct; the repository-level contract must carry the evidence invariant.

### PAY-OBS-04 — chain cancellation confirmation

Functions: `prepare_chain_cancel_confirmation`, `claim_chain_cancel_confirmation`, `finish_chain_cancel_confirmation`, `mark_telegram_subscription_chain_cancelled` (around lines 1453–1584); handlers around lines 1022–1156.

Observed safeguards:
- exact initial charge ID and user identity;
- separate admin confirmation;
- short-lived confirmation;
- claim transition uses expected status/admin/time and rowcount=1;
- Telegram call occurs after the DB claim function returns, outside that transaction;
- an exception/ambiguous Telegram outcome leaves the confirmation in processing, blocking blind repeat;
- local subscription and chain auto-renew rows are updated together, with rollback unless both exact rows change;
- paid expiry is preserved.

Open verification:
- when Telegram definitively returns false, handler deletes the processing confirmation and permits a later operator retry. Verify that false is a definitive no-effect response for this API, not an ambiguous outcome;
- `finish_chain_cancel_confirmation` return value is ignored on some handler branches; operator state could be confusing if cleanup fails;
- add restart/reconciliation cases for processing claims, confirmed Telegram cancellation with failed local sync, and repeated confirmation commands.

### PAY-OBS-05 — user cancellation and auto-renew synchronization

Functions: `mark_subscription_cancelled`, `sync_subscription_auto_renew` (around lines 3297–3415); `cancel_subscription` handler (around line 1157).

Observed safeguards:
- database read happens before Telegram API;
- external call is outside DB transaction;
- local update matches exact user and original Telegram charge ID;
- payment mutex serializes local subscription/chain update;
- if a modern chain row exists, both subscription and chain must update;
- local sync failure after Telegram success warns user not to repeat and preserves paid expiry.

Open verification:
- user cancellation handler and admin chain cancellation use different local sync helpers; both must be tested against legacy/no-chain and modern/chain rows;
- local synchronization after external success must remain an operator-recoverable UNKNOWN state; currently user cancellation communicates the issue but the payment event/reconciliation record is not obviously a durable operation record for this exact external attempt.

### PAY-OBS-06 — refund lifecycle

Functions: `mark_payment_refund_pending`, `mark_payment_refunded` (around lines 3429–3600); admin handler around lines 1295 onward.

Observed safeguards:
- refund is reserved locally as `refund_pending` before Telegram refund call;
- per-user payment mutex serializes state transitions;
- a pending refund is reconciled against Telegram Stars history before another refund request;
- exact charge/user identity is checked;
- confirmed refund finalization is idempotent;
- subscription is cancelled only when the refunded charge equals current `last_payment_charge_id`;
- older-charge refund does not automatically revoke newer entitlement;
- chain is flagged for review rather than assuming auto-renew was cancelled.

Open verification:
- handler first cancels Telegram auto-renew for a currently linked subscription, synchronizes that state locally, then reserves the refund. This intentionally separates cancellation and refund, but the combined saga needs explicit operator/customer messaging and failure-injection tests for every boundary;
- a Telegram refund call that succeeds but local finalization fails must remain `refund_pending`; no blind second refund;
- the history verifier must distinguish a complete scan with no refund from an incomplete/limited scan; page-limit exhaustion raises, which is fail-closed;
- verify exact Telegram transaction receiver semantics for the outgoing refund in the supported Telegram API version before relying on the history match.

### PAY-OBS-07 — orphan payment marker

Function: `record_orphan_star_payment_for_refund` (around line 3882).

Observed safeguards:
- exact charge ID, user, payload, XTR currency and amount are validated;
- per-user payment mutex;
- duplicate charge is idempotent only when immutable fields match;
- orphan is recorded as `plan='unmatched'`, so it is a refund-only ledger marker, not entitlement.

Open verification:
- prove that every entitlement path rejects `unmatched` plan and that the unresolved-activity guard blocks checkout until review/refund resolution;
- ensure no operator recovery command can turn an orphan marker into a paid plan without a separately verified invoice intent.

## 4. Findings requiring design/source decisions

| ID | Severity | Finding | Affected G54 rows / paths | Required disposition |
|---|---|---|---|---|
| G133-F01 | HIGH | Generic `mark_telegram_payment_event_processed(charge_id)` can mark an event processed without verifying exact payment/entitlement/chain; safety currently depends on caller ordering | G12-131, G12-134 and successful_payment | Replace with evidence-bearing/atomic transition or restrict API; explicit source approval |
| G133-F02 | HIGH | External side-effect state is split across confirmation rows, payment event/review rows and local entitlement rows; not yet wired to canonical ExternalOperation coordinator | G12-038..041, G12-042..049, G12-069..074, G12-086..088 | Decide whether WP-PAY uses its own operation journal or approved PAYMENT ExternalOperation adapter; preserve payment lock order |
| G133-F03 | HIGH | Telegram-confirmed subscription cancellation followed by local sync failure has no clearly proven durable operation receipt for user cancellation path | G12-088, G12-011, user cancel handler | Add explicit reconciliation evidence/queue and tests; no blind retry |
| G133-F04 | MEDIUM | Checkout claim relies on per-user lock rather than explicit prior-state predicate in final UPDATE | G12-135 | Keep lock and prove parity/concurrency, or add expected-state CAS in approved patch |
| G133-F05 | MEDIUM | Chain cancellation handler ignores some confirmation-finish results; a stale processing record can require manual cleanup | G12-039, G12-065..068 | Make cleanup outcome explicit and test restart/reconciliation |
| G133-F06 | MEDIUM | Refund saga performs external auto-renew cancellation before durable refund reservation; state is recoverable in parts but not represented as one explicit operation chain | G12-070..074 | Document/operator state machine and test every partial-failure boundary |
| G133-F07 | MEDIUM | Startup `init_commercial_db` mixes payment and non-payment DDL/backfill; not a versioned controlled migration runner | G12-139 | Keep under WP-READY/S-READY and G128 preflight, not payment request adapter |
| G133-F08 | MEDIUM | Entitlement reads are classified PAYMENT but do not always have charge ID at call entry | G12-015, 021, 022, 028, 080, 086, 087, 097, 103 | Define read-only entitlement capability separately from charge-mutating PaymentContext methods |

## 5. Lock and external-call boundary map

| Operation | DB lock/transaction | External call | Post-call persistence |
|---|---|---|---|
| Invoice create/claim | payment_user_locks + intent rows | invoice-link/pre-checkout API in handler, outside storage transaction | mark failed / claim state |
| Successful payment | event inbox commit; activation transaction | Telegram update is inbound; no outbound payment API required | entitlement + chain + inbox status |
| Chain cancellation | confirmation claim transaction | Telegram edit_user_star_subscription after claim commit | chain + subscription update, finish claim |
| User cancellation | read transaction ends | Telegram edit_user_star_subscription | exact local sync |
| Refund | refund_pending transaction | Telegram refund call outside storage transaction | refund finalization or pending reconciliation |
| Orphan marker | payment mutex + payment insert | prior Telegram history scan outside DB transaction | refund-only marker |
| Event reconciliation | payment mutex + exact row re-reads | no external call in local reconcile function | processed state only after exact evidence |

No network I/O was observed inside the reviewed storage functions. This does not prove all 65 caller rows or every helper/worker path are free of network I/O while holding a transaction.

## 6. Required acceptance tests before closing WP-PAY

1. Concurrent same-user invoice creation and pre-checkout claim on SQLite and PostgreSQL.
2. Same charge ID, exact duplicate event replay; same charge ID with altered user/payload/currency/amount/expiry.
3. Activation rollback after payment insert, intent update, subscription upsert and chain insert/update failures.
4. Renewal against wrong initial charge, wrong latest charge, stale expiry, duplicate chain, missing legacy chain and cancelled chain.
5. Processed-event API misuse attempt without a matching payment/entitlement; must be impossible or rejected.
6. Telegram cancellation confirmed + local DB unavailable; restart and operator reconciliation without repeated Telegram API call.
7. Chain cancellation definitive false vs timeout/exception; only definitive no-effect permits retry.
8. Confirmation finish/delete failure after successful Telegram cancellation.
9. Refund request timeout after Telegram success; history confirms and local finalization occurs without second refund.
10. Refund request timeout with incomplete history scan; remains pending, no retry.
11. Refund older charge while newer entitlement active; newer access remains.
12. Refund current latest charge; entitlement state changes only according to exact policy.
13. Orphan marker duplicate/mismatch and attempted activation.
14. Admin authorization and review/confirm separation.
15. Cross-engine normalized state parity and rollback behavior.

These tests are specifications only; none were run.

## 7. Recommended narrow implementation order after approval

1. Resolve G133-F01 first: make event processing require verified evidence.
2. Define PAYMENT-owned operation receipt/reconciliation for cancellation/refund UNKNOWN outcomes (G133-F02/F03/F06), preserving independent payment mutex.
3. Define entitlement-read capability separately from payment mutations (G133-F08).
4. Add or prove checkout CAS/concurrency semantics (G133-F04).
5. Harden chain confirmation completion/recovery (G133-F05).
6. Separate startup schema migration/readiness from request-time payment storage (G133-F07) under the approved migration plan.
7. Migrate G54 PAYMENT rows caller-by-caller and close only with test/parity evidence.

## 8. Permission and execution record

This artifact is documentation-only. It does not authorize:
- edits to `commercial_storage.py`, `commercial.py` or `storage.py`;
- new source modules or tests;
- DDL/migrations or database inspection;
- pytest/compile/GitHub Actions/runtime tests;
- Telegram Stars API calls/refunds/cancellations;
- production, Infrlo, Neon, billing, deployment or PR workflow changes.

Existing approval gates remain unchanged. The source permissions for `readiness_contracts.py` and `application_ports.py` do not extend to payment code.

**Conclusion:** the current payment implementation contains meaningful atomicity, identity and recovery safeguards. The most important source-level contract gap is that an inbox event can be marked processed by charge ID alone without repository-level proof of entitlement. The next approved patch should address that narrow invariant before broader adapter migration.
