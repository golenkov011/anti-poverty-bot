"""PostgreSQL paid-follow-up USER_DATA capability, built incrementally."""
from __future__ import annotations

from datetime import datetime, timezone

from psycopg.pq import TransactionStatus

from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import UserTaskSnapshot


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
