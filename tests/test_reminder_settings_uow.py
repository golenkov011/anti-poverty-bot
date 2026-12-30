import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from sqlite_payment_capabilities import create_sqlite_transaction_manager


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "2026-12-23-plan-history-carryover-v6"


class _SharedMemoryDatabase:
    def __init__(self, *, consent=True, blocked=False, subscription_expires_at=None):
        self.uri = f"file:reminder-settings-{uuid.uuid4().hex}?mode=memory&cache=shared"
        self.anchor = sqlite3.connect(self.uri, uri=True)
        self.anchor.row_factory = sqlite3.Row
        self.anchor.executescript(
            """
            CREATE TABLE user_authorization_fences (
                user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
                dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
            );
            CREATE TABLE privacy_acceptances (
                user_id INTEGER PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL
            );
            CREATE TABLE subscriptions (
                user_id INTEGER PRIMARY KEY, status TEXT NOT NULL, plan TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE user_reminders (
                user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, next_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, interval_hours INTEGER NOT NULL,
                timezone_name TEXT NOT NULL, daily_time TEXT NOT NULL,
                schedule_revision INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE action_tasks (
                task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, status TEXT NOT NULL
            );
            CREATE TABLE task_reminders (
                task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
                next_at TEXT NOT NULL, last_sent_at TEXT,
                schedule_revision INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        now = NOW.isoformat()
        self.anchor.execute(
            "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
            (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now),
        )
        if consent:
            self.anchor.execute(
                "INSERT INTO privacy_acceptances VALUES (7,?,?)",
                (now, PRIVACY_VERSION),
            )
        expiry = subscription_expires_at or (NOW + timedelta(days=30)).isoformat()
        self.anchor.execute(
            "INSERT INTO subscriptions VALUES (7,'active','premium',?)", (expiry,)
        )
        self.anchor.commit()

    def connect(self):
        connection = sqlite3.connect(self.uri, uri=True)
        connection.row_factory = sqlite3.Row
        return connection


def _run(db, action):
    manager = create_sqlite_transaction_manager(db.connect)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        return action(uow.reminder_settings)


def test_reminder_settings_read_returns_existing_values_and_safe_defaults():
    db = _SharedMemoryDatabase()
    db.anchor.execute(
        "INSERT INTO user_reminders VALUES (7,1,?,?,?,?,?,1)",
        ((NOW + timedelta(hours=24)).isoformat(), NOW.isoformat(), 48, "Europe/Riga", "08:30"),
    )
    db.anchor.commit()
    settings = _run(db, lambda capability: capability.get_settings(
        user_id=7, privacy_version=PRIVACY_VERSION
    ))
    assert (settings.interval_hours, settings.timezone_name, settings.daily_time, settings.enabled) == (
        48, "Europe/Riga", "08:30", True
    )

    empty = _SharedMemoryDatabase()
    defaults = _run(empty, lambda capability: capability.get_settings(
        user_id=7, privacy_version=PRIVACY_VERSION
    ))
    assert (defaults.interval_hours, defaults.timezone_name, defaults.daily_time, defaults.enabled) == (
        24, "UTC", "09:00", False
    )


@pytest.mark.parametrize("kwargs", [{"consent": False}, {"blocked": True}])
def test_reminder_settings_read_fails_closed_without_current_consent(kwargs):
    db = _SharedMemoryDatabase(**kwargs)
    result = _run(db, lambda capability: capability.get_settings(
        user_id=7, privacy_version=PRIVACY_VERSION
    ))
    assert result is None


def test_reminder_schedule_update_requires_active_unexpired_subscription():
    expired = _SharedMemoryDatabase(
        subscription_expires_at=(NOW - timedelta(seconds=1)).isoformat()
    )
    result = _run(expired, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, interval_hours=72
    ))
    assert result is None
    assert expired.anchor.execute("SELECT COUNT(*) FROM user_reminders").fetchone()[0] == 0


def test_reminder_interval_update_preserves_enabled_state_and_retimes_sent_task_reminders():
    db = _SharedMemoryDatabase()
    db.anchor.execute(
        "INSERT INTO user_reminders VALUES (7,1,?,?,?,?,?,1)",
        ((NOW + timedelta(hours=24)).isoformat(), NOW.isoformat(), 24, "Europe/Riga", "09:00"),
    )
    last_sent = NOW - timedelta(hours=3)
    db.anchor.execute(
        "INSERT INTO action_tasks VALUES ('task-1',7,'open')"
    )
    db.anchor.execute(
        "INSERT INTO task_reminders VALUES ('task-1',7,1,?,?,1)",
        ((NOW + timedelta(hours=24)).isoformat(), last_sent.isoformat()),
    )
    db.anchor.commit()

    result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, interval_hours=48
    ))
    assert result.interval_hours == 48
    assert result.enabled is True
    task_next = datetime.fromisoformat(
        db.anchor.execute("SELECT next_at FROM task_reminders WHERE task_id='task-1'").fetchone()[0]
    )
    assert task_next == last_sent + timedelta(hours=48)
    assert db.anchor.execute(
        "SELECT schedule_revision FROM user_reminders WHERE user_id=7"
    ).fetchone()[0] == 2
    assert db.anchor.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id='task-1'"
    ).fetchone()[0] == 2


def test_reminder_disable_remains_available_after_consent_and_subscription_expiry():
    db = _SharedMemoryDatabase(
        consent=False, blocked=True,
        subscription_expires_at=(NOW - timedelta(days=1)).isoformat(),
    )
    db.anchor.execute(
        "INSERT INTO user_reminders VALUES (7,1,?,?,?,?,?,1)",
        ((NOW + timedelta(hours=24)).isoformat(), NOW.isoformat(), 24, "UTC", "09:00"),
    )
    db.anchor.commit()
    result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, enabled=False
    ))
    assert result.enabled is False
    assert db.anchor.execute("SELECT enabled FROM user_reminders WHERE user_id=7").fetchone()[0] == 0
    assert db.anchor.execute(
        "SELECT schedule_revision FROM user_reminders WHERE user_id=7"
    ).fetchone()[0] == 2


def test_reminder_enable_requires_paid_access_and_does_not_create_row_when_denied():
    db = _SharedMemoryDatabase(consent=False)
    result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, enabled=True
    ))
    assert result is None
    assert db.anchor.execute("SELECT COUNT(*) FROM user_reminders").fetchone()[0] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"interval_hours": 12},
        {"timezone_name": "Not/A_Real_Zone"},
        {"daily_time": "25:61"},
    ],
)
def test_reminder_settings_reject_invalid_schedule_values(kwargs):
    db = _SharedMemoryDatabase()
    with pytest.raises(ValueError):
        _run(db, lambda capability: capability.update_settings(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, **kwargs
        ))


def test_reminder_settings_capability_requires_authorization_fence_first():
    db = _SharedMemoryDatabase()
    manager = create_sqlite_transaction_manager(db.connect)
    with manager.user_data_unit_of_work() as uow:
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.reminder_settings.get_settings(
                user_id=7, privacy_version=PRIVACY_VERSION
            )



def test_reminder_enable_persists_default_schedule_only_with_paid_access():
    db = _SharedMemoryDatabase()
    result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, enabled=True
    ))
    assert result.enabled is True
    assert (result.interval_hours, result.timezone_name, result.daily_time) == (24, "UTC", "09:00")
    row = db.anchor.execute(
        "SELECT enabled,next_at,schedule_revision FROM user_reminders WHERE user_id=7"
    ).fetchone()
    assert row[0] == 1
    assert datetime.fromisoformat(row[1]) > NOW
    assert row[2] == 1


def test_reminder_timezone_and_daily_time_update_keep_enabled_state():
    db = _SharedMemoryDatabase()
    db.anchor.execute(
        "INSERT INTO user_reminders VALUES (7,1,?,?,?,?,?,1)",
        ((NOW + timedelta(days=1)).isoformat(), NOW.isoformat(), 48, "UTC", "09:00"),
    )
    db.anchor.commit()
    timezone_result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, timezone_name="Europe/Riga"
    ))
    assert timezone_result.timezone_name == "Europe/Riga"
    assert timezone_result.enabled is True
    assert db.anchor.execute(
        "SELECT schedule_revision FROM user_reminders WHERE user_id=7"
    ).fetchone()[0] == 2

    time_result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, daily_time="08:30"
    ))
    assert time_result.daily_time == "08:30"
    assert time_result.enabled is True
    assert db.anchor.execute(
        "SELECT schedule_revision FROM user_reminders WHERE user_id=7"
    ).fetchone()[0] == 3
    next_at = datetime.fromisoformat(
        db.anchor.execute("SELECT next_at FROM user_reminders WHERE user_id=7").fetchone()[0]
    )
    assert next_at.tzinfo is not None


def test_reminder_settings_reject_multiple_simultaneous_updates():
    db = _SharedMemoryDatabase()
    with pytest.raises(ValueError, match="exactly one"):
        _run(db, lambda capability: capability.update_settings(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW,
            enabled=True, interval_hours=48,
        ))


def test_reminder_noop_schedule_update_does_not_increment_revision():
    db = _SharedMemoryDatabase()
    next_at = (NOW + timedelta(days=1)).replace(hour=9, minute=0).isoformat()
    db.anchor.execute(
        "INSERT INTO user_reminders VALUES (7,1,?,?,?,?,?,1)",
        (next_at, NOW.isoformat(), 24, "UTC", "09:00"),
    )
    db.anchor.commit()

    result = _run(db, lambda capability: capability.update_settings(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, daily_time="09:00"
    ))

    assert result.daily_time == "09:00"
    assert db.anchor.execute(
        "SELECT schedule_revision FROM user_reminders WHERE user_id=7"
    ).fetchone()[0] == 1
