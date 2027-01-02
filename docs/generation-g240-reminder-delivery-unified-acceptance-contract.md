# G240 — Unified Reminder Delivery Acceptance Contract

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only consolidation of G233, G236, G238 and G239.

## 1. Purpose and authority

G240 consolidates reminder schedule, task lifecycle, worker race, authorization and time-semantics findings into one target contract. It is an acceptance specification, not an implementation.

The contract preserves approved architectural direction:
- O203-04: the durable UserAuthorizationFence authorization boundary is the linearization point for a reminder send.
- O203-05: the proposed global lock hierarchy remains conditional on complete proof; it is not declared proven here.
- G148 Option A and O150-01..08: use the generic ExternalOperation mechanism for external side effects; do not introduce a separate reminder-only external-operation journal.
- Telegram network I/O must remain outside database transactions.
- An ambiguous external result must not trigger an automatic resend.

These approvals do not authorize source edits, tests, schema/migrations, database/Neon access, Telegram calls, compile, Actions, production changes, deployment, merge or PR workflow changes. Those permissions remain separate.

## 2. Exact reviewed baseline

The consolidated findings are based on these branch files and blob fingerprints:

| File | Blob SHA |
|---|---|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| tests/test_commercial_storage.py | a79620fcdc5f456ae84ecab0b6ab106d29da63e7 |
| tests/test_postgres_integration.py | a5f09c7499cfe40c19d5d898bd32f70011e9590d |

Relevant prior documents: G233 (consent race and ambiguous Telegram outcomes), G236 (task/reminder lifecycle transitions), G238 (worker execution and race windows), and G239 (timezone, interval, DST and task-date semantics).

No runtime behavior or live database state is inferred from these static fingerprints.

## 3. Existing behavior and defects to close

### 3.1 Worker and lifecycle

The current process starts polling and one reminder worker as separate asyncio tasks. handle_as_tasks=False serializes update handlers in that polling loop, but does not serialize the reminder worker with them. A second process/replica is not excluded by the local asyncio topology.

Current ordinary reminders perform due selection, consent check, entitlement check, final due check, Telegram send and schedule advancement through separate calls. The ordinary exception path advances the schedule even when an exception happened before Telegram invocation.

Current task reminders similarly perform separate reads and send. Their delivery_attempted marker is in-memory only. An exception after the marker advances the schedule, even though Telegram may or may not have accepted the message. Restart loses the marker.

Current task completion, reschedule, plan archive/rebuild and reminder row changes are generally coordinated within their own database transactions. However, the worker's final check and external send are outside those transactions. A stale worker can send after completion/reschedule or overwrite a newer task reminder schedule when it later advances by user/task ID without comparing the selected occurrence or schedule revision.

### 3.2 Time semantics

The existing behavior is intentionally split:
- Ordinary overview reminders use local calendar-day multiples (24/48/72/168 hours interpreted as 1/2/3/7 local days) at the configured IANA-zone wall-clock time. UTC elapsed duration may vary around DST.
- The first task reminder is anchored to the task's canonical due_at instant, not the ordinary daily wall-clock setting.
- Task repeats use exact elapsed hours from the prior delivery timestamp; their local wall-clock display can shift across DST.
- Changing interval recalculates repeats for already-sent open tasks from last_sent_at + new interval; unsent first occurrences remain anchored to due_at.
- Re-enabling reminders can make overdue task reminders immediately eligible.
- Task reminder text currently formats the stored due timestamp's date component without converting it to the user's timezone.
- Spring-forward nonexistent local time has one tested normalization case; fall-back fold behavior is not explicitly specified.

These are source-confirmed observations, not a declaration that all current behavior is the desired product behavior.

## 4. Canonical domain separation

The implementation must keep these concerns distinct:

1. Schedule — when an occurrence becomes due, including timezone and interval rules.
2. Occurrence — one immutable, identifiable instance of a schedule.
3. Authorization — whether user, subscription, consent, reminder settings, task state and lifecycle close state permit this occurrence to be sent.
4. External operation — one Telegram send attempt, represented through the approved generic ExternalOperation mechanism.
5. Delivery evidence — provider response or the fact that the outcome is uncertain.
6. Schedule advancement — moving the next occurrence only after the current occurrence has an accepted terminal outcome and its schedule revision still matches.

A mutable next_at field alone is not an occurrence identity. Reminder-specific occurrence data should be attached to or correlated with the generic ExternalOperation record and its audit/evidence model. Do not create a second standalone reminder delivery journal unless a future owner decision explicitly changes the approved G148 direction.

## 5. Occurrence identity and immutable schedule revision

### 5.1 Common identity

Every scheduled send must have a stable occurrence key derived from immutable, non-secret fields. Candidate components:
- reminder class: overview or task;
- owner/user ID;
- reminder resource ID (user reminder or task reminder);
- schedule revision, monotonically increased whenever a change supersedes the current schedule;
- scheduled instant in canonical UTC representation;
- occurrence sequence or deterministic occurrence discriminator.

The exact serialized identity and hashing scheme must conform to the approved ExternalOperation identity/fingerprint rules. Do not place raw Telegram charge IDs, bot tokens, message text, financial answers or other secrets in the identity/fingerprint.

A repeat occurrence gets a new identity. A retry/reconciliation of the same occurrence retains the same identity and must not silently create a new send operation.

### 5.2 Schedule revision

A schedule revision must change when any event invalidates an already selected occurrence, including:
- manual task reschedule;
- automatic task rebalance;
- task completion or archive/rebuild;
- user reminder disable/enable or schedule replacement, according to the final opt-out policy;
- timezone/daily-time change affecting an overview occurrence;
- interval change affecting a future repeat;
- privacy revoke or account close where the authorization contract invalidates outstanding work.

An implementation may use a dedicated integer revision or a versioned immutable schedule snapshot, but it must provide an atomic compare-and-set. Timestamp equality alone is insufficient if a schedule can be changed away and later back to the same timestamp.

### 5.3 Task message snapshot

Message content must be based on the same task/schedule revision that was authorized. The final authorization transaction must either load the current task title and due date and persist a minimal immutable message snapshot, or prove that the occurrence snapshot still matches the current task revision. A stale due-list result must never be used after the revision changes.

Privacy and retention design for message snapshots remains subject to D-01/D-09/O-113 review. Do not retain full financial or chat content as reminder evidence.

## 6. Durable occurrence and external-operation lifecycle

The following is the required logical state model. Names may be mapped to the generic ExternalOperation vocabulary during adapter design, but semantics must remain equivalent.

| State | Meaning | Permitted next transitions |
|---|---|---|
| READY | Occurrence is due and has no active claimant | CLAIMED, CANCELLED, SUPERSEDED |
| CLAIMED | One worker owns a lease; provider invocation is not yet authorized/started | RUNNING only after durable authorization and invocation marker; safe release only with proof provider call never started; CANCELLED, SUPERSEDED |
| RUNNING | Durable invocation marker committed; Telegram call may be in progress or may have happened | SENT, DEFINITIVE_FAILED, UNKNOWN |
| SENT | Telegram returned a successful send response and its receipt was durably stored | terminal for this occurrence; schedule advancement may be finalized atomically with receipt |
| DEFINITIVE_FAILED | Provider definitively rejected the request and evidence is stored | bounded policy may create a new attempt only if rejection proves no delivery; otherwise terminal/review |
| UNKNOWN | Invocation may have been accepted but no conclusive response was persisted | NEEDS_REVIEW or evidence-based reconciliation to SENT/safe failure; never automatic resend |
| NEEDS_REVIEW | Automated evidence is insufficient or contradictory | operator/evidence-based resolution only; no blind resend |
| CANCELLED | Authorization or schedule was invalidated before invocation marker | terminal |
| SUPERSEDED | A newer schedule revision replaced this occurrence before invocation marker | terminal |

Required invariants:
- Lease owner, lease expiry and monotonically increasing fencing token are durable.
- Every state mutation checks expected state, owner/token and fencing version (CAS).
- Expired CLAIMED may be released only with durable proof that provider invocation never began.
- Expired RUNNING becomes UNKNOWN, never READY automatically.
- A stale worker cannot finalize, advance schedule or overwrite a newer revision.
- No transaction is held open during Telegram network I/O.
- A provider success receipt and local schedule advancement are committed together where possible. If provider succeeded but the local transaction failed, the durable RUNNING operation remains recoverable and must not be resent.
- DEFINITIVE_FAILED is allowed only when provider evidence proves the request was rejected and not accepted. Generic timeout, connection reset, process crash or unknown server error is not definitive rejection.

Treat Telegram send as potentially non-idempotent unless a documented provider idempotency facility is verified. Do not assume the bot can query an arbitrary prior outbound send by a locally generated occurrence key. The available authoritative reconciliation evidence and any operator workflow must be specified before enabling automatic recovery.

## 7. Authorization and close-fence linearization

### 7.1 Required authorization transaction

Before a worker can invoke Telegram, one database transaction must:
1. acquire/check the approved per-user UserAuthorizationFence using the globally agreed order once proven;
2. verify that the fence generation is current and the user is not in a close/revoke state that blocks sends;
3. verify current privacy consent;
4. verify active subscription where the reminder class requires it;
5. verify parent reminder opt-in and applicable reminder settings;
6. for task reminders, verify the task remains open, not archived, and the task/reminder revision and due occurrence still match;
7. verify the worker's claim lease and fencing token;
8. write the durable RUNNING invocation marker and immutable occurrence authorization evidence;
9. commit.

The commit of this authorization/invocation marker is the send linearization point approved in O203-04. The Telegram call begins only after the transaction commits.

### 7.2 Ordering outcomes

- If privacy revoke, opt-out, subscription expiry, task completion/reschedule or close fence commits before authorization, the occurrence must not be sent.
- If authorization/invocation marker commits first, a later revoke/opt-out/close cannot pretend the provider call never started. It must preserve minimum evidence needed to resolve the potentially in-flight operation; it may independently suppress future occurrences.
- Account close must coordinate through G34. A reminder send must not bypass a pending/active close procedure. Exact cross-context transaction and lock order remain unproven and require G34 owner decisions and adapter design.
- Privacy revoke must not implicitly cancel a subscription; the existing distinction remains.
- /reminders off must remain available after subscription expiry and must prevent new authorizations after its change commits.
- Do not hold the user fence or database locks while calling Telegram. The durable marker commits first; external I/O follows outside the transaction.

### 7.3 Task writers and schedule writers

Every task/reminder writer that can invalidate an occurrence must participate in the same serialization protocol or use an equivalent CAS proven to conflict with the authorization transaction. This includes completion, manual reschedule, automatic rebalance, archive/rebuild, carry-forward, opt-out, consent revoke and account close.

This is a required invariant, not proof that current writers already acquire the fence. G215's global wait-for graph and lock-order proof remains open. The provisional O203-05 hierarchy must not be described as final until all callers, foreign keys, advisory locks, row locks and transaction boundaries are accounted for.

## 8. Provider call and evidence rules

1. Commit RUNNING before the Telegram call.
2. Call Telegram outside all DB transactions.
3. On a successful response, capture the minimal provider receipt available (chat/user target reference, Telegram message ID, provider response timestamp and occurrence/operation ID). Avoid retaining message body unless separately approved.
4. On a documented definitive rejection, persist DEFINITIVE_FAILED with a normalized safe error classification; do not store tokens or sensitive request payloads.
5. On timeout, transport failure, process crash, response parse failure after possible acceptance, or any result that cannot prove rejection, persist or recover as UNKNOWN.
6. A crash after provider success but before local receipt commit leaves the operation unresolved. It must be reconciled using trustworthy evidence; it must not be resent merely because no local receipt exists.
7. Schedule advancement must be conditional on the same occurrence ID and expected schedule revision. A successful old send cannot advance a newer schedule.
8. If no authoritative provider evidence can distinguish sent from not sent, leave NEEDS_REVIEW and require a documented owner/operator policy. Do not invent a safe retry.

## 9. Schedule advancement and lifecycle integration

### 9.1 Ordinary overview reminder

On confirmed send, atomically:
- mark the exact occurrence SENT;
- persist its provider receipt;
- advance the overview schedule only if the current schedule revision equals the occurrence's expected revision;
- compute the next local-calendar occurrence using the accepted timezone/fold policy;
- append the transition/audit event within the approved retention boundary.

If the revision changed, keep the old occurrence's receipt but do not modify the new schedule. A concurrent opt-out, timezone change or schedule replacement must win through revision/fence CAS.

### 9.2 Task reminder

On confirmed send, atomically:
- mark the exact task occurrence SENT;
- persist the minimal provider receipt;
- advance only if task is still open and task/reminder revision still matches;
- calculate the repeat from the accepted task-repeat rule;
- preserve the task due instant and schedule history.

A concurrent completion/archive/reschedule must invalidate the old occurrence. A stale successful send receipt may be retained for audit/reconciliation but cannot reopen a task or overwrite the new due time.

### 9.3 Local commit failure after provider success

If Telegram returns success but the local finalization transaction fails:
- keep the durable operation at RUNNING or move to UNKNOWN on recovery;
- retry only the local evidence/finalization transaction using captured response evidence;
- never call Telegram again for that occurrence;
- schedule advancement and receipt must be idempotent and fenced by occurrence/revision.

## 10. Time and product semantics — explicit acceptance register

The following defaults are recommendations only. They are not approved product decisions.

| ID | Question | Recommended default | Status |
|---|---|---|---|
| R240-D01 | DST fall-back: first or second instance of an ambiguous local wall time? | Choose first occurrence (fold=0) consistently, document and test it; retain existing spring-forward normalization. | OPEN — owner decision required |
| R240-D02 | Task due-date display: UTC date or user's local calendar date? | Use user's configured IANA timezone for display in reminder text, /calendar and reschedule confirmation; keep canonical stored instant unchanged. | OPEN — owner decision required |
| R240-D03 | Re-enable after opt-out when task reminders are overdue: immediate, shift or suppress? | Suppress stale overdue occurrences and schedule the next valid occurrence from re-enable time, avoiding a burst of old reminders. | OPEN — owner decision required |
| R240-D04 | Shortened interval makes a sent task reminder immediately overdue? | Preserve last_sent_at + new interval; immediate eligibility is allowed but must be shown/accepted in settings help. | OPEN — owner decision required |
| R240-D05 | Worker topology: deployment singleton or database-backed claims? | Prefer database-backed atomic claims/fencing, with an optional deployment singleton as operational safeguard. | OPEN — architecture/operations decision required |
| R240-D06 | First task reminder vs daily wall-clock setting? | Keep first task occurrence anchored to task due_at; daily wall-clock setting controls overview reminders only. | PROPOSED — consistent with current message, owner confirmation required |
| R240-D07 | Task repeat cadence across DST? | Keep exact elapsed interval from last successful delivery, not local calendar wall-clock cadence. | PROPOSED — consistent with current implementation, owner confirmation required |

Additional proposed invariants:
- Overview intervals 24/48/72/168 remain local calendar-day multiples at selected wall-clock time unless owner chooses otherwise.
- Task repeats remain exact elapsed hours from the last successful delivery, not from an ambiguous failed attempt.
- A first task occurrence remains tied to the task's canonical due instant; timezone affects presentation, not the stored instant.
- Changing timezone/daily time while disabled must not accidentally release old occurrences; enabling must create a new accepted schedule revision.
- No product choice above may be silently implemented from a general instruction to continue.

## 11. Persistence, schema and migration requirements

The eventual schema must support, at minimum:
- stable occurrence/operation identity and unique constraint;
- reminder class/resource identity and expected schedule revision;
- state, attempt number, lease owner, lease expiry, fencing token and timestamps;
- immutable authorization marker/generation and minimal consent/entitlement decision evidence;
- generic ExternalOperation correlation and workflow linkage where appropriate;
- minimal provider receipt or normalized definitive failure evidence;
- UNKNOWN/NEEDS_REVIEW and operator resolution evidence;
- idempotent schedule advancement receipt;
- indexes for due READY occurrences, expired CLAIMED/RUNNING recovery and per-user/resource lookup;
- constraints preventing impossible state/field combinations and duplicate active claims.

Do not finalize physical DDL until G34-O1..O5, D-01/D-02/D-08/D-09, O-113 retention/legal decisions, generic ExternalOperation adapter design and full lock-order proof are resolved.

### SQLite/PostgreSQL parity

The same invariants must hold in both backends:
- one claimant for an occurrence under concurrent workers;
- CAS/fencing rejects stale lease owners;
- a schedule revision change prevents stale advancement;
- RUNNING recovery becomes UNKNOWN;
- authorization and close/opt-out transitions serialize deterministically;
- receipt + schedule advancement commit atomically;
- rollback leaves no partial receipt/schedule mutation.

SQLite-specific locking and PostgreSQL row/advisory locks may differ internally, but observable semantics must match. No assumption of parity based solely on shared SQL text is acceptable.

### Migration and rollback

1. Inventory current reminder rows and existing schema/index state in an approved isolated test database; do not inspect production as part of this documentation task.
2. Add schema additively through a versioned migration, not an unreviewed startup initializer side effect.
3. Backfill only data that can be mapped unambiguously to a current schedule revision. Do not fabricate historical send receipts or infer that an old attempted send succeeded.
4. Quarantine ambiguous legacy due/attempt states; do not automatically replay them.
5. Run parity and concurrency acceptance on isolated SQLite and PostgreSQL test databases.
6. Readiness must verify schema version, required indexes/constraints, operation repository, authorization fence and recovery worker before enabling the new dispatcher.
7. Rollback must stop new claims first, preserve RUNNING/UNKNOWN evidence, and retain a safe read-only/legacy schedule view. Never delete unresolved operation evidence as part of rollback.
8. Production cutover, DB migrations and worker enablement require separate explicit approval and a recovery plan.

## 12. Acceptance and failure-injection matrix

### Occurrence and claim

- A240-01: repeated due-list reads produce the same occurrence identity for the same schedule revision.
- A240-02: a new schedule revision produces a distinct occurrence identity.
- A240-03: two workers claim the same occurrence concurrently; exactly one valid lease/fence wins.
- A240-04: stale lease owner/token cannot mark RUNNING, SENT, advance schedule or mutate audit state.
- A240-05: expired CLAIMED is released only with durable proof invocation did not start.
- A240-06: expired RUNNING becomes UNKNOWN and is never automatically reclaimed for send.

### Authorization and races

- A240-07: revoke/opt-out committed before authorization prevents send.
- A240-08: subscription expiry before authorization blocks paid reminder; opt-out remains available after expiry.
- A240-09: task completion/archive/reschedule before authorization invalidates the old occurrence.
- A240-10: close fence before authorization prevents send; send authorization before close preserves in-flight evidence and blocks subsequent occurrences according to G34.
- A240-11: task title/due-date change after due-list read cannot send a stale message snapshot.
- A240-12: old successful send cannot overwrite a newer schedule revision.
- A240-13: concurrent reschedule/complete and send authorization have deterministic fence/CAS outcomes.

### Provider and recovery

- A240-14: durable RUNNING marker commits before Telegram invocation.
- A240-15: Telegram success stores minimal receipt and advances schedule atomically.
- A240-16: definitive rejection is distinguished from timeout/connection loss.
- A240-17: timeout after possible acceptance becomes UNKNOWN and does not resend.
- A240-18: crash after marker/before provider response recovers as UNKNOWN.
- A240-19: crash after provider success/before local commit reconciles receipt without a second send.
- A240-20: no authoritative evidence leaves NEEDS_REVIEW and blocks resend.
- A240-21: storage failure before provider invocation does not advance schedule or mark provider failure.
- A240-22: local schedule commit failure after success does not trigger a new Telegram send.

### Time semantics and lifecycle

- A240-23: overview local wall-clock schedule remains stable through DST under selected fold/gap policy.
- A240-24: task first occurrence remains anchored to due instant.
- A240-25: task repeat uses exact elapsed interval and is tested across DST.
- A240-26: interval changes while enabled/disabled follow accepted revision policy.
- A240-27: opt-out/re-enable follows the approved overdue-occurrence policy.
- A240-28: task date display is consistent across reminder text, /calendar and reschedule confirmation.
- A240-29: plan rebuild, archive, completion and carry-forward invalidate only the appropriate old occurrences.
- A240-30: privacy revoke and account delete preserve required unresolved external-operation evidence and obey G34.
- A240-31: no orphan reminder/operation references after task deletion, rollback or carry-forward conflict.

### Cross-backend and operations

- A240-32: SQLite two-connection/two-worker claim and CAS tests pass.
- A240-33: PostgreSQL two-session/two-worker claim and CAS tests pass.
- A240-34: both backends pass identical state-transition and rollback contracts.
- A240-35: restart recovery, worker lease expiry and readiness behavior are proven.
- A240-36: deployment topology proves either one enforced worker or safe multiworker DB claims.

All cases are proposed acceptance criteria. No tests were authored or run by G240.

## 13. Implementation dependency order and approval gates

1. Close owner/product decisions R240-D01..D07 that affect behavior.
2. Close G34-O1..O5 and D-01/D-02/D-08/D-09/D-10 plus O-113 legal/retention gates where applicable.
3. Complete G215 global wait-for graph and lock-order proof; reconcile UserAuthorizationFence, lifecycle, reminder and ExternalOperation resource ordering.
4. Freeze generic ExternalOperation adapter contract for reminder send and trusted provider evidence.
5. Approve exact source-file scope for schema-independent pure contracts and persistence adapters.
6. Separately approve schema/migration and isolated test-database work.
7. Implement durable occurrence identity, claim/fencing, authorization marker and recovery.
8. Integrate ordinary and task schedules with revision CAS and accepted time semantics.
9. Author and run isolated SQLite tests; separately authorize PostgreSQL test branch/database use.
10. Complete failure injection, worker restart and multiworker proof.
11. Review release evidence/readiness and request separate production/deployment approval.

No stage is implicitly authorized by the next stage. A broad «Продолжай» permits documentation/static analysis only under the current project restrictions.

## 14. Release gate

Reminder delivery is NOT release-ready until all of the following are evidenced:
- owner time/opt-in decisions are closed;
- authorization and G34 close-fence integration is implemented and concurrency-proven;
- global lock order is proven;
- durable occurrence identity, lease/fencing, RUNNING marker, receipt, UNKNOWN and reconciliation are implemented;
- stale schedule CAS is implemented;
- SQLite/PostgreSQL parity and two-worker tests pass;
- all failure-injection cases relevant to provider ambiguity and local commit failure pass;
- retention, privacy notice and deletion behavior are legally reviewed;
- deployment topology and operational recovery are documented.

A static contract or passing fake/in-memory tests alone does not close these gates.

## 15. Non-actions

G240 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema, migration or database operation;
- no Neon inspection;
- no Telegram/provider API call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, PR retarget/close or workflow change.

## 16. Next safe step

G241 should be a decision-and-proof packet, not an implementation:
1. isolate the seven R240 time/operations choices into a concise owner decision sheet;
2. map each choice to exact user-facing strings and current command behavior;
3. identify G34 and O-113 dependencies for each choice;
4. continue G215 lock-order proof without modifying source;
5. prepare the exact future source/schema/test permission request only after blockers are enumerated.
