# G296 — WP01-D: ограниченные пакеты реализации, зависимости и границы разрешений

Дата: 2026-12-24  
Репозиторий: golenkov011/anti-poverty-bot  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Исходный HEAD: d37217269f3e71d2dd1c859961b4098dfae44245 (G295)  
Тип работы: documentation-only; разбиение выявленных разрывов на ограниченные будущие work packages.

## 0. Статус и назначение

G296 переводит выводы G295 в последовательность небольших, проверяемых пакетов реализации. Это **не разрешение на реализацию** и не подтверждение готовности к production.

G295 зафиксировал текущие legacy paths: payment locks с несколькими владельцами, lock acquisition внутри ExternalOperationCoordinator caller-owned методов, не подключённый к runtime TransactionManager, отсутствие fence/E в AI и reminder flows, несовместимые AI lock orders, отдельный ReminderLease Protocol и не подключённый GenerationRepository.

Цель G296:
- разделить изменения по владельцам ресурсов и бизнес-доменам;
- исключить параллельное редактирование общих storage modules без очередности;
- определить обязательные входные доказательства и acceptance gates;
- зафиксировать, что каждый пакет требует отдельного узкого разрешения;
- не смешивать SQLite/PostgreSQL adapter, schema migration и production rollout в одну задачу.

## 1. Исходная база и подтверждённые fingerprints

G295 commit: d37217269f3e71d2dd1c859961b4098dfae44245.  
G295 file SHA: 9567de2e350d27011146b6a7ba81c9a360553d1e.  
Ветка на момент создания G296 должна быть проверена по HEAD; ожидаемый исходный HEAD — G295 commit.

Последняя проверенная source baseline из G295:

| Файл | Blob SHA |
|---|---|
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17 |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 |
| transaction_manager.py | 3eac899ac1f0e13f55b5da2c40f6efed86cbd608 |
| transaction_uow.py | 2e25c4a1aaa11def71d05e7a495d00e92ca548e1 |
| sqlite_transaction_session.py | 356e84320c5a4256ce08023ee4183aed82ed3e31 |
| user_authorization_fence.py | c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |

Before any implementation package is considered, these fingerprints must be refreshed against its actual target branch HEAD. If any relevant file changed, the package must be re-audited and its file/line scope updated.

## 2. Package dependency graph

The recommended order is sequential at shared storage boundaries:

S0 — exact source/caller inventory and adapter feasibility  
↓  
WP-A — common TransactionManager application wiring and ExternalOperation ownership seam  
↓  
WP-B — payment lock ownership and payment workflow migration  
↓  
WP-C — AuthorizationFence close/revoke and payment precedence  
↓  
WP-D — AI accounting, quota/budget and provider invocation  
↓  
WP-E — reminder occurrence + ExternalOperation dispatch  
↓  
WP-F — task/Generation lifecycle integration  
↓  
WP-G — cross-domain close/deletion integration and retention  
↓  
S6 — separately authorized verification and acceptance  
↓  
S7 — separately authorized staged rollout

Dependencies can be refined after S0, but not silently bypassed. In particular:
- WP-D and WP-E require WP-A and the applicable fence/E boundary from WP-C.
- WP-F requires WP-A and an agreed Generation/Task mapping; reminder integration must coordinate with WP-E.
- WP-G depends on payment precedence, AI in-flight operation handling, reminder dispatch fence, and legal retention decisions.
- No parallel edits to commercial_storage.py are proposed. That file is shared by payment, AI, reminder, task and deletion paths; packages touching it must be sequential and rebase against the latest reviewed SHA.

## 3. WP-A — common transaction composition and ExternalOperation lock-neutrality

**Purpose:** establish a real application-owned common transaction boundary before migrating individual workflows.

Candidate files:
- transaction_manager.py
- transaction_uow.py
- sqlite_transaction_session.py
- external_operation_coordinator.py
- external_operation_repository.py
- main.py
- one new backend capability-builder/adapter module, exact path TBD after S0

Bounded scope:
1. Keep one TransactionManager and one physical session per composition.
2. Extend purpose/capability interfaces only for a specifically selected first vertical slice; do not prematurely expose every domain capability.
3. Make ExternalOperation caller-owned methods lock-neutral: prepare_in, claim_in, mark_running_in, finish_in, expire_*_in and reconcile_in must not acquire P/product locks or open nested UoWs.
4. Preserve standalone wrappers only as explicit top-level entrypoints; ensure they cannot be called from an already-owned composition.
5. Keep P acquisition out of ExternalOperationCoordinator. P will be acquired only by PaymentTransactionCapability in WP-B.
6. Ensure a production builder actually binds domain capabilities to the same physical session. Test fakes alone do not satisfy this package.
7. Do not yet migrate reminder/AI/task business logic in WP-A.

Required acceptance:
- One real SQLite session-backed composition proves one begin/commit/rollback/close lifecycle.
- All caller-owned ExternalOperation methods are verified to perform zero domain lock acquisition and zero nested UoW.
- Standalone wrappers are separately covered and cannot accidentally be nested.
- Failure cleanup preserves primary exceptions.
- No schema migration or PostgreSQL adapter claim without separate scope/evidence.

Excluded:
- payment business behavior changes;
- AI, reminder, task and account-close migration;
- DDL/schema/Neon;
- provider API, Telegram, production.

## 4. WP-B — payment P sole ownership and payment workflow migration

**Purpose:** move payment serialization from duplicated legacy SQL into the one PaymentTransactionCapability owner.

Candidate files:
- commercial_storage.py
- commercial.py
- transaction_uow.py
- transaction_manager.py
- payment-specific capability builder/adapter module from WP-A
- external_operation_coordinator.py only if WP-A review finds remaining payment-lock path

Bounded scope:
1. Inventory every writer to payment_user_locks and every caller of payment storage functions.
2. Implement one PaymentTransactionCapability that is the only code path allowed to acquire P.
3. Convert payment storage functions into explicit caller-owned operations that accept the payment UoW/capability; they must not create nested connections or reacquire P.
4. Migrate one end-to-end payment vertical slice at a time: invoice intent/checkout, confirmed payment activation, renewal, refund reservation/finalization, recovery/reconciliation.
5. Preserve immutable payment evidence and current fail-closed behavior.
6. Keep provider calls outside DB transactions; use ExternalOperation markers only after the repository adapter and same-session proof are available.
7. Ensure all recovery preparation/claim/finalization paths have a coherent P precedence, not only the final recovery function.

Required acceptance:
- Exactly one P acquisition per payment composition.
- Payment paths share the same physical session for payment rows and ExternalOperation.
- Account deletion/revoke cannot mutate payment-related rows outside the approved precedence boundary (full close integration remains WP-C/WP-G).
- Concurrent payment/recovery/refund/inbox scenarios prove no duplicate entitlement and no lost confirmed charge.
- Telegram Stars behavior is not guessed; provider-dependent actions remain blocked pending evidence.

Excluded:
- live payment/refund calls;
- production subscriptions or user billing;
- unrelated AI/reminder/task migration.

## 5. WP-C — AuthorizationFence adoption and close/revoke precedence

**Purpose:** connect the pure fence model to durable storage and make it the common authorization boundary.

Candidate files:
- user_authorization_fence.py
- transaction_uow.py
- transaction_manager.py
- sqlite_transaction_session.py and builder/adapter
- bot.py
- commercial.py
- commercial_storage.py
- payment composition from WP-B

Bounded scope:
1. Define durable fence row creation/bootstrap policy, monotonic version, blocked state and fail-closed missing-row semantics.
2. Make all external-effect invocation boundaries lock/check F and persist the marker in the same UoW.
3. Add privacy revoke, AI revoke and account close transitions to F before cleanup or dispatch decisions.
4. Implement payment close precedence through the payment capability from WP-B.
5. Define in-flight operation behavior: marker-before-close remains potentially in-flight and is reconciled; close-before-marker blocks invocation.
6. Do not delete UNKNOWN ExternalOperation evidence as a side effect of ordinary account deletion.

Required acceptance:
- Fence-vs-invocation race on two sessions: close wins => no provider call; marker wins => durable in-flight state is preserved.
- Fence version is stored with the invocation context and stale versions fail closed.
- All relevant writers are inventoried and no handler/worker bypass remains.
- Payment close precedence is tested against every payment writer.

Excluded:
- final legal retention durations and legal conclusions;
- actual deletion of provider-side/Telegram history;
- production close migration without separately approved rollout.

## 6. WP-D — AI request accounting and provider-effect lifecycle

**Purpose:** unify request identity, user quota, global budget, reservation, provider effect and settlement.

Candidate files:
- commercial_storage.py
- commercial.py
- transaction_uow.py
- transaction_manager.py
- external_operation.py / external_operation_coordinator.py / repository adapter
- AuthorizationFence adapter from WP-C

Bounded scope:
1. Before coding, choose and document one physical lock order for Rq/Ac/U/B covering every writer: reserve, settlement, failure, admin prepare/claim/reconcile, AI revoke, privacy revoke and account deletion.
2. Include period-level advisory/global budget lock B in the same wait-for graph.
3. Eliminate the current Rq→Ac→U vs Ac→U→Rq inversion by migrating all writers, not by changing only reconcile_ai_request.
4. Use one UoW for F, consent, entitlement, user quota, global spend reservation, request identity and ExternalOperation marker.
5. Provider invocation occurs after commit; actual usage settles only with trusted provider evidence.
6. If provider call may have started, preserve reservation and ExternalOperation UNKNOWN; do not release based on a generic exception.
7. Fix/retire legacy APIs only after complete caller reachability proof.
8. Require explicit owner values for per-plan quotas and monthly global spend cap; do not promote defaults or historic test values.

Required acceptance:
- Two-session proof for all Rq/Ac/U/B contention pairs.
- Concurrent reserve cannot exceed user quota or global spend cap.
- Revoke-vs-marker ordering proves no unauthorized provider invocation.
- Timeout after provider acceptance remains UNKNOWN with reservation retained.
- Settlement is idempotent and uses exact request/pricing version.
- AI payload and billing evidence obey approved data minimization.

Excluded:
- choosing numeric quotas on the user's behalf;
- live provider calls during tests;
- logging prompts or financial answers;
- production AI enablement.

## 7. WP-E — reminder occurrence and ExternalOperation dispatch

**Purpose:** replace the legacy stale-list/send/advance worker with an atomic fenced dispatch lifecycle.

Candidate files:
- commercial.py
- commercial_storage.py
- reminder_repository.py
- external_operation_coordinator.py / repository adapter
- transaction_uow.py
- transaction_manager.py
- AuthorizationFence adapter from WP-C

Bounded scope:
1. Make ExternalOperation the only provider-effect lease/fencing authority.
2. Resolve ReminderLease in reminder_repository.py: remove duplicate lease authority or redefine it as a typed reference to ExternalOperation lease. Do not run two leases.
3. Preserve ReminderOccurrence as schedule identity/revision only.
4. Replace separate due/recheck/send/advance path with one transaction that validates F, consent, entitlement, task/generation/schedule revisions and writes E invocation marker.
5. Send Telegram only after commit; finalize from authoritative receipt; ambiguous timeout becomes UNKNOWN/NEEDS_REVIEW.
6. Replace disable UPSERT with update-if-present semantics; create/enable remains an explicit separate operation.
7. Ensure stale due-list items cannot resurrect deleted settings or send after close.
8. Apply approved IANA timezone and DST gap/fold policy from O292-07.

Required acceptance:
- Stale worker list vs privacy revoke/delete/disable race produces no resurrection.
- Close-before-marker blocks send; marker-before-close is retained as in-flight.
- Telegram timeout after possible acceptance becomes UNKNOWN and is not automatically resent.
- Task completion/reschedule and Generation close invalidate stale occurrence revision.
- Only ExternalOperation owns provider lease.

Excluded:
- a second reminder lease/queue journal;
- production Telegram send or worker rollout;
- unrelated plan lifecycle changes.

## 8. WP-F — Task and Generation lifecycle integration

**Purpose:** migrate current action_tasks and plan handlers to the approved G34 state/revision model.

Candidate files:
- commercial_storage.py
- commercial.py
- generation_models.py
- generation_repository.py
- legacy_generation_migration.py
- generation adapters to be created only after schema design
- reminder composition from WP-E

Bounded scope:
1. Map each current action_tasks status and action_plan_revisions row to canonical G34 states and immutable graph version.
2. Define per-task/generation monotonic revision and expected-revision CAS; do not treat due_at comparison or plan revision as equivalent without proof.
3. Migrate task create/complete/reschedule/carry-forward/replace paths to one purpose-bound UoW.
4. Make notification worker a separate dispatcher using F + E; lifecycle transitions do not send Telegram directly.
5. Quarantine ambiguous legacy APPLIED records; no automatic replay.
6. Ensure schedule revision changes invalidate stale ReminderOccurrence records.

Required acceptance:
- Full state transition table and illegal transition rejection.
- Stale CAS conflict under two sessions.
- Immutable graph version is preserved across lifecycle instances.
- No duplicate current/legacy dispatcher during cutover.
- Task/reminder writes share the expected transaction boundary.

Excluded:
- reauthoring financial action plan content;
- changing user-visible product features without a separate scope;
- reminder provider effects before WP-E acceptance.

## 9. WP-G — account close, privacy deletion and retention integration

**Purpose:** complete category-based deletion after all domain writers use F/P/E boundaries.

Candidate files:
- bot.py
- commercial.py
- commercial_storage.py
- storage.py
- transaction_uow.py
- transaction_manager.py
- payment/AI/reminder/task adapters from WP-B through WP-F
- deletion/retention policy docs and schema only after legal evidence

Bounded scope:
1. Close account through F first and preserve monotonic fence version.
2. Join payment precedence through P; preserve confirmed payment and accounting evidence.
3. Reconcile or retain in-flight ExternalOperation UNKNOWN records.
4. Delete data by category and legal basis; do not use broad table deletion as a substitute for policy.
5. Keep legal hold narrow, evidenced, time-bounded and access-controlled.
6. Align AI request/usage evidence, consent/audit, payment accounting and backup retention with approved legal schedule.
7. Make close resumable and idempotent after partial provider cancellation or DB failure.

Required acceptance:
- Account close racing with payment, AI, reminder and task operations.
- Every category has owner, legal basis, deletion/retention action and exact period.
- UNKNOWN effects remain reconcilable for the justified retention window.
- Provider cancellation uncertainty is represented as an ExternalOperation, not a hidden side effect before local deletion.
- Repeated close resumes safely without duplicate provider actions.

Excluded:
- legal advice or assumption of operator jurisdiction;
- deletion of Telegram chat history or third-party logs outside bot control;
- production account deletion until explicit rollout approval.

## 10. Shared-file collision and sequencing controls

| Shared file | Packages touching it | Sequencing constraint |
|---|---|---|
| commercial_storage.py | WP-B, WP-C, WP-D, WP-E, WP-F, WP-G | Strictly sequential; refresh SHA and rerun source-to-caller audit after each package |
| commercial.py | WP-B, WP-D, WP-E, WP-F, WP-G | Sequential migration of handlers/workers; do not combine AI and reminder edits |
| bot.py | WP-C, WP-G | Fence close/revoke first; deletion saga only after all domains are fenced |
| transaction_uow.py | WP-A through WP-G | Additive, reviewed interface evolution; no capability exposed before implementation exists |
| transaction_manager.py | WP-A, WP-B through WP-G | Keep one manager; avoid parallel manager abstractions |
| external_operation_coordinator.py | WP-A, WP-B, WP-D, WP-E, WP-G | Lock-neutrality first; later domain compositions call it |
| reminder_repository.py | WP-E | Resolve lease conflict before adapter implementation |
| generation_repository.py | WP-F | Protocol-to-adapter mapping after graph/schema design |
| main.py | WP-A, WP-E | Runtime wiring changes only after corresponding components are ready; one worker owner |

No parallel work is proposed for packages sharing these files. Each implementation package must start from a refreshed branch HEAD and end with a static diff review before the next package begins.

## 11. Verification gates and approval packet format

Each package must receive its own explicit owner approval with:
- package ID and exact included files;
- exact allowed source changes;
- whether test authoring is included;
- exact test command(s), separately approved;
- whether compilation/lint is included;
- explicit exclusions (schema, DB, provider, Telegram, Actions, production, deployment, merge);
- rollback/recovery boundary;
- acceptance criteria and evidence to be returned.

Approval of G296, G294, G295 or any architecture decision is not implementation permission.

Recommended first implementation authorization, if/when desired, is WP-A only, limited to caller-owned ExternalOperation lock-neutrality and the concrete application transaction builder/session composition. Do not combine payment, AI, reminders, tasks or account deletion in that first approval.

## 12. Current permission boundary

G296 is documentation-only. No Python source, tests, compile, SQL/schema, database/Neon, provider API, Telegram, GitHub Actions, production, deployment, merge or PR workflow changes were made or authorized.

The project remains behind S0/S1/S2/S3 evidence gates. No claim is made that the 2027-01-02 target date can be met without reducing scope or bypassing safety gates; G296 does not recommend doing either.

## 13. Recommended next action

The next safe step is a final G297 pre-implementation feasibility audit for WP-A only: enumerate all ExternalOperationRepository/UoW implementations and callers, verify exact SQLite session factory/builder construction and identify whether a production adapter can be added without touching schema. If the required adapter or repository is absent, record the missing dependency rather than inventing a migration. Then request a separate narrowly scoped WP-A approval before any source edit.
