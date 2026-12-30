"""SQLite adapter for atomic diagnostic finalization under current consent."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
import uuid

from sqlite_transaction_lock_order import SQLiteTransactionLockOrder
from transaction_uow import DiagnosticFinalizationCommand


class SQLiteUserDataDiagnosticFinalizationCapability:
    """Atomically finalize the complete diagnostic under the user's privacy fence."""

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def finalize_diagnostic(self, *, command: DiagnosticFinalizationCommand) -> bool:
        if not self._connection.in_transaction:
            raise RuntimeError("diagnostic finalization requires its owning transaction")
        if not isinstance(command, DiagnosticFinalizationCommand):
            raise TypeError("command must be a DiagnosticFinalizationCommand")
        user_id = command.user_id
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for diagnostic finalization")

        import json
        from storage import _validate_progress_payload, StorageError

        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        acceptance = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, command.privacy_version),
        ).fetchone()
        if fence is None or bool(fence[0]) or acceptance is None:
            raise StorageError("Current privacy consent is unavailable for diagnostic finalization")

        subscription = self._connection.execute(
            "SELECT plan,expires_at FROM subscriptions "
            "WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        active_subscription_plan = None
        if subscription is not None:
            try:
                expires_at = datetime.fromisoformat(
                    str(subscription[1]).replace("Z", "+00:00")
                )
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at > command.now.astimezone(timezone.utc):
                    active_subscription_plan = str(subscription[0])
            except (TypeError, ValueError, OverflowError) as exc:
                raise StorageError(
                    "Subscription state cannot be verified during diagnostic finalization"
                ) from exc
        if active_subscription_plan != command.expected_subscription_plan:
            raise StorageError(
                "Subscription changed during diagnostic finalization; retry the last answer"
            )

        try:
            expected_answers = json.loads(command.answers_json)
        except (TypeError, ValueError) as exc:
            raise ValueError("diagnostic finalization answers are invalid JSON") from exc
        if not isinstance(expected_answers, dict):
            raise ValueError("diagnostic finalization answers must be an object")
        if expected_answers.get("user_id") != user_id or type(expected_answers.get("user_id")) is not int:
            raise ValueError("diagnostic finalization answers belong to another user")
        if expected_answers.get("current_step") != "complete":
            raise ValueError("diagnostic finalization answers are not complete")
        final_income_stability = expected_answers.get("income_stability")
        if not isinstance(final_income_stability, str) or final_income_stability.strip().casefold() not in {
            "stable", "unstable", "стабильный", "нестабильный", "нестабильная"
        }:
            raise ValueError("final diagnostic income stability is invalid")
        expected_answers["current_step"] = "stability"

        now = command.now.astimezone(timezone.utc).isoformat()
        progress = self._connection.execute(
            "SELECT user_id,current_step,answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if progress is not None and progress[1] != "stability":
            raise StorageError("Saved diagnostic progress is not at the final questionnaire step")

        if progress is not None:
            try:
                saved_answers = json.loads(progress[2])
                if not isinstance(saved_answers, dict):
                    raise ValueError("Progress payload must be a JSON object")
                _validate_progress_payload(saved_answers, user_id, progress[1])
                last_message_id = saved_answers.pop("last_message_id", None)
                if last_message_id is not None and (
                    type(last_message_id) is not int or last_message_id <= 0
                ):
                    raise ValueError("Progress last_message_id is invalid")
                saved_answers["current_step"] = progress[1]
                expected_answers["income_stability"] = saved_answers["income_stability"]
                if saved_answers != expected_answers:
                    raise StorageError("Submitted diagnostic answers do not match persisted progress")
                expected_answers["income_stability"] = final_income_stability
            except StorageError:
                raise
            except (TypeError, ValueError, KeyError, OverflowError) as exc:
                raise StorageError("Saved diagnostic progress cannot be verified safely") from exc

        else:
            profile = self._connection.execute(
                "SELECT income_kopecks,essential_expenses_kopecks,"
                "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
                "has_overdue,tracks_expenses,has_budget,impulse_spending,income_stability,"
                "current_step FROM user_answers WHERE user_id=?",
                (user_id,),
            ).fetchone()
            expected_profile = (
                expected_answers["income_kopecks"],
                expected_answers["essential_expenses_kopecks"],
                expected_answers["discretionary_expenses_kopecks"],
                expected_answers["debt_payment_kopecks"],
                expected_answers["savings_kopecks"],
                bool(expected_answers["has_overdue"]),
                bool(expected_answers["tracks_expenses"]),
                bool(expected_answers["has_budget"]),
                bool(expected_answers["impulse_spending"]),
                expected_answers["income_stability"],
                "complete",
            )
            if profile is None or tuple(profile[index] for index in range(11)) != expected_profile:
                raise StorageError("No matching in-progress diagnostic or committed profile exists")
            snapshot = self._connection.execute(
                "SELECT snapshot_id FROM financial_snapshots WHERE user_id=? "
                "AND income_kopecks=? AND balance_kopecks=? AND risk_level=? "
                "ORDER BY recorded_at DESC LIMIT 1",
                (user_id, expected_answers["income_kopecks"], command.balance_kopecks, command.risk_level),
            ).fetchone()
            if snapshot is None:
                raise StorageError("Completed profile exists without its diagnostic snapshot")
            return False

        values = (
            user_id,
            expected_answers["income_kopecks"],
            expected_answers["essential_expenses_kopecks"],
            expected_answers["discretionary_expenses_kopecks"],
            expected_answers["debt_payment_kopecks"],
            expected_answers["savings_kopecks"],
            bool(expected_answers["has_overdue"]),
            bool(expected_answers["tracks_expenses"]),
            bool(expected_answers["has_budget"]),
            bool(expected_answers["impulse_spending"]),
            expected_answers["income_stability"],
            "complete",
        )
        self._connection.execute(
            "INSERT INTO user_answers "
            "(user_id,income_kopecks,essential_expenses_kopecks,"
            "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
            "has_overdue,tracks_expenses,has_budget,impulse_spending,income_stability,current_step) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "income_kopecks=excluded.income_kopecks,"
            "essential_expenses_kopecks=excluded.essential_expenses_kopecks,"
            "discretionary_expenses_kopecks=excluded.discretionary_expenses_kopecks,"
            "debt_payment_kopecks=excluded.debt_payment_kopecks,"
            "savings_kopecks=excluded.savings_kopecks,has_overdue=excluded.has_overdue,"
            "tracks_expenses=excluded.tracks_expenses,has_budget=excluded.has_budget,"
            "impulse_spending=excluded.impulse_spending,income_stability=excluded.income_stability,"
            "current_step=excluded.current_step",
            values,
        )
        deleted = self._connection.execute(
            "DELETE FROM diagnostic_progress WHERE user_id=?", (user_id,)
        )
        if deleted.rowcount != 1:
            raise StorageError("Diagnostic progress changed during finalization")

        income = expected_answers["income_kopecks"]
        balance = command.balance_kopecks
        debt_ratio = command.debt_ratio
        reserve_months = command.reserve_months
        risk_level = command.risk_level
        self._connection.execute(
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) VALUES (?,?,?,?,?,?,?,?)",
            (command.snapshot_id,user_id,now,income,balance,debt_ratio,reserve_months,risk_level),
        )
        self._connection.execute(
            "DELETE FROM financial_snapshots WHERE user_id=? AND snapshot_id NOT IN "
            "(SELECT snapshot_id FROM financial_snapshots WHERE user_id=? "
            "ORDER BY recorded_at DESC LIMIT 12)",
            (user_id,user_id),
        )
        previous = self._connection.execute(
            "SELECT plan_id,COUNT(*) AS total,"
            "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count,"
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_count "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done') "
            "GROUP BY plan_id ORDER BY MAX(created_at) DESC,plan_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        previous_plan_id = previous[0] if previous else None
        previous_open = int(previous[2] or 0) if previous else 0
        previous_done = int(previous[3] or 0) if previous else 0
        self._connection.execute(
            "UPDATE action_tasks SET status=CASE WHEN status='done' "
            "THEN 'archived_done' ELSE 'archived' END,"
            "task_revision=task_revision+1 "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        )
        self._connection.execute(
            "UPDATE task_reminders SET enabled=0,"
            "schedule_revision=schedule_revision+1 WHERE user_id=? AND enabled<>0",
            (user_id,),
        )
        for title, due_days in zip(command.task_titles, command.due_days):
            task_id = uuid.uuid4().hex
            due_at = (command.now.astimezone(timezone.utc) + timedelta(days=due_days)).isoformat()
            self._connection.execute(
                "INSERT INTO action_tasks "
                "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id) "
                "VALUES (?,?,?,?, 'open',?,NULL,?)",
                (task_id,user_id,title.strip(),due_at,now,command.plan_id),
            )
            self._connection.execute(
                "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
                "VALUES (?,?,1,?,NULL)",
                (task_id,user_id,due_at),
            )
        self._connection.execute(
            "INSERT INTO action_plan_revisions "
            "(plan_id,user_id,previous_plan_id,source,created_at,previous_open_count,"
            "previous_done_count,new_task_count) VALUES (?,?,?,?,?,?,?,?)",
            (command.plan_id,user_id,previous_plan_id,"diagnostic_refresh",now,
             previous_open,previous_done,len(command.task_titles)),
        )
        self._connection.execute(
            "INSERT INTO plan_diagnostic_links "
            "(plan_id,user_id,snapshot_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) VALUES (?,?,?,?,?,?,?,?,?)",
            (command.plan_id,user_id,command.snapshot_id,now,income,balance,
             debt_ratio,reserve_months,risk_level),
        )
        return True

