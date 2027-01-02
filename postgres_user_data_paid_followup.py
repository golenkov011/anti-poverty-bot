"""PostgreSQL paid-follow-up USER_DATA capability, built incrementally."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import uuid

from psycopg.pq import TransactionStatus

from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import (
    ArchivedTaskSnapshot,
    PlanHistorySnapshot,
    PaidFollowupProgressSnapshot,
    PaidFollowupTaskCompletionResult,
    TaskScheduleEventSnapshot,
    TaskScheduleHistorySnapshot,
    UserTaskSnapshot,
)


class PostgresUserDataPaidFollowupCapability:
    """Paid follow-up reads under the caller-owned transaction and locked fence."""

    def __init__(self, connection, order: PostgresTransactionLockOrder) -> None:
        if connection is None or not callable(getattr(connection, "execute", None)):
            raise TypeError("connection must provide execute()")
        if not isinstance(order, PostgresTransactionLockOrder):
            raise TypeError("order must be a PostgresTransactionLockOrder")
        self._connection = connection
        self._order = order

    @staticmethod
    def _mapping(row, label: str) -> dict:
        if not isinstance(row, dict):
            raise RuntimeError(f"persisted {label} row has an invalid mapping")
        return row

    def _require_user_transaction(self, user_id: int) -> None:
        try:
            status = self._connection.info.transaction_status
        except Exception:
            raise RuntimeError("PostgreSQL transaction status is unavailable") from None
        if status != TransactionStatus.INTRANS:
            raise RuntimeError(
                "PostgreSQL paid-followup capability requires its active owning transaction"
            )
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError(
                "authorization fence must be locked first for paid follow-up access"
            )

    @staticmethod
    def _utc_now(now: datetime) -> datetime:
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return now.astimezone(timezone.utc)

    def _has_paid_access(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> bool:
        self._require_user_transaction(user_id)
        if (
            not isinstance(privacy_version, str)
            or not privacy_version
            or len(privacy_version) > 128
        ):
            raise ValueError("privacy_version must be bounded and non-empty")
        now_utc = self._utc_now(now)

        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return False
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return False

        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return False

        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions "
            "WHERE user_id=%s AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        subscription = self._mapping(subscription, "subscription")
        expires_at = subscription.get("expires_at")
        if isinstance(expires_at, str):
            try:
                expires_at = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            except ValueError:
                raise RuntimeError("persisted subscription expiry is invalid") from None
        if not isinstance(expires_at, datetime):
            raise RuntimeError("persisted subscription expiry is invalid")
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise RuntimeError("persisted subscription expiry is not timezone-aware")
        return expires_at.astimezone(timezone.utc) > now_utc

    def get_plan_calendar(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read the active calendar only with current consent and paid entitlement."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        rows = self._connection.execute(
            "SELECT task_id,title,due_at,status,completed_at,created_at "
            "FROM action_tasks WHERE user_id=%s AND status IN ('open','done') "
            "ORDER BY due_at,created_at,task_id",
            (user_id,),
        ).fetchall()
        result = []
        for row in rows:
            row = self._mapping(row, "active task")
            try:
                result.append(
                    UserTaskSnapshot(
                        task_id=str(row["task_id"]),
                        title=str(row["title"]),
                        due_at=str(row["due_at"]),
                        status=str(row["status"]),
                        completed_at=(
                            str(row["completed_at"])
                            if row["completed_at"] is not None else None
                        ),
                        created_at=str(row["created_at"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                raise RuntimeError("persisted active task row is invalid") from None
        return tuple(result)


    def get_plan_history(
        self, *, user_id: int, privacy_version: str, now: datetime, limit: int
    ) -> tuple[PlanHistorySnapshot, ...] | None:
        """Read prior plan summaries and linked diagnostic facts under paid access."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("plan history limit must be between 1 and 20")
        rows = self._connection.execute(
            "SELECT tasks.plan_id,MIN(tasks.created_at) AS created_at,COUNT(*) AS total, "
            "SUM(CASE WHEN tasks.status='archived_done' THEN 1 ELSE 0 END) AS completed, "
            "MIN(tasks.due_at) AS first_due_at,MAX(tasks.due_at) AS last_due_at, "
            "revision.source AS next_revision_source,revision.created_at AS revised_at, "
            "revision.previous_open_count,revision.previous_done_count,revision.new_task_count, "
            "MAX(link.recorded_at) AS diagnostic_recorded_at, "
            "MAX(link.snapshot_id) AS diagnostic_snapshot_id, "
            "MAX(link.income_kopecks) AS diagnostic_income_kopecks, "
            "MAX(link.balance_kopecks) AS diagnostic_balance_kopecks, "
            "MAX(link.debt_ratio) AS diagnostic_debt_ratio, "
            "MAX(link.reserve_months) AS diagnostic_reserve_months, "
            "MAX(link.risk_level) AS diagnostic_risk_level "
            "FROM action_tasks AS tasks LEFT JOIN action_plan_revisions AS revision "
            "ON revision.previous_plan_id=tasks.plan_id "
            "LEFT JOIN plan_diagnostic_links AS link "
            "ON link.plan_id=tasks.plan_id AND link.user_id=tasks.user_id "
            "WHERE tasks.user_id=%s AND tasks.status IN ('archived','archived_done') "
            "GROUP BY tasks.plan_id,revision.source,revision.created_at,"
            "revision.previous_open_count,revision.previous_done_count,revision.new_task_count "
            "ORDER BY created_at DESC,tasks.plan_id DESC LIMIT %s",
            (user_id, limit),
        ).fetchall()
        result = []
        for row in rows:
            row = self._mapping(row, "plan history")
            try:
                result.append(
                    PlanHistorySnapshot(
                        plan_id=str(row["plan_id"]),
                        created_at=str(row["created_at"]),
                        total=int(row["total"] or 0),
                        completed=int(row["completed"] or 0),
                        first_due_at=str(row["first_due_at"]),
                        last_due_at=str(row["last_due_at"]),
                        next_revision_source=(
                            str(row["next_revision_source"])
                            if row["next_revision_source"] is not None else None
                        ),
                        revised_at=(
                            str(row["revised_at"])
                            if row["revised_at"] is not None else None
                        ),
                        previous_open_count=(
                            int(row["previous_open_count"])
                            if row["previous_open_count"] is not None else None
                        ),
                        previous_done_count=(
                            int(row["previous_done_count"])
                            if row["previous_done_count"] is not None else None
                        ),
                        new_task_count=(
                            int(row["new_task_count"])
                            if row["new_task_count"] is not None else None
                        ),
                        diagnostic_recorded_at=(
                            str(row["diagnostic_recorded_at"])
                            if row["diagnostic_recorded_at"] is not None else None
                        ),
                        diagnostic_snapshot_id=(
                            str(row["diagnostic_snapshot_id"])
                            if row["diagnostic_snapshot_id"] is not None else None
                        ),
                        diagnostic_income_kopecks=(
                            int(row["diagnostic_income_kopecks"])
                            if row["diagnostic_income_kopecks"] is not None else None
                        ),
                        diagnostic_balance_kopecks=(
                            int(row["diagnostic_balance_kopecks"])
                            if row["diagnostic_balance_kopecks"] is not None else None
                        ),
                        diagnostic_debt_ratio=(
                            float(row["diagnostic_debt_ratio"])
                            if row["diagnostic_debt_ratio"] is not None else None
                        ),
                        diagnostic_reserve_months=(
                            float(row["diagnostic_reserve_months"])
                            if row["diagnostic_reserve_months"] is not None else None
                        ),
                        diagnostic_risk_level=(
                            str(row["diagnostic_risk_level"])
                            if row["diagnostic_risk_level"] is not None else None
                        ),
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RuntimeError("persisted plan history row is invalid") from None
        return tuple(result)



    def get_archived_open_tasks(
        self, *, user_id: int, privacy_version: str, now: datetime, limit: int
    ) -> tuple[ArchivedTaskSnapshot, ...] | None:
        """Read uncarried archived tasks only under current consent and paid access."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("archived task limit must be between 1 and 100")
        rows = self._connection.execute(
            "SELECT archived.task_id,archived.plan_id,archived.title,archived.due_at,"
            "archived.created_at,archived.schedule_locked "
            "FROM action_tasks AS archived WHERE archived.user_id=%s "
            "AND archived.status='archived' AND NOT EXISTS ("
            "SELECT 1 FROM action_tasks AS carried "
            "WHERE carried.supersedes_task_id=archived.task_id) "
            "ORDER BY archived.created_at DESC,archived.due_at,archived.task_id LIMIT %s",
            (user_id, limit),
        ).fetchall()
        result = []
        for row in rows:
            row = self._mapping(row, "archived task")
            try:
                result.append(
                    ArchivedTaskSnapshot(
                        task_id=str(row["task_id"]),
                        plan_id=str(row["plan_id"]),
                        title=str(row["title"]),
                        due_at=str(row["due_at"]),
                        created_at=str(row["created_at"]),
                        schedule_locked=bool(row["schedule_locked"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                raise RuntimeError("persisted archived task row is invalid") from None
        return tuple(result)



    def get_progress_snapshot(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> PaidFollowupProgressSnapshot | None:
        """Return one authorized paid-progress projection from the caller-owned UoW."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        now_utc = self._utc_now(now)
        subscription = self._connection.execute(
            "SELECT plan FROM subscriptions WHERE user_id=%s AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return None
        subscription = self._mapping(subscription, "subscription")

        task_rows = self._connection.execute(
            "SELECT due_at,status,completed_at FROM action_tasks "
            "WHERE user_id=%s AND status IN ('open','done')",
            (user_id,),
        ).fetchall()
        done = sum(1 for row in task_rows if self._mapping(row, "progress task").get("status") == "done")
        total = len(task_rows)
        completed_on_time = 0
        completed_late = 0
        open_overdue = 0
        late_seconds = []
        for raw_row in task_rows:
            row = self._mapping(raw_row, "progress task")
            try:
                due_at = row["due_at"]
                if isinstance(due_at, str):
                    due_at = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
                if not isinstance(due_at, datetime):
                    continue
                if due_at.tzinfo is None or due_at.utcoffset() is None:
                    due_at = due_at.replace(tzinfo=timezone.utc)
                due_at = due_at.astimezone(timezone.utc)
                if row["status"] == "done":
                    completed_at = row["completed_at"]
                    if not completed_at:
                        continue
                    if isinstance(completed_at, str):
                        completed_at = datetime.fromisoformat(
                            completed_at.replace("Z", "+00:00")
                        )
                    if not isinstance(completed_at, datetime):
                        continue
                    if completed_at.tzinfo is None or completed_at.utcoffset() is None:
                        completed_at = completed_at.replace(tzinfo=timezone.utc)
                    delay = (completed_at.astimezone(timezone.utc) - due_at).total_seconds()
                    if delay > 0:
                        completed_late += 1
                        late_seconds.append(delay)
                    else:
                        completed_on_time += 1
                elif due_at < now_utc:
                    open_overdue += 1
            except (KeyError, TypeError, ValueError, OverflowError):
                continue

        average_late_days = (
            round(sum(late_seconds) / len(late_seconds) / 86400, 1)
            if late_seconds else 0.0
        )
        repeated_rows = self._connection.execute(
            "SELECT tasks.task_id,tasks.title,COUNT(events.event_id) AS change_count "
            "FROM action_tasks AS tasks JOIN task_schedule_events AS events "
            "ON events.task_id=tasks.task_id AND events.user_id=tasks.user_id "
            "WHERE tasks.user_id=%s AND tasks.status='open' AND events.source='manual' "
            "GROUP BY tasks.task_id,tasks.title "
            "HAVING COUNT(events.event_id)>=2 "
            "ORDER BY change_count DESC,tasks.due_at,tasks.task_id LIMIT 5",
            (user_id,),
        ).fetchall()
        repeated_tasks = tuple(
            (
                str(self._mapping(row, "repeated task")["task_id"]),
                str(self._mapping(row, "repeated task")["title"]),
                int(self._mapping(row, "repeated task")["change_count"]),
            )
            for row in repeated_rows
        )
        snapshot_rows = self._connection.execute(
            "SELECT recorded_at,income_kopecks,balance_kopecks,debt_ratio,"
            "reserve_months,risk_level FROM financial_snapshots "
            "WHERE user_id=%s ORDER BY recorded_at DESC LIMIT 2",
            (user_id,),
        ).fetchall()
        financial_snapshots = []
        for raw_row in snapshot_rows:
            row = self._mapping(raw_row, "financial snapshot")
            try:
                financial_snapshots.append((
                    str(row["recorded_at"]),
                    int(row["income_kopecks"]) if row["income_kopecks"] is not None else None,
                    int(row["balance_kopecks"]),
                    float(row["debt_ratio"]) if row["debt_ratio"] is not None else None,
                    float(row["reserve_months"]) if row["reserve_months"] is not None else None,
                    str(row["risk_level"]),
                ))
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RuntimeError("persisted financial snapshot row is invalid") from None

        try:
            plan = str(subscription["plan"])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("persisted subscription plan is invalid") from None
        return PaidFollowupProgressSnapshot(
            plan=plan,
            done=done,
            total=total,
            completed_on_time=completed_on_time,
            completed_late=completed_late,
            open_overdue=open_overdue,
            average_late_days=average_late_days,
            repeated_tasks=repeated_tasks,
            financial_snapshots=tuple(financial_snapshots),
        )


    def rebalance_overdue_tasks(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> int | None:
        """Move overdue unlocked tasks without crossing fixed schedule barriers."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        now_utc = self._utc_now(now)
        rows = self._connection.execute(
            "SELECT task_id,title,due_at,schedule_locked FROM action_tasks "
            "WHERE user_id=%s AND status='open' "
            "ORDER BY due_at,created_at,task_id",
            (user_id,),
        ).fetchall()
        if not rows:
            return 0

        checkpoint_re = re.compile(
            r"^Контрольная точка\\s+(30|60|90)\\s+дней:", re.IGNORECASE
        )
        parsed = []
        fixed_barriers = []
        has_overdue = False
        for raw_row in rows:
            row = self._mapping(raw_row, "schedule task")
            try:
                due = row["due_at"]
                if isinstance(due, str):
                    due = datetime.fromisoformat(due.replace("Z", "+00:00"))
                if not isinstance(due, datetime):
                    raise ValueError
                if due.tzinfo is None or due.utcoffset() is None:
                    due = due.replace(tzinfo=timezone.utc)
                due = due.astimezone(timezone.utc)
                title = row["title"]
                if not isinstance(title, str):
                    raise ValueError
                is_checkpoint = bool(checkpoint_re.match(title.strip()))
                is_locked = row["schedule_locked"]
                if type(is_locked) is not bool and is_locked not in (0, 1):
                    raise ValueError
                is_locked = bool(is_locked)
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RuntimeError("persisted schedule task row is invalid") from None
            parsed.append((row, due, is_checkpoint, is_locked))
            if (is_checkpoint or is_locked) and due > now_utc:
                fixed_barriers.append(due)
            if due < now_utc and not is_locked and not is_checkpoint:
                has_overdue = True

        if not has_overdue:
            return 0
        fixed_barriers.sort()
        cursor = now_utc + timedelta(days=1)
        changed = 0
        for row, due, is_checkpoint, is_locked in parsed:
            if is_checkpoint or is_locked:
                cursor = max(cursor, due + timedelta(days=1))
                continue
            if due < cursor:
                candidate = cursor
                next_barrier = next(
                    (
                        point for point in fixed_barriers
                        if point > now_utc and candidate.date() >= point.date()
                    ),
                    None,
                )
                if next_barrier is not None:
                    candidate = next_barrier - timedelta(days=1)
                if candidate < cursor or candidate <= due or candidate <= now_utc:
                    cursor = max(cursor, due + timedelta(days=1))
                    continue
                new_due_at = candidate.isoformat()
                updated = self._connection.execute(
                    "UPDATE action_tasks SET due_at=%s,task_revision=task_revision+1 "
                    "WHERE task_id=%s AND user_id=%s AND status='open' "
                    "AND due_at=%s AND schedule_locked=FALSE",
                    (new_due_at, row["task_id"], user_id, row["due_at"]),
                )
                if updated.rowcount == 1:
                    self._connection.execute(
                        "UPDATE task_reminders SET next_at=%s,last_sent_at=NULL,"
                        "schedule_revision=schedule_revision+CASE "
                        "WHEN next_at<>%s THEN 1 ELSE 0 END "
                        "WHERE task_id=%s AND user_id=%s",
                        (new_due_at, new_due_at, row["task_id"], user_id),
                    )
                    self._connection.execute(
                        "INSERT INTO task_schedule_events "
                        "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
                        "VALUES (%s,%s,%s,%s,%s,'adaptive',%s)",
                        (
                            uuid.uuid4().hex, row["task_id"], user_id,
                            row["due_at"], new_due_at, now_utc.isoformat(),
                        ),
                    )
                    changed += 1
                    due = candidate
            cursor = max(cursor, due + timedelta(days=1))
        return changed

    def complete_task_and_rebalance(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> PaidFollowupTaskCompletionResult | None:
        """Complete one owned open task and adapt the remaining calendar atomically."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
            raise ValueError("Invalid task identifier")

        task = self._connection.execute(
            "SELECT title FROM action_tasks "
            "WHERE user_id=%s AND task_id=%s AND status='open'",
            (user_id, task_id),
        ).fetchone()
        if task is None:
            counts = self._connection.execute(
                "SELECT COUNT(*) AS total,"
                "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done "
                "FROM action_tasks WHERE user_id=%s AND status IN ('open','done')",
                (user_id,),
            ).fetchone()
            counts = self._mapping(counts, "task completion counts")
            try:
                return PaidFollowupTaskCompletionResult(
                    task_title=None,
                    done=int(counts["done"] or 0),
                    total=int(counts["total"] or 0),
                    adjusted_count=0,
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RuntimeError("persisted task completion counts are invalid") from None

        task = self._mapping(task, "open task")
        title = task.get("title")
        if not isinstance(title, str):
            raise RuntimeError("persisted open task title is invalid")

        now_utc = self._utc_now(now)
        completed_at = now_utc.isoformat()
        updated = self._connection.execute(
            "UPDATE action_tasks SET status='done',completed_at=%s,"
            "task_revision=task_revision+1 "
            "WHERE user_id=%s AND task_id=%s AND status='open'",
            (completed_at, user_id, task_id),
        )
        if updated.rowcount != 1:
            return PaidFollowupTaskCompletionResult(
                task_title=None, done=0, total=0, adjusted_count=0
            )

        self._connection.execute(
            "UPDATE task_reminders SET enabled=FALSE,"
            "schedule_revision=schedule_revision+CASE "
            "WHEN enabled IS TRUE THEN 1 ELSE 0 END "
            "WHERE task_id=%s AND user_id=%s",
            (task_id, user_id),
        )

        adjusted_count = self.rebalance_overdue_tasks(
            user_id=user_id, privacy_version=privacy_version, now=now_utc
        )
        if adjusted_count is None:
            raise RuntimeError(
                "paid follow-up access changed during task completion transaction"
            )

        counts = self._connection.execute(
            "SELECT COUNT(*) AS total,"
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done "
            "FROM action_tasks WHERE user_id=%s AND status IN ('open','done')",
            (user_id,),
        ).fetchone()
        counts = self._mapping(counts, "task completion counts")
        try:
            return PaidFollowupTaskCompletionResult(
                task_title=title,
                done=int(counts["done"] or 0),
                total=int(counts["total"] or 0),
                adjusted_count=adjusted_count,
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError("persisted task completion counts are invalid") from None

    def reschedule_task(
        self, *, user_id: int, task_id: str, days_from_today: int,
        privacy_version: str, now: datetime
    ) -> bool | None:
        """Move one owned open task and its reminder within the caller's transaction."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if type(days_from_today) is not int or not 1 <= days_from_today <= 30:
            raise ValueError("Task reschedule must be between 1 and 30 days")
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
            raise ValueError("Invalid task identifier")

        now_utc = self._utc_now(now)
        new_due_at = (now_utc + timedelta(days=days_from_today)).isoformat()
        current = self._connection.execute(
            "SELECT due_at FROM action_tasks "
            "WHERE user_id=%s AND task_id=%s AND status='open'",
            (user_id, task_id),
        ).fetchone()
        if current is None:
            return False
        current = self._mapping(current, "task to reschedule")
        old_due_at = current.get("due_at")
        if not isinstance(old_due_at, str) or not old_due_at:
            raise RuntimeError("persisted task due date is invalid")

        updated = self._connection.execute(
            "UPDATE action_tasks SET due_at=%s,schedule_locked=TRUE,"
            "task_revision=task_revision+1 "
            "WHERE user_id=%s AND task_id=%s AND status='open' AND due_at=%s "
            "AND (due_at<>%s OR schedule_locked IS NOT TRUE)",
            (new_due_at, user_id, task_id, old_due_at, new_due_at),
        )
        if updated.rowcount != 1:
            return False

        self._connection.execute(
            "INSERT INTO task_schedule_events "
            "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
            "VALUES (%s,%s,%s,%s,%s,'manual',%s)",
            (uuid.uuid4().hex, task_id, user_id, old_due_at, new_due_at, now_utc.isoformat()),
        )
        self._connection.execute(
            "INSERT INTO task_reminders "
            "(task_id,user_id,enabled,next_at,last_sent_at,schedule_revision) "
            "VALUES (%s,%s,TRUE,%s,NULL,1) "
            "ON CONFLICT(task_id) DO UPDATE SET "
            "schedule_revision=task_reminders.schedule_revision+CASE "
            "WHEN task_reminders.enabled IS NOT TRUE "
            "OR task_reminders.next_at<>EXCLUDED.next_at THEN 1 ELSE 0 END,"
            "user_id=EXCLUDED.user_id,enabled=TRUE,next_at=EXCLUDED.next_at,last_sent_at=NULL",
            (task_id, user_id, new_due_at),
        )
        return True

    def carry_forward_archived_task(
        self, *, user_id: int, task_id: str, days_from_today: int,
        privacy_version: str, now: datetime
    ) -> str | None:
        """Copy one user-confirmed archived task into the active plan atomically."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if type(days_from_today) is not int or not 1 <= days_from_today <= 30:
            raise ValueError("Carried task due date must be between 1 and 30 days")
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
            raise ValueError("Invalid archived task identifier")

        now_utc = self._utc_now(now)
        now_iso = now_utc.isoformat()
        due_at = (now_utc + timedelta(days=days_from_today)).isoformat()
        archived = self._connection.execute(
            "SELECT title FROM action_tasks WHERE user_id=%s AND task_id=%s "
            "AND status='archived'",
            (user_id, task_id),
        ).fetchone()
        if archived is None:
            return None
        archived = self._mapping(archived, "archived task to carry forward")
        title = archived.get("title")
        if not isinstance(title, str) or not title.strip():
            raise RuntimeError("persisted archived task title is invalid")

        active = self._connection.execute(
            "SELECT plan_id FROM action_tasks WHERE user_id=%s "
            "AND status IN ('open','done') ORDER BY created_at DESC,task_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if active is None:
            return None
        active = self._mapping(active, "active plan")
        plan_id = active.get("plan_id")
        if not isinstance(plan_id, str) or not plan_id:
            raise RuntimeError("persisted active plan identity is invalid")

        duplicate = self._connection.execute(
            "SELECT 1 AS present FROM action_tasks WHERE user_id=%s AND plan_id=%s "
            "AND status IN ('open','done') AND lower(trim(title))=lower(trim(%s)) LIMIT 1",
            (user_id, plan_id, title),
        ).fetchone()
        if duplicate is not None:
            return None

        new_task_id = uuid.uuid4().hex
        inserted = self._connection.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at,completed_at,"
            "schedule_locked,plan_id,supersedes_task_id) "
            "VALUES (%s,%s,%s,%s,'open',%s,NULL,TRUE,%s,%s) "
            "ON CONFLICT DO NOTHING",
            (new_task_id, user_id, title, due_at, now_iso, plan_id, task_id),
        )
        if inserted.rowcount != 1:
            return None

        self._connection.execute(
            "INSERT INTO task_reminders "
            "(task_id,user_id,enabled,next_at,last_sent_at) "
            "VALUES (%s,%s,TRUE,%s,NULL)",
            (new_task_id, user_id, due_at),
        )
        return new_task_id

    def get_task_schedule_history(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> TaskScheduleHistorySnapshot | None:
        """Read an owned task and chronological schedule events under paid access."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        import re
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
            raise ValueError("Invalid task identifier")
        task = self._connection.execute(
            "SELECT task_id,title,status,due_at FROM action_tasks "
            "WHERE user_id=%s AND task_id=%s",
            (user_id, task_id),
        ).fetchone()
        if task is None:
            return None
        task = self._mapping(task, "owned task")
        rows = self._connection.execute(
            "SELECT old_due_at,new_due_at,source,created_at FROM task_schedule_events "
            "WHERE user_id=%s AND task_id=%s ORDER BY created_at,event_id",
            (user_id, task_id),
        ).fetchall()
        try:
            return TaskScheduleHistorySnapshot(
                task_id=str(task["task_id"]),
                title=str(task["title"]),
                status=str(task["status"]),
                due_at=str(task["due_at"]),
                events=tuple(
                    TaskScheduleEventSnapshot(
                        old_due_at=str(row["old_due_at"]),
                        new_due_at=str(row["new_due_at"]),
                        source=str(row["source"]),
                        created_at=str(row["created_at"]),
                    )
                    for row in (self._mapping(row, "task schedule event") for row in rows)
                ),
            )
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("persisted task schedule history is invalid") from None
