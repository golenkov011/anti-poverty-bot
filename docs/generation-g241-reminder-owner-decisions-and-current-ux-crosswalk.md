# G241 — Reminder Owner Decisions and Current UX Crosswalk

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only owner decision and source crosswalk.

## 1. Purpose

G241 converts the unresolved product/operations questions in G240 into a short, source-grounded owner decision sheet. It maps each choice to current commands and user-visible wording, records the recommended default without treating it as approved, and identifies dependencies that block safe implementation.

This document does not modify current behavior. A general instruction to continue is not approval of any R241 decision.

## 2. Source baseline and evidence

Exact source/document fingerprints reviewed:

| Source | Blob SHA |
|---|---|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |
| G34 lifecycle proposal | d8af1b83410b33d29e2229764b0b7201c9604cd6 |
| G173 owner response sheet | b4176d7e0f9b29844459ab51c8fceb475828a0ea |
| G201 authorization fence | 00966355290ff5aa09ac3d6177992ec513a3e158 |
| G203 concurrency blueprint | 905e9d774c31e4e9527621f3efc66cdcf9608f9e |
| G215 lock-order proof packet | aa9ca6baf481353380adbe72d0ee34d35d491f34 |
| G240 unified reminder contract | e72a2a9fa0bca8fe147d652a0eb232d257893f72 |

Current command implementation in commercial.py:
- /reminders on|off;
- /reminders interval 24|48|72|168;
- /reminders time HH:MM;
- /reminders timezone IANA_NAME.
- /calendar displays the paid plan calendar.
- /reschedule TASK_ID DAYS changes an open task deadline.

The current help text says:
- “частота повторов в часах” for interval;
- “местное время ежедневного обзора” for time;
- “часовой пояс IANA” for timezone.
The update response says first task notifications remain tied to task deadlines. The enable response says the first task notification arrives at its deadline. These strings are source facts; proposed replacement wording below is not yet approved.

## 3. Owner decision sheet

### R241-D01 — DST fall-back ambiguous wall time

**Question:** When the configured local daily reminder time occurs twice during autumn clock rollback, which occurrence should be used?

**Current source behavior:** spring-forward nonexistent time is normalized by an existing round-trip rule. Fall-back fold is not explicitly selected or documented; the default ZoneInfo fold behavior is relied upon.

**Recommendation:** use the first occurrence (fold=0) in the configured IANA timezone. This is predictable and avoids delaying a financial check-in by an extra hour.

**Proposed user-facing wording:** “Ежедневный обзор приходит по местному времени выбранного часового пояса. При переводе часов используется первое совпадение указанного времени.”

**Status:** OPEN — owner approval required.

**Acceptance:** pure scheduling tests for both fold values, plus timezone-aware schedule tests for SQLite-independent logic and storage integration; spring-forward normalization remains unchanged unless separately decided.

### R241-D02 — Task due-date display timezone

**Question:** Should task due dates in reminders, /calendar and /reschedule confirmation be shown as UTC calendar dates or as the user's local calendar dates?

**Current source behavior:** task reminder text formats the stored due_at date component without converting it to the user's configured timezone. /calendar parses due_at and calculates calendar day/week grouping from the timestamp's date component. /reschedule confirmation states a relative number of days and directs the user to /calendar.

**Recommendation:** preserve the canonical UTC instant in storage, but convert to the configured IANA timezone for all user-facing calendar dates. Use one shared formatting rule in reminder text, /calendar and reschedule confirmation.

**Proposed user-facing wording:** “Сроки задач показываются по местному календарю выбранного часового пояса; само время хранения срока не меняется.”

**Status:** OPEN — owner approval required.

**Acceptance:** timestamps near UTC midnight, both positive and negative offsets, timezone change after task creation, and consistent output across reminder, /calendar and /reschedule.

### R241-D03 — Re-enable after opt-out with overdue task reminders

**Question:** When a user turns reminders back on, should old overdue task reminders be sent immediately, shifted or suppressed?

**Current source behavior:** /reminders off disables the parent user reminder setting; task reminder rows remain scheduled. Re-enable restores the parent gate and can make overdue open-task reminders eligible on the next worker poll.

**Recommendation:** suppress stale overdue occurrences and schedule the next valid task reminder from the re-enable time, avoiding a burst of old notifications. Do not silently rewrite task due_at.

**Proposed user-facing wording:** “После повторного включения напоминаний просроченные уведомления за время паузы не отправляются; дальнейшие напоминания продолжаются по новому расписанию.”

**Status:** OPEN — owner approval required.

**Acceptance:** overdue by minutes/hours/days; multiple overdue tasks; parent opt-out across restart; task completion while disabled; re-enable in both SQLite and PostgreSQL.

### R241-D04 — Shortened repeat interval and immediate eligibility

**Question:** If the user shortens the interval, and last_sent_at + new interval is already in the past, should the next task reminder become immediately due?

**Current source behavior:** interval change recalculates next_at for open task reminders with non-null last_sent_at. Unsent first task occurrences remain anchored to due_at. A shortened interval can make a sent task reminder immediately eligible.

**Recommendation:** preserve the formula last_sent_at + new interval; if it is already due, allow the next worker cycle to process it. Explain this in settings help. Do not change the first unsent due occurrence.

**Proposed user-facing wording:** “Для уже отправленных напоминаний новый интервал отсчитывается от последнего уведомления. Если новый срок уже наступил, следующее уведомление может прийти сразу.”

**Status:** OPEN — owner approval required.

**Acceptance:** shorten and lengthen interval; sent and never-sent tasks; changes while reminders are disabled; repeat after DST; ensure schedule revision invalidates stale worker claims.

### R241-D05 — Single worker or database-backed multiworker claims

**Question:** Should deployment enforce exactly one reminder worker, or should the database guarantee safe claims across multiple workers?

**Current source behavior:** main.py starts one reminder_worker asyncio task per process. No distributed singleton/lease is visible in the reviewed worker path. The current topology does not prove only one bot process exists.

**Recommendation:** implement database-backed atomic claims with lease/fencing, and retain a deployment-level singleton as an additional operational safeguard where supported. Correctness must not depend solely on a process-local asyncio task.

**Proposed operator wording:** no user-facing wording. Add an operational readiness statement that the reminder dispatcher may run only with verified schema, claim repository and recovery worker.

**Status:** OPEN — architecture/operations decision required.

**Acceptance:** two independent processes/connections race for one occurrence; exactly one claim wins; lease expiry and stale fencing; restart recovery; deployment replica configuration verified.

### R241-D06 — First task reminder versus daily wall-clock setting

**Question:** Should daily_time/timezone move the first task reminder, or should it remain tied to task due_at?

**Current source behavior:** first task reminder is anchored to task due_at. The current bot already tells the user that first task notifications remain tied to deadlines.

**Recommendation:** keep this distinction. daily_time/timezone control the ordinary financial overview; first task notification remains tied to the task deadline. Timezone controls only the displayed local date under R241-D02, not the canonical due instant.

**Proposed user-facing wording:** “Ежедневный обзор приходит в выбранное местное время. Первое напоминание о задаче привязано к её сроку.”

**Status:** PROPOSED — consistent with current user-facing message; owner confirmation required.

**Acceptance:** task created before/after timezone change; task deadline close to UTC midnight; daily_time change; reminder text and /calendar agree.

### R241-D07 — Task repeat cadence across DST

**Question:** Should repeats occur at the same local wall-clock time or after an exact elapsed duration from the prior successful delivery?

**Current source behavior:** task repeats use exact elapsed hours from the prior delivery timestamp. Ordinary overview reminders use local calendar-day multiples at a configured wall-clock time. The same displayed interval values therefore have different DST behavior.

**Recommendation:** keep exact elapsed duration for task repeats; keep local calendar-day cadence for overview reminders. Clarify that the interval setting controls the repeat delay for task notifications and the day cadence for the overview schedule.

**Proposed user-facing wording:** “Для ежедневного обзора интервал задаёт число местных календарных дней; для повторов по задачам — точное количество часов после предыдущего отправленного уведомления.”

**Status:** PROPOSED — consistent with current implementation; owner confirmation required.

**Acceptance:** 24/48/72/168 across both DST transitions; confirm overview retains wall-clock time while task repeats preserve elapsed duration.

## 4. Crosswalk: current commands and future UX consistency

| Surface | Current behavior/text | Decision dependency | Required future consistency |
|---|---|---|---|
| /reminders help | interval described as hours; time described as local daily overview; timezone described as IANA | R241-D01, D04, D07 | Explain distinct overview-calendar and task-elapsed semantics |
| /reminders interval | accepts 24, 48, 72, 168; same setting feeds both reminder classes | R241-D04, D07 | Do not imply identical DST cadence |
| /reminders time | sets daily overview local time | R241-D01 | Explain fold/gap policy |
| /reminders timezone | sets IANA timezone | R241-D01, D02 | Consistent local-date display |
| /reminders off | available after subscription expiry; disables parent gate | R241-D03 | Explain that task schedules pause and how overdue occurrences are handled |
| /reminders on | requires active paid follow-up; overdue task reminder may become eligible | R241-D03 | Apply explicit stale-occurrence policy |
| /calendar | groups using stored due timestamp date component | R241-D02 | Use same user-local date convention as reminder text |
| /reschedule | accepts relative days; confirmation points to /calendar | R241-D02 | Confirm date in same local calendar convention |
| Task reminder body | formats stored due_at date without local conversion | R241-D02, D06 | Localized date, canonical due instant unchanged |

The current source text is not silently rewritten by this crosswalk. Any UX copy change requires the corresponding source-file approval.

## 5. G34, privacy and legal dependencies

### 5.1 G34 owner items

G34 is still a normative proposal awaiting owner decisions. G173 records G34-O1..O5 as pending:
- G34-O1: canonical lifecycle aggregate state vocabulary;
- G34-O2: step-level retry representation and no blind retry of non-idempotent effects;
- G34-O3: immutable privacy_revoke.v1/account_delete.v1 procedure graphs and skip semantics;
- G34-O4: separate operational lifecycle notification worker boundary;
- G34-O5: quarantine ambiguous legacy APPLIED records.

Important distinction: G34-O4 concerns notifications emitted when the lifecycle close procedure completes. It is not approval of the ordinary financial reminder dispatcher and does not resolve R241-D05.

G34 requires account deletion to coordinate the exact Telegram subscription cancellation through ExternalOperation and preserve UNKNOWN/reconciliation. Reminder delivery must respect the close fence, but the precise cross-context transaction remains blocked on the global lock-order proof.

### 5.2 D-01..D-10 dependencies

| Decision | Reminder relevance |
|---|---|
| D-01 deletion-ledger provider/region | Indirect: affects close-fence and deletion evidence architecture, not reminder schedule semantics |
| D-02 HMAC/integrity key custody | Technical: versioned pseudonymous operation identity and audit integrity |
| D-03 consent evidence Model C | Direction approved; exact notice/retention/legal details remain open |
| D-04 payment evidence | Indirect: subscription entitlement and account-close payment handoff must remain exact |
| D-05 AI in-flight evidence | Separate AI workstream; do not merge its state into reminder operation |
| D-06 reminder timeout/revoke | Direct blocker: durable occurrence identity, dispatch fence, UNKNOWN reconciliation, no blind resend |
| D-07 legacy mapping/quarantine | A2 direction approved; no ambiguous legacy data is auto-mapped |
| D-08 test DB identity/permissions | Direct test gate for isolated SQLite/PostgreSQL persistence and concurrency work |
| D-09 backup/restore/deletion replay | Direct recovery/evidence preservation gate before production migration |
| D-10 legal/operator/consumer model | Direct production gate for notices, processing purposes, operator responsibilities and retention |

### 5.3 O-113 retention/legal decisions

O-113-01..10 remain pending and require qualified legal review. For reminders, the material questions include:
- purpose and necessity of occurrence identity, delivery receipt and authorization evidence;
- which fields must be retained and for how long;
- whether message snapshot or provider receipt contains personal data;
- deletion, anonymization and backup treatment;
- access roles and user-facing disclosure;
- whether a minimal unresolved operation receipt must survive revoke/account deletion until reconciliation.

G240 does not invent a retention duration. No durable reminder schema should be finalized before these decisions are resolved.

## 6. Lock-order proof: current conclusion and remaining work

G215's result remains unchanged: there is no proven global lock order in the inspected runtime. The G203 hierarchy is a conditional design candidate, not an implemented fact.

For reminder integration, the future proof must cover at least:
1. UserAuthorizationFence acquisition before any reminder-domain lock;
2. G34 lifecycle row only where close/revoke participates;
3. reminder occurrence lease and ExternalOperation lease relationship, including whether they are one generic operation lease or separate resources;
4. settings and task rows read/updated under revision CAS;
5. audit/outbox ordering;
6. every writer that can invalidate a claimed occurrence: opt-out, timezone/time/interval change, task completion, reschedule, automatic rebalance, archive/rebuild, carry-forward, privacy revoke and account close.

No path may acquire UserAuthorizationFence after taking an occurrence/payment/AI/product/lifecycle lock. No Telegram call may occur inside a DB transaction. Existing connection-owning storage helpers must not be nested inside a composed UoW.

Required proof evidence:
- complete caller-to-writer map for all reminder and task transitions;
- FK/unique/advisory-lock inventory from source plus approved test DB catalog;
- SQLite transaction behavior and PostgreSQL row-lock/wait graph;
- independent-connection mixed concurrency tests;
- rollback and crash injection at claim, invocation marker, provider response and receipt commit;
- exact demonstration that stale workers cannot advance newer schedule revisions.

No final order is claimed in G241.

## 7. Approval status summary

| Item | Status |
|---|---|
| O203-04 reminder authorization boundary | APPROVED as architecture only |
| O203-05 provisional lock hierarchy | APPROVED as conditional design direction; proof still open |
| G148 Option A / O150-01..08 generic ExternalOperation | APPROVED as architecture only |
| G34-O1..O5 | PENDING |
| D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10 | PENDING |
| D-03 Model C direction | APPROVED; legal/retention details pending |
| D-07 A2 quarantine direction | APPROVED |
| B3 minimal consent evidence direction | APPROVED; retention duration not approved |
| O-113-01..10 | PENDING legal review |
| R241-D01..D05 | OPEN |
| R241-D06..D07 | PROPOSED, owner confirmation required |

No detailed quota semantics from O203-06 are decided by this document.

## 8. Non-actions and next safe step

G241 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

Next safe static task G242: complete a source-backed writer-to-lock resource matrix for every reminder schedule mutator and task lifecycle writer, then compare it against the G215 candidate order. Do not claim a lock-order proof until all overlapping transactions and independent-session behavior are covered.
