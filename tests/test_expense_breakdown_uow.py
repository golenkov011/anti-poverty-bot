import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from sqlite_payment_capabilities import create_sqlite_transaction_manager


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "2026-12-23-plan-history-carryover-v6"
ITEMS = (("Продукты", 1200000), ("Транспорт", 350000))


class _SharedMemoryDatabase:
    def __init__(self, *, consent=True, blocked=False, subscription_expires_at=None):
        self.uri = f"file:expense-breakdown-{uuid.uuid4().hex}?mode=memory&cache=shared"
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
            CREATE TABLE expense_breakdowns (
                user_id INTEGER PRIMARY KEY, data_json TEXT NOT NULL,
                updated_at TEXT NOT NULL, expires_at TEXT NOT NULL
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
        return action(uow.expense_breakdowns)


def test_expense_breakdown_save_and_read_preserve_data_and_thirty_day_expiry():
    db = _SharedMemoryDatabase()
    saved = _run(db, lambda capability: capability.save_breakdown(
        user_id=7, items=ITEMS, privacy_version=PRIVACY_VERSION, now=NOW
    ))
    assert saved is True

    record = _run(db, lambda capability: capability.get_breakdown(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
    ))
    assert record.items == ITEMS
    assert record.updated_at == NOW
    assert record.expires_at == NOW + timedelta(days=30)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"consent": False},
        {"blocked": True},
        {"subscription_expires_at": (NOW - timedelta(seconds=1)).isoformat()},
    ],
)
def test_expense_breakdown_save_fails_closed_without_consent_or_paid_access(kwargs):
    db = _SharedMemoryDatabase(**kwargs)
    result = _run(db, lambda capability: capability.save_breakdown(
        user_id=7, items=ITEMS, privacy_version=PRIVACY_VERSION, now=NOW
    ))
    assert result is None
    assert db.anchor.execute("SELECT COUNT(*) FROM expense_breakdowns").fetchone()[0] == 0


def test_expense_breakdown_read_requires_consent_but_not_current_subscription():
    db = _SharedMemoryDatabase(
        subscription_expires_at=(NOW - timedelta(days=1)).isoformat()
    )
    db.anchor.execute(
        "INSERT INTO expense_breakdowns VALUES (7,?,?,?)",
        ('[{"category":"Продукты","amount_kopecks":1200000}]', NOW.isoformat(),
         (NOW + timedelta(days=1)).isoformat()),
    )
    db.anchor.commit()
    record = _run(db, lambda capability: capability.get_breakdown(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
    ))
    assert record.items == (("Продукты", 1200000),)


def test_expense_breakdown_read_denied_after_privacy_revoke():
    db = _SharedMemoryDatabase(blocked=True)
    db.anchor.execute(
        "INSERT INTO expense_breakdowns VALUES (7,?,?,?)",
        ('[{"category":"Продукты","amount_kopecks":1200000}]', NOW.isoformat(),
         (NOW + timedelta(days=1)).isoformat()),
    )
    db.anchor.commit()
    record = _run(db, lambda capability: capability.get_breakdown(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
    ))
    assert record is None


def test_expired_expense_breakdown_is_deleted_atomically_on_read():
    db = _SharedMemoryDatabase()
    db.anchor.execute(
        "INSERT INTO expense_breakdowns VALUES (7,?,?,?)",
        ('[{"category":"Продукты","amount_kopecks":1200000}]',
         (NOW - timedelta(days=31)).isoformat(), (NOW - timedelta(seconds=1)).isoformat()),
    )
    db.anchor.commit()
    record = _run(db, lambda capability: capability.get_breakdown(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
    ))
    assert record is None
    assert db.anchor.execute("SELECT COUNT(*) FROM expense_breakdowns").fetchone()[0] == 0


def test_expense_breakdown_delete_remains_available_without_consent_or_paid_access():
    db = _SharedMemoryDatabase(
        consent=False, blocked=True,
        subscription_expires_at=(NOW - timedelta(days=1)).isoformat(),
    )
    db.anchor.execute(
        "INSERT INTO expense_breakdowns VALUES (7,?,?,?)",
        ('[{"category":"Продукты","amount_kopecks":1200000}]', NOW.isoformat(),
         (NOW + timedelta(days=1)).isoformat()),
    )
    db.anchor.commit()
    deleted = _run(db, lambda capability: capability.delete_breakdown(user_id=7))
    assert deleted is True
    assert db.anchor.execute("SELECT COUNT(*) FROM expense_breakdowns").fetchone()[0] == 0


@pytest.mark.parametrize(
    "items",
    [
        (),
        (("", 100),),
        (("Продукты", -1),),
        (("Продукты", True),),
        (("Продукты", 1), (" продукты ", 2)),
        (("X" * 41, 100),),
    ],
)
def test_expense_breakdown_rejects_invalid_items(items):
    db = _SharedMemoryDatabase()
    with pytest.raises(ValueError):
        _run(db, lambda capability: capability.save_breakdown(
            user_id=7, items=items, privacy_version=PRIVACY_VERSION, now=NOW
        ))


def test_expense_breakdown_capability_requires_authorization_fence_first():
    db = _SharedMemoryDatabase()
    manager = create_sqlite_transaction_manager(db.connect)
    with manager.user_data_unit_of_work() as uow:
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.expense_breakdowns.get_breakdown(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
            )
