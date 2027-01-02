"""PostgreSQL Authorization Fence capability for one caller-owned UoW.

The capability never opens, commits, rolls back, closes, migrates, or seeds a
connection. Its caller owns the transaction and must expose it only through a
purpose-bound capability composition.
"""
from __future__ import annotations

from datetime import datetime, timezone

from psycopg.pq import TransactionStatus

from user_authorization_fence import (
    AuthorizationFenceConflict,
    AuthorizationFenceSnapshot,
    AuthorizationFenceTransition,
    AuthorizationFenceReason,
    UserAuthorizationFenceRecord,
    apply_authorization_fence_transition,
    snapshot_authorization_fence,
)


class PostgresTransactionLockOrder:
    """Track the fence-first lock state shared by capabilities in one UoW."""

    __slots__ = (
        "fence_user_id",
        "fence_dispatch_blocked",
        "payment_user_id",
        "occurrence_id",
        "occurrence_user_id",
        "occurrence_operation_id",
        "pending_operation_id",
    )

    def __init__(self) -> None:
        self.fence_user_id: int | None = None
        self.fence_dispatch_blocked: bool | None = None
        self.payment_user_id: int | None = None
        self.occurrence_id: str | None = None
        self.occurrence_user_id: int | None = None
        self.occurrence_operation_id: str | None = None
        self.pending_operation_id: str | None = None


class PostgresAuthorizationFenceCapability:
    """Lock and transition one existing user's fence inside the active UoW."""

    _SELECT = (
        "SELECT user_id,authorization_version,dispatch_blocked,reason,updated_at "
        "FROM user_authorization_fences WHERE user_id=%s"
    )
    _RETURNING = (
        " RETURNING user_id,authorization_version,dispatch_blocked,reason,updated_at"
    )

    def __init__(self, connection, order: PostgresTransactionLockOrder) -> None:
        if connection is None or not callable(getattr(connection, "execute", None)):
            raise TypeError("connection must provide execute()")
        if not isinstance(order, PostgresTransactionLockOrder):
            raise TypeError("order must be a PostgresTransactionLockOrder")
        self._connection = connection
        self._order = order

    def _require_active_transaction(self) -> None:
        try:
            status = self._connection.info.transaction_status
        except Exception:
            raise RuntimeError("PostgreSQL transaction status is unavailable") from None
        if status != TransactionStatus.INTRANS:
            raise RuntimeError(
                "PostgreSQL Authorization Fence requires its active owning transaction"
            )

    @staticmethod
    def _validate_user_id(user_id: int) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")

    @staticmethod
    def _record_from_row(row) -> UserAuthorizationFenceRecord:
        if not isinstance(row, dict):
            raise AuthorizationFenceConflict(
                "authorization fence row has an invalid mapping"
            )
        try:
            updated_at_value = row["updated_at"]
            if not isinstance(updated_at_value, str):
                raise ValueError("timestamp type is invalid")
            updated_at = datetime.fromisoformat(
                updated_at_value.replace("Z", "+00:00")
            )
            if updated_at.tzinfo is None or updated_at.utcoffset() is None:
                raise ValueError("timestamp is not timezone-aware")
            reason_value = row["reason"]
            reason = (
                AuthorizationFenceReason(reason_value)
                if reason_value is not None
                else None
            )
            return UserAuthorizationFenceRecord(
                user_id=row["user_id"],
                authorization_version=row["authorization_version"],
                dispatch_blocked=row["dispatch_blocked"],
                reason=reason,
                updated_at=updated_at,
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise AuthorizationFenceConflict(
                "authorization fence row is invalid"
            ) from None

    @staticmethod
    def _serialize_timestamp(value: datetime) -> str:
        return (
            value.astimezone(timezone.utc)
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )

    def _read(self, user_id: int) -> UserAuthorizationFenceRecord:
        self._require_active_transaction()
        row = self._connection.execute(
            self._SELECT, (user_id,)
        ).fetchone()
        if row is None:
            raise AuthorizationFenceConflict(
                "authorization fence is missing; dispatch is blocked"
            )
        return self._record_from_row(row)

    def lock_authorization_fence(
        self, user_id: int
    ) -> UserAuthorizationFenceRecord:
        self._validate_user_id(user_id)
        self._require_active_transaction()
        if self._order.payment_user_id is not None:
            raise RuntimeError(
                "authorization fence must be acquired before payment scope"
            )
        if self._order.fence_user_id not in (None, user_id):
            raise RuntimeError(
                "one transaction cannot lock authorization fences for multiple users"
            )

        row = self._connection.execute(
            self._SELECT + " FOR UPDATE", (user_id,)
        ).fetchone()
        if row is None:
            raise AuthorizationFenceConflict(
                "authorization fence is missing; dispatch is blocked"
            )
        record = self._record_from_row(row)
        self._order.fence_user_id = user_id
        self._order.fence_dispatch_blocked = record.dispatch_blocked
        return record

    def read_authorization_fence_snapshot(
        self, user_id: int
    ) -> AuthorizationFenceSnapshot:
        self._validate_user_id(user_id)
        if self._order.fence_user_id != user_id:
            raise RuntimeError(
                "authorization fence must be locked before reading its snapshot"
            )
        return snapshot_authorization_fence(self._read(user_id))

    def transition_authorization_fence(
        self, transition: AuthorizationFenceTransition
    ) -> UserAuthorizationFenceRecord:
        if not isinstance(transition, AuthorizationFenceTransition):
            raise TypeError("transition must be an AuthorizationFenceTransition")
        self._require_active_transaction()
        if self._order.fence_user_id != transition.user_id:
            raise RuntimeError(
                "authorization fence must be locked before transition"
            )

        current = self._read(transition.user_id)
        updated = apply_authorization_fence_transition(current, transition)
        cursor = self._connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=%s,"
            "dispatch_blocked=%s,reason=%s,updated_at=%s "
            "WHERE user_id=%s AND authorization_version=%s"
            + self._RETURNING,
            (
                updated.authorization_version,
                updated.dispatch_blocked,
                updated.reason.value if updated.reason else None,
                self._serialize_timestamp(updated.updated_at),
                updated.user_id,
                transition.expected_version,
            ),
        )
        row = cursor.fetchone()
        if cursor.rowcount != 1 or row is None:
            raise AuthorizationFenceConflict(
                "authorization fence compare-and-swap failed"
            )
        persisted = self._record_from_row(row)
        if persisted != updated:
            raise AuthorizationFenceConflict(
                "authorization fence update returned an inconsistent state"
            )
        self._order.fence_dispatch_blocked = updated.dispatch_blocked
        return updated
