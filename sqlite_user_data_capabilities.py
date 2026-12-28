"""SQLite user-data capabilities scoped to the caller-owned transaction."""
from __future__ import annotations

import sqlite3
from typing import Any

from sqlite_transaction_lock_order import SQLiteTransactionLockOrder
from transaction_uow import UserPrivacyAcceptance


def _require_active_transaction(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        raise RuntimeError("SQLite capability cannot be used outside its owning transaction")


def _row_dict(cursor: sqlite3.Cursor, row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip((item[0] for item in cursor.description or ()), row))


class SQLiteUserDataPrivacyConsentCapability:
    """Read existing privacy consent only after the same user's fence is locked."""

    def __init__(
        self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder
    ) -> None:
        self._connection = connection
        self._order = order

    def get_privacy_acceptance(self, *, user_id: int) -> UserPrivacyAcceptance | None:
        _require_active_transaction(self._connection)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for privacy-consent access")
        cursor = self._connection.execute(
            "SELECT user_id,accepted_at,version FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            return None
        accepted_at = row["accepted_at"]
        if not isinstance(accepted_at, str) or not accepted_at:
            raise RuntimeError("privacy acceptance timestamp is missing")
        from datetime import datetime
        parsed_at = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
        return UserPrivacyAcceptance(
            user_id=row["user_id"], accepted_at=parsed_at, version=row["version"],
        )
