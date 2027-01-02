"""PostgreSQL USER_DATA adapters scoped to the caller-owned transaction."""
from __future__ import annotations

from datetime import datetime
import json

from psycopg.pq import TransactionStatus

from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import (
    DiagnosticProfileSnapshot,
    FinancialHistorySnapshot,
    DiagnosticProgressRecord,
    UserPrivacyAcceptance,
    UserTaskSnapshot,
)


class PostgresUserDataPrivacyConsentCapability:
    """Read privacy consent and active tasks under the same user's locked fence."""

    def __init__(self, connection, order: PostgresTransactionLockOrder) -> None:
        if connection is None or not callable(getattr(connection, "execute", None)):
            raise TypeError("connection must provide execute()")
        if not isinstance(order, PostgresTransactionLockOrder):
            raise TypeError("order must be a PostgresTransactionLockOrder")
        self._connection = connection
        self._order = order

    def _require_user_transaction(self, user_id: int) -> None:
        try:
            status = self._connection.info.transaction_status
        except Exception:
            raise RuntimeError("PostgreSQL transaction status is unavailable") from None
        if status != TransactionStatus.INTRANS:
            raise RuntimeError(
                "PostgreSQL privacy capability requires its active owning transaction"
            )
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError(
                "authorization fence must be locked first for privacy-consent access"
            )

    @staticmethod
    def _validate_privacy_version(privacy_version: str, *, bounded: bool) -> None:
        if not isinstance(privacy_version, str) or not privacy_version.strip():
            raise ValueError("privacy_version is required")
        if bounded and len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")

    @staticmethod
    def _mapping(row, label: str) -> dict:
        if not isinstance(row, dict):
            raise RuntimeError(f"persisted {label} row has an invalid mapping")
        return row

    def get_privacy_acceptance(self, *, user_id: int) -> UserPrivacyAcceptance | None:
        self._require_user_transaction(user_id)
        row = self._connection.execute(
            "SELECT user_id,accepted_at,version FROM privacy_acceptances "
            "WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "privacy acceptance")
        accepted_at = row.get("accepted_at")
        if not isinstance(accepted_at, str) or not accepted_at:
            raise RuntimeError("privacy acceptance timestamp is missing")
        try:
            parsed_at = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
            return UserPrivacyAcceptance(
                user_id=row["user_id"],
                accepted_at=parsed_at,
                version=row["version"],
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError("persisted privacy acceptance row is invalid") from None

    def authorize_sensitive_data_delivery(
        self, *, user_id: int, privacy_version: str
    ) -> bool:
        """Recheck current consent and open fence immediately before delivery."""
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=False)
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if fence is None:
            return False
        fence = self._mapping(fence, "authorization fence")
        return fence.get("dispatch_blocked") is False and acceptance is not None

    def get_active_tasks(
        self, *, user_id: int, privacy_version: str
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read only this user's active tasks under current consent and open fence."""
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return None
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return None
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None
        rows = self._connection.execute(
            "SELECT task_id,title,due_at,status,completed_at,created_at "
            "FROM action_tasks WHERE user_id=%s AND status IN ('open','done') "
            "ORDER BY due_at,created_at",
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

class PostgresUserDataDiagnosticProgressCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Persist diagnostic progress and read completed profiles under current consent."""

    def _has_current_consent(self, user_id: int, privacy_version: str) -> bool:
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
        return acceptance is not None

    def save_progress_record(
        self, *, user_id: int, answers_json: str, current_step: str,
        privacy_version: str
    ) -> bool:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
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
            "VALUES (%s,%s,%s) ON CONFLICT(user_id) DO UPDATE SET "
            "answers_json=excluded.answers_json,current_step=excluded.current_step",
            (user_id, answers_json, current_step),
        )
        return True

    def get_progress_record(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProgressRecord | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT answers_json,current_step FROM diagnostic_progress WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "diagnostic progress")
        try:
            answers_json = row["answers_json"]
            current_step = row["current_step"]
            if not isinstance(answers_json, str) or not isinstance(current_step, str):
                raise ValueError("progress fields are not text")
            return DiagnosticProgressRecord(
                user_id=user_id,
                answers_json=answers_json,
                current_step=current_step,
            )
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("persisted diagnostic progress row is invalid") from None

    def get_completed_profile(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProfileSnapshot | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT user_id,income_kopecks,essential_expenses_kopecks,"
            "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
            "has_overdue,tracks_expenses,has_budget,impulse_spending,"
            "income_stability,current_step FROM user_answers "
            "WHERE user_id=%s AND current_step='complete'",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "completed diagnostic profile")
        try:
            return DiagnosticProfileSnapshot(
                user_id=int(row["user_id"]),
                income_kopecks=int(row["income_kopecks"] or 0),
                essential_expenses_kopecks=int(row["essential_expenses_kopecks"] or 0),
                discretionary_expenses_kopecks=int(row["discretionary_expenses_kopecks"] or 0),
                debt_payment_kopecks=int(row["debt_payment_kopecks"] or 0),
                savings_kopecks=int(row["savings_kopecks"] or 0),
                has_overdue=bool(row["has_overdue"]),
                tracks_expenses=bool(row["tracks_expenses"]),
                has_budget=bool(row["has_budget"]),
                impulse_spending=bool(row["impulse_spending"]),
                income_stability=str(row["income_stability"] or "stable"),
                current_step=str(row["current_step"] or "start"),
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError("persisted completed diagnostic profile is invalid") from None

    def delete_progress_record(self, *, user_id: int) -> bool:
        self._require_user_transaction(user_id)
        self._connection.execute(
            "DELETE FROM diagnostic_progress WHERE user_id=%s",
            (user_id,),
        )
        return True

class PostgresUserDataFinancialHistoryCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Read bounded financial snapshots under current privacy consent."""

    def get_snapshots(
        self, *, user_id: int, privacy_version: str, limit: int
    ) -> tuple[FinancialHistorySnapshot, ...] | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if type(limit) is not int or not 1 <= limit <= 12:
            raise ValueError("financial history limit must be between 1 and 12")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return None
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return None
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None
        rows = self._connection.execute(
            "SELECT recorded_at,income_kopecks,balance_kopecks,debt_ratio,"
            "reserve_months,risk_level FROM financial_snapshots "
            "WHERE user_id=%s ORDER BY recorded_at DESC LIMIT %s",
            (user_id, limit),
        ).fetchall()
        result = []
        for row in rows:
            row = self._mapping(row, "financial snapshot")
            try:
                result.append(
                    FinancialHistorySnapshot(
                        recorded_at=str(row["recorded_at"]),
                        income_kopecks=int(row["income_kopecks"]),
                        balance_kopecks=int(row["balance_kopecks"]),
                        debt_ratio=(
                            str(row["debt_ratio"])
                            if row["debt_ratio"] is not None else None
                        ),
                        reserve_months=(
                            str(row["reserve_months"])
                            if row["reserve_months"] is not None else None
                        ),
                        risk_level=str(row["risk_level"]),
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RuntimeError("persisted financial snapshot row is invalid") from None
        return tuple(result)

