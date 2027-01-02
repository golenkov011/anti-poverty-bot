"""SQLite user-data capabilities scoped to the caller-owned transaction."""
from __future__ import annotations

import sqlite3
import json
import re
from datetime import datetime, timedelta, timezone
import uuid

from sqlite_transaction_lock_order import SQLiteTransactionLockOrder
from transaction_uow import (
    AccountCloseCancellationOutcome,
    AccountCloseCancellationReceipt,
    AuthorizationFenceCapability,
    UserPrivacyAcceptance,
    PaidFollowupProgressSnapshot,
    PaidFollowupTaskCompletionResult,
    DiagnosticProgressRecord,
    DiagnosticProfileSnapshot,
    FinancialHistorySnapshot,
    UserTaskSnapshot,
    ArchivedTaskSnapshot,
    TaskScheduleEventSnapshot,
    TaskScheduleHistorySnapshot,
    PlanHistorySnapshot,
    TaskReminderDeliverySnapshot,
)
from user_authorization_fence import (
    AuthorizationFenceReason,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
)


class SQLiteUserDataPrivacyConsentCapability:
    """Read existing privacy consent only after the same user's fence is locked."""

    def __init__(
        self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder
    ) -> None:
        self._connection = connection
        self._order = order

    def get_privacy_acceptance(self, *, user_id: int) -> UserPrivacyAcceptance | None:
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite capability cannot be used outside its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for privacy-consent access")
        row = self._connection.execute(
            "SELECT user_id,accepted_at,version FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        accepted_at = row[1]
        if not isinstance(accepted_at, str) or not accepted_at:
            raise RuntimeError("privacy acceptance timestamp is missing")
        parsed_at = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
        return UserPrivacyAcceptance(
            user_id=row[0], accepted_at=parsed_at, version=row[2],
        )

    def authorize_sensitive_data_delivery(
        self, *, user_id: int, privacy_version: str
    ) -> bool:
        """Recheck current consent and open fence inside the caller-owned transaction."""
        if not self._connection.in_transaction:
            raise RuntimeError("privacy delivery authorization requires its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(privacy_version, str) or not privacy_version.strip():
            raise ValueError("privacy_version is required")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for sensitive data delivery")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        return fence is not None and not bool(fence[0]) and acceptance is not None

    def get_active_tasks(
        self, *, user_id: int, privacy_version: str
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read this user's active task list under current consent and open fence."""
        if not self._connection.in_transaction:
            raise RuntimeError("active task read requires its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for active task reads")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return None
        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None
        rows = self._connection.execute(
            "SELECT task_id,title,due_at,status,completed_at,created_at FROM action_tasks "
            "WHERE user_id=? AND status IN ('open','done') ORDER BY due_at,created_at",
            (user_id,),
        ).fetchall()
        return tuple(
            UserTaskSnapshot(
                task_id=str(row[0]),
                title=str(row[1]),
                due_at=str(row[2]),
                status=str(row[3]),
                completed_at=str(row[4]) if row[4] is not None else None,
                created_at=str(row[5]),
            )
            for row in rows
        )


class SQLiteUserDataDiagnosticProgressCapability:
    """Diagnostic progress reads/writes fenced by the user's current privacy consent."""

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_user_transaction(self, user_id: int) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("diagnostic progress capability requires its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for diagnostic progress")

    def _has_current_consent(self, user_id: int, privacy_version: str) -> bool:
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return False
        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        return acceptance is not None

    def save_progress_record(
        self, *, user_id: int, answers_json: str, current_step: str,
        privacy_version: str
    ) -> bool:
        self._require_user_transaction(user_id)
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(answers_json, str) or not answers_json or len(answers_json) > 65536:
            raise ValueError("diagnostic progress JSON must be bounded and non-empty")
        if not isinstance(current_step, str) or not current_step or len(current_step) > 64:
            raise ValueError("diagnostic progress step must be bounded and non-empty")
        try:
            payload = json.loads(answers_json)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError("diagnostic progress must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("diagnostic progress JSON must be an object")
        if type(payload.get("user_id")) is not int or payload["user_id"] != user_id:
            raise ValueError("diagnostic progress user_id does not match its database key")
        if payload.get("current_step") != current_step:
            raise ValueError("diagnostic progress step does not match its JSON payload")
        if not self._has_current_consent(user_id, privacy_version):
            return False
        self._connection.execute(
            "INSERT INTO diagnostic_progress (user_id,answers_json,current_step) "
            "VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "answers_json=excluded.answers_json,current_step=excluded.current_step",
            (user_id, answers_json, current_step),
        )
        return True

    def get_progress_record(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProgressRecord | None:
        self._require_user_transaction(user_id)
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT answers_json,current_step FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        return DiagnosticProgressRecord(
            user_id=user_id, answers_json=str(row[0]), current_step=str(row[1])
        )

    def get_completed_profile(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProfileSnapshot | None:
        """Read only the completed profile under the same-user consent fence."""
        self._require_user_transaction(user_id)
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT user_id,income_kopecks,essential_expenses_kopecks,"
            "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
            "has_overdue,tracks_expenses,has_budget,impulse_spending,"
            "income_stability,current_step FROM user_answers "
            "WHERE user_id=? AND current_step='complete'",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        return DiagnosticProfileSnapshot(
            user_id=int(row[0]),
            income_kopecks=int(row[1] or 0),
            essential_expenses_kopecks=int(row[2] or 0),
            discretionary_expenses_kopecks=int(row[3] or 0),
            debt_payment_kopecks=int(row[4] or 0),
            savings_kopecks=int(row[5] or 0),
            has_overdue=bool(row[6]),
            tracks_expenses=bool(row[7]),
            has_budget=bool(row[8]),
            impulse_spending=bool(row[9]),
            income_stability=str(row[10] or "stable"),
            current_step=str(row[11] or "start"),
        )

    def delete_progress_record(self, *, user_id: int) -> bool:
        self._require_user_transaction(user_id)
        self._connection.execute(
            "DELETE FROM diagnostic_progress WHERE user_id=?", (user_id,)
        )
        return True


class SQLiteUserDataAIConsentCapability:
    """AI-only consent gate and durable quota reservation in the owning USER_DATA transaction."""

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_user_transaction(self, user_id: int) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("AI consent capability cannot be used outside its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for AI consent access")

    def _has_current_consents(self, user_id: int, privacy_version: str) -> bool:
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return False
        privacy = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if privacy is None:
            return False
        ai = self._connection.execute(
            "SELECT 1 FROM ai_consents WHERE user_id=?", (user_id,)
        ).fetchone()
        return ai is not None

    def has_ai_consent(self, *, user_id: int) -> bool:
        self._require_user_transaction(user_id)
        return self._connection.execute(
            "SELECT 1 FROM ai_consents WHERE user_id=?", (user_id,)
        ).fetchone() is not None

    def set_ai_consent(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> None:
        self._require_user_transaction(user_id)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        privacy = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if fence is None or bool(fence[0]) or privacy is None:
            raise PermissionError("current privacy consent and an unblocked fence are required")
        self._connection.execute(
            "INSERT INTO ai_consents (user_id,consented_at) VALUES (?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET consented_at=excluded.consented_at",
            (user_id, now.astimezone(timezone.utc).isoformat()),
        )

    def revoke_ai_consent(self, *, user_id: int, now: datetime) -> None:
        self._require_user_transaction(user_id)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        # ai_consents is the purpose-specific AI fence. Do not change the
        # general Authorization Fence: payments and non-AI features stay enabled.
        self._connection.execute(
            "DELETE FROM ai_consents WHERE user_id=?", (user_id,)
        )

    def reserve_ai_request(
        self, *, user_id: int, privacy_version: str, now: datetime,
        user_limit: int, global_limit: int, reserve_kopecks: int,
        budget_kopecks: int, period: str
    ) -> str | None:
        self._require_user_transaction(user_id)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(period, str) or not period or len(period) > 16:
            raise ValueError("period must be bounded and non-empty")
        if any(type(value) is not int or value <= 0 for value in (
            user_limit, global_limit, reserve_kopecks, budget_kopecks
        )):
            return None
        if not self._has_current_consents(user_id, privacy_version):
            return None
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return None
        expires_at = datetime.fromisoformat(str(subscription[0]).replace("Z", "+00:00"))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return None

        totals = self._connection.execute(
            "SELECT COALESCE(SUM(request_count),0),COALESCE(SUM(cost_kopecks),0) "
            "FROM ai_usage WHERE period=?",
            (period,),
        ).fetchone()
        user_usage = self._connection.execute(
            "SELECT request_count FROM ai_usage WHERE user_id=? AND period=?",
            (user_id, period),
        ).fetchone()
        if int(totals[0] or 0) >= global_limit:
            return None
        if int(totals[1] or 0) + reserve_kopecks > budget_kopecks:
            return None
        if user_usage is not None and int(user_usage[0]) >= user_limit:
            return None

        request_id = uuid.uuid4().hex
        created_at = now.astimezone(timezone.utc).isoformat()
        self._connection.execute(
            "INSERT INTO ai_usage (user_id,period,request_count,cost_kopecks) "
            "VALUES (?,?,1,?) ON CONFLICT(user_id,period) DO UPDATE SET "
            "request_count=ai_usage.request_count+1, "
            "cost_kopecks=ai_usage.cost_kopecks+excluded.cost_kopecks",
            (user_id, period, reserve_kopecks),
        )
        self._connection.execute(
            "INSERT INTO ai_requests "
            "(request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES (?,?,?,?,'reserved',?)",
            (request_id, user_id, period, reserve_kopecks, created_at),
        )
        return request_id

    def authorize_ai_dispatch(
        self, *, user_id: int, request_id: str, privacy_version: str, now: datetime
    ) -> bool:
        self._require_user_transaction(user_id)
        if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
            raise ValueError("request_id must be a bounded non-empty string")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not self._has_current_consents(user_id, privacy_version):
            return False
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        expires_at = datetime.fromisoformat(str(subscription[0]).replace("Z", "+00:00"))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return False
        request = self._connection.execute(
            "SELECT 1 FROM ai_requests WHERE request_id=? AND user_id=? AND status='reserved'",
            (request_id, user_id),
        ).fetchone()
        return request is not None


    def authorize_ai_answer_delivery(
        self, *, user_id: int, request_id: str, privacy_version: str
    ) -> bool:
        self._require_user_transaction(user_id)
        if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
            raise ValueError("request_id must be a bounded non-empty string")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not self._has_current_consents(user_id, privacy_version):
            return False
        request = self._connection.execute(
            "SELECT 1 FROM ai_requests WHERE request_id=? AND user_id=? AND status='settled'",
            (request_id, user_id),
        ).fetchone()
        return request is not None


class SQLiteUserDataPaidFollowupCapability:
    """Read one paid progress projection under the caller's locked user fence."""

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _has_paid_access(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> bool:
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite capability cannot be used outside its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for paid follow-up access")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return False
        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return False
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        expires_at = datetime.fromisoformat(str(subscription[0]).replace("Z", "+00:00"))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at > now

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
            "WHERE tasks.user_id=? AND tasks.status IN ('archived','archived_done') "
            "GROUP BY tasks.plan_id,revision.source,revision.created_at,"
            "revision.previous_open_count,revision.previous_done_count,revision.new_task_count "
            "ORDER BY created_at DESC,tasks.plan_id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return tuple(
            PlanHistorySnapshot(
                plan_id=str(row[0]),
                created_at=str(row[1]),
                total=int(row[2] or 0),
                completed=int(row[3] or 0),
                first_due_at=str(row[4]),
                last_due_at=str(row[5]),
                next_revision_source=str(row[6]) if row[6] is not None else None,
                revised_at=str(row[7]) if row[7] is not None else None,
                previous_open_count=int(row[8]) if row[8] is not None else None,
                previous_done_count=int(row[9]) if row[9] is not None else None,
                new_task_count=int(row[10]) if row[10] is not None else None,
                diagnostic_recorded_at=str(row[11]) if row[11] is not None else None,
                diagnostic_snapshot_id=str(row[12]) if row[12] is not None else None,
                diagnostic_income_kopecks=int(row[13]) if row[13] is not None else None,
                diagnostic_balance_kopecks=int(row[14]) if row[14] is not None else None,
                diagnostic_debt_ratio=float(row[15]) if row[15] is not None else None,
                diagnostic_reserve_months=float(row[16]) if row[16] is not None else None,
                diagnostic_risk_level=str(row[17]) if row[17] is not None else None,
            )
            for row in rows
        )

    def get_task_schedule_history(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> TaskScheduleHistorySnapshot | None:
        """Read an owned task and chronological schedule events under paid access."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
            raise ValueError("Invalid task identifier")
        task = self._connection.execute(
            "SELECT task_id,title,status,due_at FROM action_tasks "
            "WHERE user_id=? AND task_id=?",
            (user_id, task_id),
        ).fetchone()
        if task is None:
            return None
        rows = self._connection.execute(
            "SELECT old_due_at,new_due_at,source,created_at FROM task_schedule_events "
            "WHERE user_id=? AND task_id=? ORDER BY created_at,event_id",
            (user_id, task_id),
        ).fetchall()
        return TaskScheduleHistorySnapshot(
            task_id=str(task[0]),
            title=str(task[1]),
            status=str(task[2]),
            due_at=str(task[3]),
            events=tuple(
                TaskScheduleEventSnapshot(
                    old_due_at=str(row[0]),
                    new_due_at=str(row[1]),
                    source=str(row[2]),
                    created_at=str(row[3]),
                )
                for row in rows
            ),
        )

    def get_plan_calendar(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read the active calendar under the same-user consent/entitlement fence."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        rows = self._connection.execute(
            "SELECT task_id,title,due_at,status,completed_at,created_at FROM action_tasks "
            "WHERE user_id=? AND status IN ('open','done') ORDER BY due_at,created_at,task_id",
            (user_id,),
        ).fetchall()
        return tuple(
            UserTaskSnapshot(
                task_id=str(row[0]),
                title=str(row[1]),
                due_at=str(row[2]),
                status=str(row[3]),
                completed_at=str(row[4]) if row[4] is not None else None,
                created_at=str(row[5]),
            )
            for row in rows
        )

    def get_archived_open_tasks(
        self, *, user_id: int, privacy_version: str, now: datetime, limit: int
    ) -> tuple[ArchivedTaskSnapshot, ...] | None:
        """Read uncarried archived tasks under the same-user consent/entitlement fence."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("archived task limit must be between 1 and 100")
        rows = self._connection.execute(
            "SELECT archived.task_id,archived.plan_id,archived.title,archived.due_at,"
            "archived.created_at,archived.schedule_locked "
            "FROM action_tasks AS archived WHERE archived.user_id=? "
            "AND archived.status='archived' AND NOT EXISTS ("
            "SELECT 1 FROM action_tasks AS carried "
            "WHERE carried.supersedes_task_id=archived.task_id) "
            "ORDER BY archived.created_at DESC,archived.due_at,archived.task_id LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return tuple(
            ArchivedTaskSnapshot(
                task_id=str(row[0]),
                plan_id=str(row[1]),
                title=str(row[2]),
                due_at=str(row[3]),
                created_at=str(row[4]),
                schedule_locked=bool(row[5]),
            )
            for row in rows
        )

    def authorize_paid_followup_delivery(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> bool:
        """Recheck current consent, open fence and paid entitlement before delivery."""
        return self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        )

    def get_task_reminder_delivery_snapshot(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> TaskReminderDeliverySnapshot | None:
        """Fetch task content only for a currently due reminder under paid access."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
            raise ValueError("Invalid task reminder identifier")
        now_iso = now.astimezone(timezone.utc).isoformat()
        row = self._connection.execute(
            "SELECT tasks.task_id,tasks.title,tasks.due_at "
            "FROM task_reminders AS reminders "
            "JOIN action_tasks AS tasks "
            "ON tasks.task_id=reminders.task_id AND tasks.user_id=reminders.user_id "
            "JOIN user_reminders AS settings ON settings.user_id=reminders.user_id "
            "WHERE reminders.user_id=? AND reminders.task_id=? "
            "AND reminders.enabled=1 AND settings.enabled=1 "
            "AND tasks.status='open' AND reminders.next_at<=?",
            (user_id, task_id, now_iso),
        ).fetchone()
        if row is None:
            return None
        return TaskReminderDeliverySnapshot(
            task_id=str(row[0]), title=str(row[1]), due_at=str(row[2])
        )

    def rebalance_overdue_tasks(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> int | None:
        """Adapt overdue plan dates atomically under the same-user consent fence."""
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        from task_schedule import rebalance_overdue_tasks_in_transaction

        return int(
            rebalance_overdue_tasks_in_transaction(
                self._connection,
                user_id,
                now,
                lambda connection, query, params: connection.execute(query, params),
            )
        )

    def complete_task_and_rebalance(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> PaidFollowupTaskCompletionResult | None:
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
            raise ValueError("task_id must be a bounded non-empty string")
        task = self._connection.execute(
            "SELECT title FROM action_tasks WHERE user_id=? AND task_id=? AND status='open'",
            (user_id, task_id),
        ).fetchone()
        if task is None:
            counts = self._connection.execute(
                "SELECT COUNT(*),SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) "
                "FROM action_tasks WHERE user_id=? AND status IN ('open','done')",
                (user_id,),
            ).fetchone()
            return PaidFollowupTaskCompletionResult(
                task_title=None, done=int(counts[1] or 0), total=int(counts[0] or 0),
                adjusted_count=0,
            )
        completed_at = now.astimezone(timezone.utc).isoformat()
        updated = self._connection.execute(
            "UPDATE action_tasks SET status='done',completed_at=?,task_revision=task_revision+1 "
            "WHERE user_id=? AND task_id=? AND status='open'",
            (completed_at, user_id, task_id),
        )
        if updated.rowcount != 1:
            return PaidFollowupTaskCompletionResult(
                task_title=None, done=0, total=0, adjusted_count=0,
            )
        self._connection.execute(
            "UPDATE task_reminders SET enabled=0,"
            "schedule_revision=schedule_revision+CASE WHEN enabled<>0 THEN 1 ELSE 0 END "
            "WHERE task_id=? AND user_id=?",
            (task_id, user_id),
        )
        # Reuse the canonical scheduling policy on this same connection and transaction.
        from task_schedule import rebalance_overdue_tasks_in_transaction
        adjusted = rebalance_overdue_tasks_in_transaction(
            self._connection, user_id, now, lambda connection, query, params: connection.execute(query, params)
        )
        counts = self._connection.execute(
            "SELECT COUNT(*),SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        ).fetchone()
        return PaidFollowupTaskCompletionResult(
            task_title=str(task[0]), done=int(counts[1] or 0),
            total=int(counts[0] or 0), adjusted_count=int(adjusted),
        )

    def reschedule_task(
        self, *, user_id: int, task_id: str, days_from_today: int,
        privacy_version: str, now: datetime
    ) -> bool | None:
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
            raise ValueError("task_id must be a bounded non-empty string")
        if type(days_from_today) is not int or not 1 <= days_from_today <= 30:
            raise ValueError("Task reschedule must be between 1 and 30 days")
        new_due_at = (now.astimezone(timezone.utc) + timedelta(days=days_from_today)).isoformat()
        current = self._connection.execute(
            "SELECT due_at FROM action_tasks "
            "WHERE user_id=? AND task_id=? AND status='open'",
            (user_id, task_id),
        ).fetchone()
        if current is None:
            return False
        updated = self._connection.execute(
            "UPDATE action_tasks SET due_at=?,schedule_locked=1,"
            "task_revision=task_revision+1 "
            "WHERE user_id=? AND task_id=? AND status='open' AND due_at=? "
            "AND (due_at<>? OR schedule_locked<>1)",
            (new_due_at, user_id, task_id, current["due_at"], new_due_at),
        )
        if updated.rowcount != 1:
            return False
        self._connection.execute(
            "INSERT INTO task_schedule_events "
            "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
            "VALUES (?,?,?,?,?,'manual',?)",
            (uuid.uuid4().hex, task_id, user_id, current[0], new_due_at,
             now.astimezone(timezone.utc).isoformat()),
        )
        self._connection.execute(
            "INSERT INTO task_reminders "
            "(task_id,user_id,enabled,next_at,last_sent_at,schedule_revision) "
            "VALUES (?,?,1,?,NULL,1) ON CONFLICT(task_id) DO UPDATE SET "
            "schedule_revision=task_reminders.schedule_revision+CASE "
            "WHEN task_reminders.enabled<>1 OR task_reminders.next_at<>excluded.next_at "
            "THEN 1 ELSE 0 END,"
            "user_id=excluded.user_id,enabled=1,next_at=excluded.next_at,last_sent_at=NULL",
            (task_id, user_id, new_due_at),
        )
        return True

    def carry_forward_archived_task(
        self, *, user_id: int, task_id: str, days_from_today: int,
        privacy_version: str, now: datetime
    ) -> str | None:
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now
        ):
            return None
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
            return None
        if type(days_from_today) is not int or not 1 <= days_from_today <= 30:
            raise ValueError("Carried task due date must be between 1 and 30 days")
        archived = self._connection.execute(
            "SELECT title FROM action_tasks WHERE user_id=? AND task_id=? AND status='archived'",
            (user_id, task_id),
        ).fetchone()
        if archived is None:
            return None
        active = self._connection.execute(
            "SELECT plan_id FROM action_tasks WHERE user_id=? "
            "AND status IN ('open','done') ORDER BY created_at DESC,task_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if active is None:
            return None
        duplicate = self._connection.execute(
            "SELECT 1 FROM action_tasks WHERE user_id=? AND plan_id=? "
            "AND status IN ('open','done') AND lower(trim(title))=lower(trim(?)) LIMIT 1",
            (user_id, active["plan_id"], archived["title"]),
        ).fetchone()
        if duplicate is not None:
            return None
        now_utc = now.astimezone(timezone.utc)
        now_iso = now_utc.isoformat()
        due_at = (now_utc + timedelta(days=days_from_today)).isoformat()
        new_task_id = uuid.uuid4().hex
        inserted = self._connection.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at,completed_at,"
            "schedule_locked,plan_id,supersedes_task_id) "
            "VALUES (?,?,?,?,'open',?,NULL,1,?,?) ON CONFLICT DO NOTHING",
            (
                new_task_id, user_id, archived["title"], due_at, now_iso,
                active["plan_id"], task_id,
            ),
        )
        if inserted.rowcount != 1:
            return None
        self._connection.execute(
            "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
            "VALUES (?,?,1,?,NULL)",
            (new_task_id, user_id, due_at),
        )
        return new_task_id

    def get_progress_snapshot(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> PaidFollowupProgressSnapshot | None:
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite capability cannot be used outside its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for paid follow-up access")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")

        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return None

        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None

        subscription = self._connection.execute(
            "SELECT plan,expires_at FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return None
        expires_at = datetime.fromisoformat(str(subscription[1]).replace("Z", "+00:00"))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return None

        task_rows = self._connection.execute(
            "SELECT due_at,status,completed_at FROM action_tasks "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        ).fetchall()
        done = sum(1 for row in task_rows if row[1] == "done")
        total = len(task_rows)
        completed_on_time = 0
        completed_late = 0
        open_overdue = 0
        late_seconds = []
        for row in task_rows:
            try:
                due_at = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
                if due_at.tzinfo is None:
                    due_at = due_at.replace(tzinfo=timezone.utc)
                if row[1] == "done":
                    if not row[2]:
                        continue
                    completed_at = datetime.fromisoformat(str(row[2]).replace("Z", "+00:00"))
                    if completed_at.tzinfo is None:
                        completed_at = completed_at.replace(tzinfo=timezone.utc)
                    delay = (completed_at - due_at).total_seconds()
                    if delay > 0:
                        completed_late += 1
                        late_seconds.append(delay)
                    else:
                        completed_on_time += 1
                elif due_at < now:
                    open_overdue += 1
            except (TypeError, ValueError, OverflowError):
                continue
        average_late_days = (
            round(sum(late_seconds) / len(late_seconds) / 86400, 1)
            if late_seconds else 0.0
        )

        repeated_rows = self._connection.execute(
            "SELECT tasks.task_id,tasks.title,COUNT(events.event_id) AS change_count "
            "FROM action_tasks AS tasks JOIN task_schedule_events AS events "
            "ON events.task_id=tasks.task_id AND events.user_id=tasks.user_id "
            "WHERE tasks.user_id=? AND tasks.status='open' AND events.source='manual' "
            "GROUP BY tasks.task_id,tasks.title "
            "HAVING COUNT(events.event_id)>=2 "
            "ORDER BY change_count DESC,tasks.due_at,tasks.task_id LIMIT 5",
            (user_id,),
        ).fetchall()
        repeated_tasks = tuple(
            (str(row[0]), str(row[1]), int(row[2])) for row in repeated_rows
        )

        snapshot_rows = self._connection.execute(
            "SELECT recorded_at,income_kopecks,balance_kopecks,debt_ratio,"
            "reserve_months,risk_level FROM financial_snapshots "
            "WHERE user_id=? ORDER BY recorded_at DESC LIMIT 2",
            (user_id,),
        ).fetchall()
        financial_snapshots = tuple(
            (
                str(row[0]),
                int(row[1]) if row[1] is not None else None,
                int(row[2]),
                float(row[3]) if row[3] is not None else None,
                float(row[4]) if row[4] is not None else None,
                str(row[5]),
            )
            for row in snapshot_rows
        )
        return PaidFollowupProgressSnapshot(
            plan=str(subscription[0]),
            done=done,
            total=total,
            completed_on_time=completed_on_time,
            completed_late=completed_late,
            open_overdue=open_overdue,
            average_late_days=average_late_days,
            repeated_tasks=repeated_tasks,
            financial_snapshots=financial_snapshots,
        )


class SQLiteUserDataLifecycleCapability:
    """Atomic fence transition and bounded user-data deletion in one SQLite UoW."""

    _REVOKE_TABLES = (
        "privacy_acceptances", "user_answers", "diagnostic_progress",
        "financial_snapshots", "plan_diagnostic_links", "task_reminders",
        "task_schedule_events", "action_tasks", "action_plan_revisions",
        "user_reminders", "ai_consents", "ai_usage", "ai_requests",
        "expense_breakdowns", "payment_intents", "payment_recovery_confirmations",
        "reminder_deliveries",
    )
    _CLOSE_TABLES = (
        "task_reminders", "task_schedule_events", "action_tasks",
        "plan_diagnostic_links", "action_plan_revisions", "user_reminders",
        "ai_consents", "ai_usage", "ai_requests", "terms_acceptances",
        "privacy_acceptances", "expense_breakdowns", "payment_intents",
        "payment_recovery_confirmations", "financial_snapshots",
        "diagnostic_progress", "user_answers", "reminder_deliveries",
    )

    def __init__(
        self,
        connection: sqlite3.Connection,
        order: SQLiteTransactionLockOrder,
        authorization_fence: AuthorizationFenceCapability,
    ) -> None:
        self._connection = connection
        self._order = order
        self._authorization_fence = authorization_fence

    def _require_fence(
        self,
        transition: AuthorizationFenceTransition,
        reason: AuthorizationFenceReason,
    ) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite capability cannot be used outside its owning transaction")
        if not isinstance(transition, AuthorizationFenceTransition):
            raise TypeError("transition must be an AuthorizationFenceTransition")
        if transition.reason is not reason or not transition.dispatch_blocked:
            raise ValueError("lifecycle transition has an invalid reason or dispatch state")
        if self._order.fence_user_id != transition.user_id:
            raise RuntimeError("authorization fence must be locked first for user-data lifecycle")

    @staticmethod
    def _validate_user_and_time(user_id: int, now: datetime) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            raise ValueError("now must be timezone-aware")

    def _lock_or_create_blocked_fence(
        self, *, user_id: int, now: datetime
    ) -> UserAuthorizationFenceRecord:
        """Create only the fail-closed v0 fence; never bootstrap an allowed state."""
        self._validate_user_and_time(user_id, now)
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite lifecycle capability requires its owning transaction")
        if self._order.fence_user_id not in (None, user_id):
            raise RuntimeError("one transaction cannot lock authorization fences for multiple users")
        created_at = (
            now.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        self._connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,0,1,NULL,?) ON CONFLICT(user_id) DO NOTHING",
            (user_id, created_at),
        )
        return self._authorization_fence.lock_authorization_fence(user_id)

    def accept_privacy_consent_for_user(
        self, *, user_id: int, version: str, now: datetime
    ) -> None:
        """Atomically store explicit consent and restore only a non-closed account."""
        self._validate_user_and_time(user_id, now)
        acceptance = UserPrivacyAcceptance(
            user_id=user_id,
            accepted_at=now,
            version=version,
        )
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE:
            raise RuntimeError("account close is irreversible")
        if record.dispatch_blocked:
            transition = AuthorizationFenceTransition(
                user_id=user_id,
                expected_version=record.authorization_version,
                reason=AuthorizationFenceReason.AUTHORIZED_RESTORE,
                dispatch_blocked=False,
                updated_at=now,
            )
            self._authorization_fence.transition_authorization_fence(transition)
        accepted_at = (
            acceptance.accepted_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        self._connection.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) "
            "VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "accepted_at=excluded.accepted_at,version=excluded.version",
            (user_id, accepted_at, acceptance.version),
        )

    def revoke_privacy_consent_for_user(
        self, *, user_id: int, now: datetime
    ) -> None:
        """Atomically block dispatch, record privacy revoke and erase product data."""
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE:
            raise RuntimeError("account close is already in progress")
        transition = AuthorizationFenceTransition(
            user_id=user_id,
            expected_version=record.authorization_version,
            reason=AuthorizationFenceReason.PRIVACY_REVOKE,
            dispatch_blocked=True,
            updated_at=now,
        )
        self.revoke_privacy_consent(transition=transition)

    def begin_account_close_for_user(
        self, *, user_id: int, now: datetime
    ) -> UserAuthorizationFenceRecord:
        """Commit ACCOUNT_CLOSE before external cancellation; keep all user data."""
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if (
            record.dispatch_blocked
            and record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE
        ):
            self._connection.execute(
                "DELETE FROM privacy_acceptances WHERE user_id=?",
                (user_id,),
            )
            return record
        transition = AuthorizationFenceTransition(
            user_id=user_id,
            expected_version=record.authorization_version,
            reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
            dispatch_blocked=True,
            updated_at=now,
        )
        updated = self._authorization_fence.transition_authorization_fence(transition)
        # The user has explicitly requested account closure. Withdraw the
        # processing consent immediately while retaining data for safe finalization.
        self._connection.execute(
            "DELETE FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        )
        return updated

    def _delete_product_rows(self, *, user_id: int, tables: tuple[str, ...]) -> None:
        # This fixed allowlist intentionally excludes payments, subscriptions,
        # ExternalOperation records, Telegram inbox events and audit evidence.
        self._connection.execute(
            "DELETE FROM ai_request_reconciliation_confirmations "
            "WHERE request_id IN (SELECT request_id FROM ai_requests WHERE user_id=?)",
            (user_id,),
        )
        if "reminder_deliveries" in tables:
            # Keep only occurrences whose provider call may still be in flight.
            # The reminder worker purges these after recording a terminal outcome.
            self._connection.execute(
                "DELETE FROM reminder_deliveries WHERE user_id=? AND ("
                "external_operation_id IS NULL OR NOT EXISTS ("
                "SELECT 1 FROM external_operations eo "
                "WHERE eo.operation_id=reminder_deliveries.external_operation_id "
                "AND eo.status IN ('claimed','running')))",
                (user_id,),
            )
        for table in tables:
            if table == "reminder_deliveries":
                continue
            self._connection.execute(
                f"DELETE FROM {table} WHERE user_id=?",
                (user_id,),
            )

    def revoke_privacy_consent(
        self, *, transition: AuthorizationFenceTransition
    ) -> None:
        """Block all new authorized dispatch and erase revocable product data."""
        self._require_fence(transition, AuthorizationFenceReason.PRIVACY_REVOKE)
        self._authorization_fence.transition_authorization_fence(transition)
        self._delete_product_rows(user_id=transition.user_id, tables=self._REVOKE_TABLES)

    def close_account(
        self,
        *,
        transition: AuthorizationFenceTransition,
        cancellation: AccountCloseCancellationReceipt,
        now: datetime,
    ) -> None:
        """Persist close only after a verified terminal provider-cancellation result."""
        self._require_fence(transition, AuthorizationFenceReason.ACCOUNT_CLOSE)
        if not isinstance(cancellation, AccountCloseCancellationReceipt):
            raise TypeError("cancellation must be an AccountCloseCancellationReceipt")
        if cancellation.user_id != transition.user_id:
            raise ValueError("cancellation receipt does not match the account owner")
        if cancellation.outcome is AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION:
            subscription = self._connection.execute(
                "SELECT status,auto_renew FROM subscriptions WHERE user_id=?",
                (transition.user_id,),
            ).fetchone()
            if subscription is not None and (
                subscription[0] == "active" or bool(subscription[1])
            ):
                raise ValueError("active or auto-renewing subscription requires exact cancellation evidence")
            active_chain = self._connection.execute(
                "SELECT initial_charge_id FROM telegram_subscription_chains "
                "WHERE user_id=? AND (auto_renew IN ('enabled','unknown') "
                "OR state IN ('unknown','review_required')) LIMIT 1",
                (transition.user_id,),
            ).fetchone()
            if active_chain is not None:
                raise ValueError("enabled or unknown provider chain requires exact cancellation evidence")
        else:
            subscription = self._connection.execute(
                "SELECT telegram_charge_id,auto_renew FROM subscriptions WHERE user_id=?",
                (transition.user_id,),
            ).fetchone()
            if (
                subscription is None
                or subscription[0] != cancellation.initial_charge_id
            ):
                raise ValueError("cancellation receipt does not match the current subscription chain")
            if bool(subscription[1]):
                raise ValueError("local subscription auto-renew is not confirmed disabled")
            chain = self._connection.execute(
                "SELECT auto_renew,state FROM telegram_subscription_chains "
                "WHERE user_id=? AND initial_charge_id=?",
                (transition.user_id, cancellation.initial_charge_id),
            ).fetchone()
            if (
                chain is None
                or chain[0] != "disabled"
                or chain[1] != "active"
            ):
                raise ValueError("provider chain is missing or not locally confirmed disabled")
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            raise ValueError("now must be timezone-aware")
        self._authorization_fence.transition_authorization_fence(transition)
        self._delete_product_rows(user_id=transition.user_id, tables=self._CLOSE_TABLES)
        updated_at = (
            now.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        self._connection.execute(
            "UPDATE subscriptions SET status='cancelled',auto_renew=0,updated_at=? "
            "WHERE user_id=?",
            (updated_at, transition.user_id),
        )


class SQLiteUserDataFinancialHistoryCapability:
    """Read bounded financial snapshots inside the caller-owned USER_DATA transaction."""

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def get_snapshots(
        self, *, user_id: int, privacy_version: str, limit: int
    ) -> tuple[FinancialHistorySnapshot, ...] | None:
        if not self._connection.in_transaction:
            raise RuntimeError("financial history capability requires its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for financial history")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if type(limit) is not int or not 1 <= limit <= 12:
            raise ValueError("financial history limit must be between 1 and 12")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return None
        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None
        rows = self._connection.execute(
            "SELECT recorded_at,income_kopecks,balance_kopecks,debt_ratio,"
            "reserve_months,risk_level FROM financial_snapshots "
            "WHERE user_id=? ORDER BY recorded_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return tuple(
            FinancialHistorySnapshot(
                recorded_at=str(row[0]),
                income_kopecks=int(row[1]),
                balance_kopecks=int(row[2]),
                debt_ratio=str(row[3]) if row[3] is not None else None,
                reserve_months=str(row[4]) if row[4] is not None else None,
                risk_level=str(row[5]),
            )
            for row in rows
        )

