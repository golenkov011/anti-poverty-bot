# G242 — Reminder and Task Writer-to-Lock Resource Matrix

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only static SQL/writer/transaction inventory.

## 1. Purpose and conclusion

G242 maps every currently identified reminder/task schedule writer and its caller to the database resources it reads or mutates, the transaction boundary visible in source, and the serialization evidence that exists or is missing.

**Conclusion:** the current runtime does not implement a common UserAuthorizationFence or a durable reminder occurrence lease. The reminder/task storage functions open their own connection through get_db(), perform local reads/writes and commit independently. PostgreSQL row locks may be acquired implicitly by writes, but no source-backed global order across the relevant paths is established. G215 remains correct: the global lock order is NOT proven.

This matrix is bounded to the exact source files listed below. It does not claim a live DB catalog, deployment topology or runtime lock trace.

## 2. Exact source baseline

| File | Blob SHA |
|---|---|
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |

Reviewed function ranges in commercial_storage.py:
- finalize_diagnostic: begins at line 1821;
- add_plan_tasks: 2078–2150;
- complete_task: 2161–2177;
- _rebalance_overdue_tasks_in_transaction / rebalance_overdue_tasks: 2179–2264;
- reschedule_task: 2265–2305;
- carry_forward_archived_task: 2476–2541;
- reminder settings and delivery storage: 2542–2792;
- revoke_privacy_consent / delete_account_data: 3432–3508.

## 3. Transaction and locking vocabulary

### 3.1 Observed current behavior

- Each listed commercial_storage function enters get_db() and owns its connection.
- The functions commit their own writes before returning. There is no shared application UoW across the worker, command handler and lifecycle writer.
- No reviewed reminder/task function acquires UserAuthorizationFence.
- No reviewed reminder/task function claims a durable occurrence row or persists a lease/fencing token.
- The task writers use conditional UPDATE predicates in some places (open status and old due_at), but these are local optimistic checks, not a common user authorization fence.
- Payment functions use payment_user_locks for payment-owned mutation. That mutex is not acquired by the reminder/task writers and must not be silently repurposed as a universal user lock.
- ReminderRepository, ProductRepository and GenerationRepository are Protocol-level interfaces in the reviewed baseline; no concrete shared transaction adapter was found wired into this worker path.
- main.py starts polling and reminder_worker as separate asyncio tasks. One local worker task does not establish a cross-process singleton.

### 3.2 Resource labels

| Label | Resource |
|---|---|
| R-AUTH | Future per-user UserAuthorizationFence; not implemented in reviewed runtime |
| R-LIFE | Future G34 generation/close operation and step rows; no concrete adapter in reviewed runtime |
| R-USERREM | user_reminders settings, enabled gate and overview next_at |
| R-TASK | action_tasks task state, title, due_at, schedule_locked, plan identity |
| R-TASKREM | task_reminders enabled, next_at and last_sent_at |
| R-TASKEVENT | task_schedule_events history |
| R-PLAN | action_plan_revisions and diagnostic/plan linkage |
| R-EXTOP | Generic ExternalOperation lease/receipt/audit; contracts exist but reminder runtime adapter is absent |
| R-AUDIT | future append-only audit/outbox resources, subject to approved retention |
| R-PAYLOCK | payment_user_locks; payment-owned serialization only |

## 4. Writer-to-resource matrix

| Writer / callsite | Reads | Writes | Current transaction/serialization | Gap relevant to reminder delivery |
|---|---|---|---|---|
| finalize_diagnostic (commercial_storage.py) | diagnostic_progress, prior profile/plan/task state | user profile, diagnostic snapshot, progress deletion, action_tasks, task_reminders, user_reminders, plan revision/link and task state | One get_db connection and one local commit; no R-AUTH/R-LIFE claim visible | A worker that already selected an old occurrence is not fenced by plan replacement |
| add_plan_tasks | prior open/done tasks and plan summary | archives action_tasks, disables old task_reminders, inserts new action_tasks/task_reminders, action_plan_revisions | One local transaction/commit | No shared fence with a concurrent worker's final check/send |
| complete_task | exact open task | action_tasks status/completed_at; task_reminders.enabled=0 after one-row task update | One local transaction; conditional status='open' | Does not invalidate a previously authorized worker through a shared fence; stale worker may already be sending |
| _rebalance_overdue_tasks_in_transaction / rebalance_overdue_tasks | open task rows, due dates, schedule_locked | action_tasks.due_at; task_reminders.next_at/last_sent_at; task_schedule_events | Caller-owned connection for helper; public wrapper opens/commits its own get_db transaction; task UPDATE checks old due_at/status/schedule_locked | No schedule revision shared with worker; old worker may later advance new reminder time |
| reschedule_task | current open task due_at | action_tasks.due_at/schedule_locked; task_schedule_events; task_reminders.next_at/last_sent_at | One local transaction; conditional update compares old due_at | Does not compare a worker occurrence ID/revision; old worker can overwrite task reminder schedule after send |
| carry_forward_archived_task | archived source task, active plan, duplicate title | successor action_tasks row, task_reminders row | One local transaction; unique partial index on supersedes_task_id is source-defined; insert uses ON CONFLICT DO NOTHING | No UserAuthorizationFence; two-session/live index behavior still requires isolated DB proof |
| set_reminder_interval_hours | user_reminders settings; open task reminders with last_sent_at | user_reminders interval/next_at; task_reminders next_at for sent open tasks | One local transaction; no fence or occurrence revision | Can change due occurrence while worker is between due read and send/advance |
| set_reminder_timezone | user_reminders settings | timezone_name and overview next_at when enabled | One local transaction; no fence or occurrence revision | Existing selected overview occurrence can become stale |
| set_reminder_daily_time | user_reminders settings | daily_time and overview next_at when enabled | One local transaction; no fence or occurrence revision | Existing selected overview occurrence can become stale |
| set_reminders | user_reminders settings | enabled and overview next_at | One local transaction; no task reminder rows changed | Parent opt-out gate can change after worker final check but before Telegram invocation |
| get_due_reminders / is_reminder_due | user_reminders | none | Separate read transactions | Due selection and final recheck are not a durable claim or authorization marker |
| advance_reminder | current user_reminders settings | user_reminders.next_at/updated_at | New local transaction; update predicate checks user and enabled only | No expected occurrence/revision CAS; old completion can advance a newer schedule |
| get_due_task_reminders / is_task_reminder_due | task_reminders, action_tasks, user_reminders | none | Separate read transactions | Final recheck does not claim occurrence or compare captured title/due_at revision |
| advance_task_reminder | user_reminders interval, current task open state | task_reminders.next_at/last_sent_at | New local transaction; update by user/task/enabled plus EXISTS open task | No expected old next_at, due_at or revision; stale worker may overwrite reschedule |
| revoke_privacy_consent | user data and AI reconciliation rows | deletes privacy/profile/plan/task/reminder/AI rows; retains subscription/payment ledger | One local transaction; no shared close fence | Can delete reminder/task state after worker check; in-flight Telegram send has no durable evidence handoff |
| delete_account_data | user data and AI reconciliation rows | deletes user product/task/reminder/AI rows; marks subscriptions cancelled and auto_renew=0 | One local transaction; does not acquire payment_user_locks in this function | Account-close sequence is not a G34 durable operation; no shared reminder fence |
| reminder_worker (commercial.py) | due lists, privacy consent, subscription, final due checks | invokes Telegram; then calls advance_* | Separate DB transactions before/after network await; local delivery_attempted only for task path | No atomic claim/authorization/send receipt; ambiguity and cross-process duplicate risk |

## 5. Current lock-order evidence by path

### 5.1 Reminder settings and task lifecycle

The reviewed reminder/task writers do not explicitly acquire a common row lock before touching their local tables. PostgreSQL will apply row-level write locks for UPDATE/DELETE/INSERT operations, but the order is a consequence of each function's statement order and query plan, not a declared common resource hierarchy.

The task paths generally mutate action_tasks before task_reminders:
- completion: update action_tasks, then disable task_reminders;
- adaptive rebalance: conditional update action_tasks, then update task_reminders, then insert task_schedule_events;
- manual reschedule: read action_tasks, update action_tasks, insert task_schedule_events, upsert task_reminders;
- plan rebuild: archive action_tasks, disable task_reminders, insert action_tasks/task_reminders, then plan revision;
- carry-forward: read source/active plan, insert successor action_tasks, then insert task_reminders.

Settings paths generally mutate user_reminders first and then, for interval changes, update task_reminders for sent open tasks. The worker reads due rows across task_reminders/action_tasks/user_reminders and later mutates task_reminders or user_reminders in a separate transaction.

These local statement sequences are not enough to prove a global lock order. No transaction currently combines R-AUTH, R-LIFE, R-EXTOP and the reminder/task resources.

### 5.2 Consent revoke and account deletion

revoke_privacy_consent deletes task_reminders, task_schedule_events, action_tasks and user_reminders as part of a broader deletion transaction. delete_account_data does the same and updates subscriptions, but it does not acquire payment_user_locks. G200/G202/G215 separately identify that account-close/payment race and the lack of a common authorization fence.

A reminder worker may have completed its last eligibility read before either deletion transaction commits. The current code has no durable invocation marker to distinguish a not-yet-started send from a potentially accepted Telegram request.

### 5.3 ExternalOperation and G34

Generic ExternalOperation contracts exist, and G148 Option A is approved architecturally. However, the reviewed reminder worker still uses legacy get_due → check → send → advance functions. No concrete reminder-to-ExternalOperation adapter or shared TransactionManager is wired in the current runtime.

G34 remains a proposal awaiting G34-O1..O5. Account deletion/revoke must use explicit lifecycle phases and durable evidence. G34-O4 concerns lifecycle completion notifications, not the ordinary reminder worker.

## 6. Candidate resource order — still not proven

The only permissible current statement is that G203/G215 provide a conditional candidate:

1. R-AUTH — per-user authorization fence first;
2. R-LIFE — only for a transaction participating in lifecycle close/revoke;
3. one domain serialization resource — reminder occurrence/ExternalOperation lease as specified by the eventual adapter;
4. domain rows in one proven local order — reminder settings/task/reminder rows and any schedule event rows;
5. audit/outbox rows last.

The exact order between reminder occurrence lease and generic ExternalOperation lease is unresolved. The implementation should avoid two independent leases if one canonical ExternalOperation lease can own the provider effect and the occurrence can be a correlated domain identity. If two resources are required, their acquisition order must be explicit and tested.

Rules carried forward:
- never acquire R-AUTH after any domain lock;
- never hold a DB transaction/row lock across Telegram I/O;
- do not acquire a payment mutex as a substitute for R-AUTH;
- do not call connection-owning legacy helpers inside a composed UoW;
- if cross-context atomic composition cannot be proven, use short durable phases and evidence-bearing handoffs.

## 7. Missing proof obligations

| ID | Proof obligation | Evidence required |
|---|---|---|
| G242-P01 | Complete writer inventory | Repository-wide AST/callsite inventory for all reads/writes of user_reminders, task_reminders, action_tasks and task_schedule_events |
| G242-P02 | Authorization fence coverage | Every mutating/authorizing path either acquires R-AUTH first or has a documented safe exemption |
| G242-P03 | Task/reminder CAS | Expected occurrence ID and schedule revision on every worker finalization; all task/settings writers increment revision |
| G242-P04 | Generic ExternalOperation composition | One canonical lease/identity for reminder send or a proven order if multiple resources remain |
| G242-P05 | G34 close handoff | Close fence and reminder authorization have deterministic precedence without hidden nested UoW |
| G242-P06 | PostgreSQL wait graph | Independent-session lock tests for every overlapping writer pair and mixed close/send transaction |
| G242-P07 | SQLite parity | Independent-connection serialization, BEGIN behavior, rollback and stale worker tests |
| G242-P08 | Constraint/index proof | Source DDL plus approved isolated test DB catalog for unique occurrence identity, FK/ownership and due/lease indexes |
| G242-P09 | Worker topology | Verified deployment replica/singleton configuration or proof that DB claims safely support multiple workers |
| G242-P10 | Recovery | Crash injection before marker, after marker, after provider success and before receipt/schedule commit |
| G242-P11 | Privacy/retention | D-06 and O-113 decisions for occurrence/receipt/evidence fields, deletion and backup behavior |

## 8. Required future acceptance cases

- A242-01: every reminder/task writer is represented in the AST/callsite manifest with current source fingerprints.
- A242-02: no user-scoped writer bypasses the authorization fence without an explicit documented exemption.
- A242-03: all invalidating schedule writers increment the schedule revision atomically with the schedule mutation.
- A242-04: authorization transaction checks current consent, entitlement, opt-in, task state and exact occurrence revision.
- A242-05: task completion and reminder authorization race; exactly one linearized outcome is accepted.
- A242-06: manual reschedule and reminder authorization race; stale occurrence cannot send after reschedule wins.
- A242-07: auto-rebalance and reminder authorization race; stale worker cannot overwrite next_at.
- A242-08: opt-out and reminder authorization race; opt-out wins if committed first.
- A242-09: timezone/time/interval change and overview authorization race; revision CAS prevents stale advancement.
- A242-10: revoke/account close and reminder authorization race; close/revoke precedence follows approved fence contract.
- A242-11: generic ExternalOperation claim and reminder occurrence identity cannot produce two sends for one occurrence.
- A242-12: two PostgreSQL sessions and two SQLite connections prove one valid claim and stale-fence rejection.
- A242-13: all local transaction rollback/failure injection cases leave no orphan task/reminder/operation state.
- A242-14: no network call occurs inside any DB transaction or while row locks are held.

These are proposed criteria. No tests were authored or run by G242.

## 9. Permission and release boundary

G242 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema, migration or DB operation;
- no Neon inspection;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow change.

Reminder delivery remains blocked on G240/G241 owner decisions, D-06, O-113, G34 integration, concrete adapters, global lock-order proof and isolated two-backend concurrency evidence.

## 10. Next safe step

G243 should close the repository-wide source inventory gap for reminder/task storage callers and SQL table references using a read-only AST/source scan, then reconcile that result against G54's stale commercial.py fingerprint. Do not edit the manifest or source as part of that scan; if regeneration is needed, request the specific permission separately.
