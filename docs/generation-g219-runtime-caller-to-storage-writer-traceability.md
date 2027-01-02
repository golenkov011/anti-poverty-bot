# G219 — Runtime caller to storage writer traceability

**Status:** bounded static callsite trace; no implementation or runtime verification  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Purpose:** connect concrete user/admin/worker entry points to the storage writers identified in G216–G218.

## 1. Evidence baseline

The following files were fetched from the branch for this trace:

| File | Blob SHA |
|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |

Line numbers are navigation references for this exact blob only. Import references are not counted as runtime callsites. This is a bounded trace of named high-risk paths, not a complete repository-wide call graph.

## 2. Payment entry-point trace

| Runtime entry point | Caller location | Storage writer(s) | Critical state boundary |
|---|---:|---|---|
| Telegram subscription update | `commercial.py::subscription_updated`, line 792 | `sync_subscription_auto_renew`, line 3532 | local auto-renew state sync after provider update |
| Successful payment | `commercial.py::successful_payment`, line 823 | `activate_subscription`, line 517; `mark_telegram_payment_event_processed`, line 1528 | inbox event recorded/validated, entitlement activation, then exact event finalization |
| User cancellation | `commercial.py::cancel_subscription`, line 1191 | `mark_subscription_cancelled`, line 3484 | Telegram operation followed by local sync; sync failure must not invite blind repeat |
| Admin payment reconciliation | `commercial.py::admin_payment_reconcile`, line 1750 | read/review/recovery functions | operator evidence review; must not grant entitlement from review alone |
| Admin first-payment recovery | `commercial.py::admin_confirm_payment_recovery`, line 1954 | `recover_confirmed_first_payment`, line 1069 | exact first-payment evidence and recovery confirmation |
| Admin renewal recovery | `commercial.py::admin_confirm_payment_renewal_recovery`, line 3756 | `recover_confirmed_renewal_payment`, line 3911 | exact renewal chain evidence |
| Admin payment-event review | `commercial.py::admin_payment_event_review`, line 2067 | review/event storage APIs | review remains separate from entitlement activation |
| Admin chain cancellation | `commercial.py` chain handlers around lines 2126–2229 | `mark_subscription_cancelled` / confirmation storage | same provider effect identity as user cancellation |
| Refund orchestration | `commercial.py` refund paths around lines 1254–1505 | `mark_payment_refund_pending`, line 3616; `mark_payment_refunded`, line 3654 | durable local pending/final state around Telegram refund |

### Payment observations

- The successful-payment handler calls `activate_subscription` before `mark_telegram_payment_event_processed`; the latter rechecks exact committed entitlement under the payment mutex.
- User cancellation and admin cancellation both converge on the same local subscription cancellation writer.
- Refund orchestration has several paths to `mark_payment_refunded`; each must be included in the eventual ExternalOperation integration rather than patching only one handler.
- Account deletion is not in this payment handler table because it is entered from `bot.py`; its subscription mutation still needs to share the payment serialization boundary.

## 3. Account, consent and diagnostic entry-point trace

| Runtime entry point | Caller location | Storage writer(s) | Critical state boundary |
|---|---:|---|---|
| Privacy revoke command | `bot.py::cmd_revoke_privacy`, line 537 | `revoke_privacy_consent`, line 3432 | privacy revoke distinct from AI-only revoke and account deletion |
| Account deletion command | `bot.py`, line 735 | `delete_account_data`, line 3459 | subscription/payment handoff then user-data cleanup |
| AI consent command | `commercial.py::ai_consent`, line 3460 | `set_ai_consent` / `revoke_ai_consent` | consent change must fence in-flight dispatch and answer delivery |
| AI request command | `commercial.py::ask_ai`, line 3486 | `begin_ai_request`, line 2848; `settle_ai_request_by_id` imported API; `fail_ai_request_by_id` imported API | reservation, provider invocation, settlement and delivery are separate phases |
| Diagnostic answer persistence | `bot.py::persist_progress`, line 360; callers at lines 857, 929, 998, 1017, 1036, 1055 | `storage.save_progress`, line 451 | progress write must not race with account close |
| Diagnostic completion | Not found in the bounded `bot.py` symbol scan | `complete_diagnostic`, line 439 (storage API) | writer exists, but its runtime caller must be located in the wider repository before assigning an entry point |
| Diagnostic cancellation/cleanup | `bot.py::cmd_cancel`, line 756; diagnostic path calls at line 785 | `delete_progress`, line 511 | direct progress deletion must be included in close-fence inventory |

### Important scope note

The callsite search found imports and direct invocations for the rows above. It did not enumerate every wrapper, decorator, callback registration, dynamic dispatch or external caller. Before implementation, search all repository files and trace all routes/handlers into these functions.

## 4. AI path: concrete call order

The bounded source trace supports this sequence in `commercial.py::ask_ai`:
1. obtain a durable reservation through `begin_ai_request`;
2. call the provider outside the storage function/transaction;
3. settle the request by ID;
4. send the generated answer to Telegram.

The source does not establish a durable provider-invocation marker between reservation and provider call, nor a durable answer-delivery receipt after settlement. These are separate missing lifecycle states. A provider exception currently does not prove that the provider never accepted/billed the request.

The exact helper call graph inside `ai_assistant.py` must be revalidated before any code patch; the small file was included in G218 baseline but this G219 bounded callsite scan focused on the command and storage boundary.

## 5. Reminder worker: concrete call order

| Step | Caller location | Current operation |
|---|---:|---|
| Worker start | `main.py`, line 77 | `reminder_worker(bot)` runs as a separate worker coroutine |
| Due user reminders | `commercial.py::reminder_worker`, line 3635 onward | `get_due_reminders` then per-user checks/send |
| Advance user reminder | `commercial.py`, lines 3663/3670 | `advance_reminder` |
| Due task reminders | `commercial.py`, worker around lines 3680 onward | `get_due_task_reminders` then per-task checks/send |
| Advance task reminder | `commercial.py`, lines 3695/3704 | `advance_task_reminder` |

`main.py::run_workers` starts polling and reminder worker concurrently. `handle_as_tasks=False` on polling does not serialize the independent reminder coroutine. Any occurrence-level lease/fence must be enforced in persistent storage across processes.

## 6. Startup and transaction ownership

- `main.py` invokes `init_db()` at line 48 and `init_commercial_db()` at line 49 before polling.
- `storage.py` and `commercial_storage.py` expose legacy high-level helpers that open their own `get_db()` context and commit independently.
- A future composed UoW cannot safely call those helpers inside its transaction; implementation must introduce connection-accepting repository methods or a deliberate migration path.
- Current Protocols in generation/product/reminder/ExternalOperation do not prove that these runtime handlers use concrete shared adapters.

## 7. Missing callsite closures

| Gap | Why it matters | Required next evidence |
|---|---|---|
| Complete payment handler map | refunds, cancellation, recovery and invoice creation have multiple branches | full function-level trace from all router registrations and admin paths |
| AI provider invocation helpers | invocation marker must be placed at the exact external-call boundary | exact helper/call graph plus exception classification |
| Account deletion handoff | Telegram cancellation, local sync and deletion must be restartable | full `bot.py` command trace plus exact storage call order |
| All diagnostic write paths | stale writes after close could recreate data | full `bot.py` handler-to-storage inventory |
| Reminder consent checks | check-to-send race | full worker body and every settings/revoke caller |
| Task/product routes | task writes can race with close/reminder | complete router registration and storage callsite search |
| Other repository modules/tests | bounded list may omit callers | repository-wide symbol and SQL search |
| External provider paths | Telegram/AI network call may be hidden in helpers | every call site and retry/timeout behavior |

## 8. Next work package — G220

G220 should close the remaining runtime callsite gaps by producing:
1. router/handler registration map;
2. exact AI provider helper call graph and failure classification;
3. full account-delete and privacy-revoke sequence with each commit/provider call;
4. every reminder and task storage caller;
5. repository-wide references for all writer APIs and direct SQL;
6. exact mapping from each callsite to WP-01…WP-07 and G217-T01…T16.

No source changes, tests, schema/migrations, DB/Neon, compile, Actions, provider/Telegram calls, production, deployment, merge or PR workflow changes are authorized or performed by this document.
