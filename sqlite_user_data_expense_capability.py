"""SQLite expense-breakdown capability scoped to the user's consent and entitlement."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from models import MAX_MONEY_KOPECKS
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder
from user_data_preference_contracts import ExpenseBreakdownSnapshot


class SQLiteUserDataExpenseBreakdownCapability:
    """Save, read and delete completed expense reports in the caller's USER_DATA UoW."""

    _MAX_ITEMS = 12
    _MAX_CATEGORY_LENGTH = 40
    _RETENTION_DAYS = 30

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_user_transaction(self, user_id: int) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("expense breakdown capability requires its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for expense breakdown access")

    @staticmethod
    def _utc_now(now: datetime) -> datetime:
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _parse_timestamp(value: object, field: str) -> datetime:
        if not isinstance(value, str) or not value:
            raise RuntimeError(f"saved expense breakdown {field} is missing")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RuntimeError(f"saved expense breakdown {field} is invalid") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _has_current_consent(self, user_id: int, privacy_version: str) -> bool:
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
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

    def _has_paid_access(self, *, user_id: int, privacy_version: str, now: datetime) -> bool:
        if not self._has_current_consent(user_id, privacy_version):
            return False
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        expires_at = self._parse_timestamp(subscription[0], "subscription expiry")
        return expires_at > self._utc_now(now)

    def _normalize_items(
        self, items: tuple[tuple[str, int], ...]
    ) -> tuple[tuple[str, int], ...]:
        if not isinstance(items, tuple) or not 1 <= len(items) <= self._MAX_ITEMS:
            raise ValueError("Expense breakdown must contain 1 to 12 items")
        normalized: list[tuple[str, int]] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ValueError("Invalid expense item")
            category, amount = item
            if (
                not isinstance(category, str)
                or not 1 <= len(category.strip()) <= self._MAX_CATEGORY_LENGTH
            ):
                raise ValueError("Invalid expense category")
            if (
                type(amount) is not int
                or amount < 0
                or amount > MAX_MONEY_KOPECKS
            ):
                raise ValueError("Invalid expense amount")
            normalized_category = category.strip()
            key = normalized_category.casefold()
            if key in seen:
                raise ValueError("Duplicate expense category")
            seen.add(key)
            normalized.append((normalized_category, amount))
        return tuple(normalized)

    def save_breakdown(
        self, *, user_id: int, items: tuple[tuple[str, int], ...],
        privacy_version: str, now: datetime
    ) -> bool | None:
        self._require_user_transaction(user_id)
        now_utc = self._utc_now(now)
        normalized = self._normalize_items(items)
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now_utc
        ):
            return None
        payload = [
            {"category": category, "amount_kopecks": amount}
            for category, amount in normalized
        ]
        self._connection.execute(
            "INSERT INTO expense_breakdowns (user_id,data_json,updated_at,expires_at) "
            "VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "data_json=excluded.data_json,updated_at=excluded.updated_at,"
            "expires_at=excluded.expires_at",
            (
                user_id,
                json.dumps(payload, ensure_ascii=False),
                now_utc.isoformat(),
                (now_utc + timedelta(days=self._RETENTION_DAYS)).isoformat(),
            ),
        )
        return True

    def get_breakdown(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> ExpenseBreakdownSnapshot | None:
        self._require_user_transaction(user_id)
        now_utc = self._utc_now(now)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT data_json,updated_at,expires_at FROM expense_breakdowns WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        updated_at = self._parse_timestamp(row[1], "updated_at")
        expires_at = self._parse_timestamp(row[2], "expires_at")
        if expires_at <= now_utc:
            self._connection.execute(
                "DELETE FROM expense_breakdowns WHERE user_id=? AND expires_at<=?",
                (user_id, now_utc.isoformat()),
            )
            return None
        try:
            raw_items = json.loads(row[0])
        except (TypeError, ValueError) as exc:
            raise RuntimeError("saved expense breakdown JSON is invalid") from exc
        if not isinstance(raw_items, list):
            raise RuntimeError("saved expense breakdown has an invalid shape")
        parsed_items: list[tuple[str, int]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                raise RuntimeError("saved expense breakdown contains an invalid item")
            category = item.get("category")
            amount = item.get("amount_kopecks")
            if (
                not isinstance(category, str)
                or not 1 <= len(category.strip()) <= self._MAX_CATEGORY_LENGTH
                or type(amount) is not int
                or amount < 0
                or amount > MAX_MONEY_KOPECKS
            ):
                raise RuntimeError("saved expense breakdown contains invalid values")
            parsed_items.append((category.strip(), amount))
        try:
            items = self._normalize_items(tuple(parsed_items))
        except ValueError as exc:
            raise RuntimeError("saved expense breakdown contains invalid categories") from exc
        return ExpenseBreakdownSnapshot(
            items=items, updated_at=updated_at, expires_at=expires_at
        )

    def delete_breakdown(self, *, user_id: int) -> bool:
        self._require_user_transaction(user_id)
        result = self._connection.execute(
            "DELETE FROM expense_breakdowns WHERE user_id=?", (user_id,)
        )
        return result.rowcount > 0
