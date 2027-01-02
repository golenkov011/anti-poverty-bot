"""PostgreSQL USER_DATA adapters scoped to the caller-owned transaction."""
from __future__ import annotations

from datetime import datetime

from psycopg.pq import TransactionStatus

from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import UserPrivacyAcceptance, UserTaskSnapshot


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
