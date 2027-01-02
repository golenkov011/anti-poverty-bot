"""SQLite reminder preference capability, fenced by the user's authorization state."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlite_transaction_lock_order import SQLiteTransactionLockOrder
from user_data_preference_contracts import ReminderSettingsSnapshot


class SQLiteUserDataReminderSettingsCapability:
    """Read and update reminder preferences under the same user's authorization fence."""

    _DEFAULT_INTERVAL_HOURS = 24
    _DEFAULT_TIMEZONE = "UTC"
    _DEFAULT_DAILY_TIME = "09:00"
    _ALLOWED_INTERVALS = frozenset({24, 48, 72, 168})

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_user_transaction(self, user_id: int) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("reminder settings capability requires its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for reminder settings")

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

    def _has_paid_access(self, *, user_id: int, privacy_version: str, now: datetime) -> bool:
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not self._has_current_consent(user_id, privacy_version):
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
        return expires_at > now.astimezone(timezone.utc)

    @staticmethod
    def _next_daily_reminder_at(
        now: datetime, interval_hours: int, timezone_name: str, daily_time: str
    ) -> datetime:
        try:
            zone = ZoneInfo(timezone_name)
            target_time = time.fromisoformat(daily_time)
        except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
            raise ValueError("Invalid reminder timezone or local time") from exc
        local_now = now.astimezone(zone)
        candidate = datetime.combine(local_now.date(), target_time, tzinfo=zone)
        if candidate <= local_now:
            candidate = datetime.combine(
                local_now.date() + timedelta(days=interval_hours // 24),
                target_time,
                tzinfo=zone,
            )
        normalized = candidate.astimezone(timezone.utc).astimezone(zone)
        if normalized.replace(tzinfo=None) != candidate.replace(tzinfo=None):
            candidate = normalized
        return candidate.astimezone(timezone.utc)

    def _read_settings(self, user_id: int) -> ReminderSettingsSnapshot:
        row = self._connection.execute(
            "SELECT interval_hours,timezone_name,daily_time,enabled "
            "FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row is None:
            return ReminderSettingsSnapshot(
                interval_hours=self._DEFAULT_INTERVAL_HOURS,
                timezone_name=self._DEFAULT_TIMEZONE,
                daily_time=self._DEFAULT_DAILY_TIME,
                enabled=False,
            )
        return ReminderSettingsSnapshot(
            interval_hours=int(row[0]),
            timezone_name=str(row[1]),
            daily_time=str(row[2]),
            enabled=bool(row[3]),
        )

    def get_settings(
        self, *, user_id: int, privacy_version: str
    ) -> ReminderSettingsSnapshot | None:
        self._require_user_transaction(user_id)
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not self._has_current_consent(user_id, privacy_version):
            return None
        return self._read_settings(user_id)

    def update_settings(
        self, *, user_id: int, privacy_version: str, now: datetime,
        enabled: bool | None = None, interval_hours: int | None = None,
        timezone_name: str | None = None, daily_time: str | None = None,
    ) -> ReminderSettingsSnapshot | None:
        self._require_user_transaction(user_id)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        supplied = sum(value is not None for value in (enabled, interval_hours, timezone_name, daily_time))
        if supplied != 1:
            raise ValueError("exactly one reminder setting must be updated")

        now_utc = now.astimezone(timezone.utc)
        now_text = now_utc.isoformat()
        if enabled is not None:
            if type(enabled) is not bool:
                raise ValueError("enabled must be bool")
            if not enabled:
                # Opt-out must remain available after entitlement expiry or privacy revoke.
                self._connection.execute(
                    "UPDATE user_reminders SET enabled=0,updated_at=?,"
                    "schedule_revision=schedule_revision+1 "
                    "WHERE user_id=? AND enabled<>0",
                    (now_text, user_id),
                )
                if self._has_current_consent(user_id, privacy_version):
                    return self._read_settings(user_id)
                return ReminderSettingsSnapshot(
                    interval_hours=self._DEFAULT_INTERVAL_HOURS,
                    timezone_name=self._DEFAULT_TIMEZONE,
                    daily_time=self._DEFAULT_DAILY_TIME,
                    enabled=False,
                )
            if not self._has_paid_access(user_id=user_id, privacy_version=privacy_version, now=now):
                return None
            current = self._read_settings(user_id)
            next_at = self._next_daily_reminder_at(
                now, current.interval_hours, current.timezone_name, current.daily_time
            )
            self._connection.execute(
                "INSERT INTO user_reminders "
                "(user_id,enabled,next_at,updated_at,interval_hours,timezone_name,daily_time,schedule_revision) "
                "VALUES (?,?,?,?,?,?,?,1) ON CONFLICT(user_id) DO UPDATE SET "
                "schedule_revision=user_reminders.schedule_revision+CASE "
                "WHEN user_reminders.enabled<>1 OR user_reminders.next_at<>excluded.next_at "
                "THEN 1 ELSE 0 END,"
                "enabled=1,next_at=excluded.next_at,updated_at=excluded.updated_at",
                (
                    user_id, 1, next_at.isoformat(), now_text, current.interval_hours,
                    current.timezone_name, current.daily_time,
                ),
            )
            return self._read_settings(user_id)

        if not self._has_paid_access(user_id=user_id, privacy_version=privacy_version, now=now):
            return None

        current = self._read_settings(user_id)
        next_interval = current.interval_hours
        next_timezone = current.timezone_name
        next_daily_time = current.daily_time
        changed_interval = False

        if interval_hours is not None:
            if type(interval_hours) is not int or interval_hours not in self._ALLOWED_INTERVALS:
                raise ValueError("Reminder interval must be 24, 48, 72 or 168 hours")
            next_interval = interval_hours
            changed_interval = True
        elif timezone_name is not None:
            if not isinstance(timezone_name, str) or not timezone_name.strip():
                raise ValueError("Reminder timezone is required")
            next_timezone = timezone_name.strip()
            try:
                ZoneInfo(next_timezone)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("Unknown IANA timezone") from exc
        elif daily_time is not None:
            if not isinstance(daily_time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", daily_time):
                raise ValueError("Reminder time must use HH:MM")
            parsed_time = time.fromisoformat(daily_time)
            if parsed_time.second or parsed_time.microsecond or parsed_time.tzinfo is not None:
                raise ValueError("Reminder time must use HH:MM without a timezone offset")
            next_daily_time = parsed_time.strftime("%H:%M")

        next_at = (
            self._next_daily_reminder_at(now, next_interval, next_timezone, next_daily_time)
            if current.enabled else now_utc + timedelta(hours=next_interval)
        )
        self._connection.execute(
            "INSERT INTO user_reminders "
            "(user_id,enabled,next_at,updated_at,interval_hours,timezone_name,daily_time,schedule_revision) "
            "VALUES (?,?,?,?,?,?,?,1) ON CONFLICT(user_id) DO UPDATE SET "
            "schedule_revision=user_reminders.schedule_revision+CASE "
            "WHEN user_reminders.interval_hours<>excluded.interval_hours "
            "OR user_reminders.timezone_name<>excluded.timezone_name "
            "OR user_reminders.daily_time<>excluded.daily_time "
            "OR (user_reminders.enabled=1 AND user_reminders.next_at<>excluded.next_at) "
            "THEN 1 ELSE 0 END,"
            "interval_hours=excluded.interval_hours,timezone_name=excluded.timezone_name,"
            "daily_time=excluded.daily_time,next_at=excluded.next_at,updated_at=excluded.updated_at",
            (
                user_id, int(current.enabled), next_at.isoformat(), now_text,
                next_interval, next_timezone, next_daily_time,
            ),
        )

        if changed_interval:
            sent = self._connection.execute(
                "SELECT tr.task_id,tr.last_sent_at FROM task_reminders tr "
                "JOIN action_tasks at ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
                "WHERE tr.user_id=? AND tr.enabled=1 AND tr.last_sent_at IS NOT NULL "
                "AND at.status='open'",
                (user_id,),
            ).fetchall()
            for reminder in sent:
                last_sent = datetime.fromisoformat(str(reminder[1]).replace("Z", "+00:00"))
                if last_sent.tzinfo is None:
                    last_sent = last_sent.replace(tzinfo=timezone.utc)
                self._connection.execute(
                    "UPDATE task_reminders SET next_at=?,"
                    "schedule_revision=schedule_revision+CASE WHEN next_at<>? THEN 1 ELSE 0 END "
                    "WHERE task_id=? AND user_id=? AND enabled=1",
                    (
                        (last_sent.astimezone(timezone.utc) + timedelta(hours=next_interval)).isoformat(),
                        (last_sent.astimezone(timezone.utc) + timedelta(hours=next_interval)).isoformat(),
                        reminder[0], user_id,
                    ),
                )
        return self._read_settings(user_id)
