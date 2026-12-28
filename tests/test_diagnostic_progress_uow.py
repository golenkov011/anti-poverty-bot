import sqlite3
import uuid
from datetime import datetime, timezone

import pytest

from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "privacy-v1"


class _SharedMemoryDatabase:
    """Keep an anchor alive while each transaction receives a fresh SQLite connection."""

    def __init__(self):
        self._uri = f"file:test-db-{uuid.uuid4().hex}?mode=memory&cache=shared"
        self._anchor = sqlite3.connect(self._uri, uri=True)
        self._anchor.row_factory = sqlite3.Row

    def new_connection(self):
        connection = sqlite3.connect(self._uri, uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def __getattr__(self, name):
        return getattr(self._anchor, name)


def _connection(*, consent=True, blocked=False):
    connection = _SharedMemoryDatabase()
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (
            user_id INTEGER PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL
        );
        CREATE TABLE diagnostic_progress (
            user_id INTEGER PRIMARY KEY, answers_json TEXT NOT NULL, current_step TEXT NOT NULL
        );
        CREATE TABLE financial_snapshots (
            snapshot_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, recorded_at TEXT NOT NULL,
            income_kopecks INTEGER NOT NULL, balance_kopecks INTEGER NOT NULL,
            debt_ratio TEXT, reserve_months TEXT, risk_level TEXT NOT NULL
        );
        """
    )
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now),
    )
    if consent:
        connection.execute("INSERT INTO privacy_acceptances VALUES (7,?,?)", (now, PRIVACY_VERSION))
    connection.commit()
    return connection


def _manager(connection):
    return DefaultTransactionManager(
        SQLiteTransactionSessionFactory(
            _connection_factory=connection.new_connection,
            _capability_builder=sqlite_capability_builder,
        )
    )


def test_diagnostic_progress_save_and_read_use_one_consent_bound_capability():
    connection = _connection()
    manager = _manager(connection)
    payload = '{"user_id":7,"income_kopecks":5000000,"current_step":"essential"}'
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.diagnostic_progress.save_progress_record(
            user_id=7, answers_json=payload, current_step="essential",
            privacy_version=PRIVACY_VERSION,
        )
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        record = uow.diagnostic_progress.get_progress_record(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert record is not None
    assert (record.user_id, record.answers_json, record.current_step) == (
        7, payload, "essential"
    )
    connection.close()


@pytest.mark.parametrize(
    "kwargs",
    [{"consent": False}, {"blocked": True}],
)
def test_diagnostic_progress_save_fails_closed_without_current_consent(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        saved = uow.diagnostic_progress.save_progress_record(
            user_id=7, answers_json='{"user_id":7,"current_step":"essential"}', current_step="essential",
            privacy_version=PRIVACY_VERSION,
        )
    assert saved is False
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 0
    connection.close()


def test_diagnostic_progress_read_fails_closed_after_consent_version_changes():
    connection = _connection()
    connection.execute(
        "INSERT INTO diagnostic_progress VALUES (7,'{}','essential')"
    )
    connection.execute(
        "UPDATE privacy_acceptances SET version='privacy-v2' WHERE user_id=7"
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        record = uow.diagnostic_progress.get_progress_record(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert record is None
    connection.close()


def test_diagnostic_progress_delete_is_allowed_after_consent_revoke():
    connection = _connection(blocked=True, consent=False)
    connection.execute("INSERT INTO diagnostic_progress VALUES (7,'{}','essential')")
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        deleted = uow.diagnostic_progress.delete_progress_record(user_id=7)
    assert deleted is True
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 0
    connection.close()


def test_diagnostic_progress_capability_requires_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.diagnostic_progress.get_progress_record(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
    connection.close()


def test_financial_history_reads_bounded_newest_first_under_current_consent():
    connection = _connection()
    connection.executemany(
        "INSERT INTO financial_snapshots VALUES (?,?,?,?,?,?,?,?)",
        [
            ("old", 7, "2026-12-01T00:00:00+00:00", 100, 10, "0.1", "1.0", "low"),
            ("new", 7, "2026-12-02T00:00:00+00:00", 200, 20, "0.2", "2.0", "medium"),
            ("other", 8, "2026-12-03T00:00:00+00:00", 300, 30, "0.3", "3.0", "high"),
        ],
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        rows = uow.financial_history.get_snapshots(
            user_id=7, privacy_version=PRIVACY_VERSION, limit=1
        )
    assert rows is not None
    assert len(rows) == 1
    assert rows[0].recorded_at == "2026-12-02T00:00:00+00:00"
    assert rows[0].balance_kopecks == 20
    connection.close()


@pytest.mark.parametrize(
    "kwargs", [{"consent": False}, {"blocked": True}]
)
def test_financial_history_fails_closed_without_current_consent(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        rows = uow.financial_history.get_snapshots(
            user_id=7, privacy_version=PRIVACY_VERSION, limit=12
        )
    assert rows is None
    connection.close()


def test_financial_history_requires_fence_and_bounded_limit():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.financial_history.get_snapshots(
                user_id=7, privacy_version=PRIVACY_VERSION, limit=12
            )
    with pytest.raises(ValueError, match="limit"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.financial_history.get_snapshots(
                user_id=7, privacy_version=PRIVACY_VERSION, limit=13
            )
    connection.close()
