import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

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


def _manager(connection):
    return DefaultTransactionManager(
        SQLiteTransactionSessionFactory(
            _connection_factory=connection.new_connection,
            _capability_builder=sqlite_capability_builder,
        )
    )


def _connection(*, privacy=True, ai_consent=True, blocked=False, active=True):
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
        CREATE TABLE ai_consents (user_id INTEGER PRIMARY KEY, consented_at TEXT NOT NULL);
        CREATE TABLE subscriptions (
            user_id INTEGER PRIMARY KEY, status TEXT NOT NULL, plan TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE ai_usage (
            user_id INTEGER NOT NULL, period TEXT NOT NULL, request_count INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_kopecks INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id,period)
        );
        CREATE TABLE ai_requests (
            request_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, period TEXT NOT NULL,
            reserve_kopecks INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            settled_at TEXT, input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0, actual_cost_kopecks INTEGER
        );
        """
    )
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now),
    )
    if privacy:
        connection.execute("INSERT INTO privacy_acceptances VALUES (7,?,?)", (now, PRIVACY_VERSION))
    if ai_consent:
        connection.execute("INSERT INTO ai_consents VALUES (7,?)", (now,))
    if active:
        connection.execute(
            "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
            ((NOW + timedelta(days=30)).isoformat(),),
        )
    connection.commit()
    return connection


def _reserve(uow, *, reserve=100, user_limit=10, global_limit=100, budget=10000):
    return uow.ai_consent.reserve_ai_request(
        user_id=7, privacy_version=PRIVACY_VERSION, now=NOW,
        user_limit=user_limit, global_limit=global_limit,
        reserve_kopecks=reserve, budget_kopecks=budget, period="2026-12",
    )


def test_ai_reservation_requires_current_ai_and_privacy_consents_and_paid_entitlement():
    for kwargs in (
        {"ai_consent": False}, {"privacy": False}, {"active": False}, {"blocked": True}
    ):
        connection = _connection(**kwargs)
        manager = _manager(connection)
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            request_id = _reserve(uow)
        assert request_id is None
        assert connection.execute("SELECT COUNT(*) FROM ai_requests").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM ai_usage").fetchone()[0] == 0
        connection.close()


def test_ai_reservation_and_usage_are_created_atomically_when_consent_is_active():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    assert isinstance(request_id, str) and request_id
    request = connection.execute(
        "SELECT user_id,period,reserve_kopecks,status FROM ai_requests WHERE request_id=?",
        (request_id,),
    ).fetchone()
    usage = connection.execute(
        "SELECT request_count,cost_kopecks FROM ai_usage WHERE user_id=7 AND period='2026-12'"
    ).fetchone()
    assert tuple(request) == (7, "2026-12", 100, "reserved")
    assert tuple(usage) == (1, 100)
    connection.close()


def test_ai_revocation_blocks_future_reservation_without_blocking_general_authorization_fence():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.ai_consent.revoke_ai_consent(user_id=7, now=NOW)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    assert request_id is None
    fence = connection.execute(
        "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence[0] == 0
    connection.close()


def test_explicit_ai_consent_can_be_recorded_only_with_current_privacy_consent():
    connection = _connection(ai_consent=False)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.ai_consent.set_ai_consent(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert manager
    assert connection.execute("SELECT COUNT(*) FROM ai_consents WHERE user_id=7").fetchone()[0] == 1
    connection.close()


def test_explicit_ai_consent_rejects_a_stale_privacy_version():
    connection = _connection(ai_consent=False)
    manager = _manager(connection)
    with pytest.raises(PermissionError, match="current privacy consent"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.ai_consent.set_ai_consent(
                user_id=7, privacy_version="privacy-v0", now=NOW
            )
    assert connection.execute("SELECT COUNT(*) FROM ai_consents WHERE user_id=7").fetchone()[0] == 0
    connection.close()


def test_dispatch_authorization_is_denied_after_ai_revoke():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.ai_consent.revoke_ai_consent(user_id=7, now=NOW)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.ai_consent.authorize_ai_dispatch(
            user_id=7, request_id=request_id, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert allowed is False
    connection.close()


@pytest.mark.parametrize(
    "kwargs",
    [{"user_limit": 0}, {"global_limit": 0}, {"reserve": 0}, {"budget": 99}],
)
def test_ai_reservation_fails_closed_when_quota_or_budget_is_unavailable(kwargs):
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow, **kwargs)
    assert request_id is None
    assert connection.execute("SELECT COUNT(*) FROM ai_requests").fetchone()[0] == 0
    connection.close()


def test_ai_capability_requires_the_same_user_fence_to_be_locked_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            _reserve(uow)
    connection.close()

def test_ai_dispatch_authorization_rejects_expired_paid_entitlement():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    connection.execute(
        "UPDATE subscriptions SET expires_at=? WHERE user_id=7",
        ((NOW - timedelta(seconds=1)).isoformat(),),
    )
    connection.commit()
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.ai_consent.authorize_ai_dispatch(
            user_id=7, request_id=request_id, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert allowed is False
    connection.close()


def test_ai_consent_cannot_be_restored_while_general_user_fence_is_blocked():
    connection = _connection(ai_consent=False, blocked=True)
    manager = _manager(connection)
    with pytest.raises(PermissionError):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.ai_consent.set_ai_consent(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
            )
    assert connection.execute("SELECT COUNT(*) FROM ai_consents WHERE user_id=7").fetchone()[0] == 0
    connection.close()

def _settle_request(connection, request_id):
    connection.execute(
        "UPDATE ai_requests SET status='settled',settled_at=? WHERE request_id=?",
        (NOW.isoformat(), request_id),
    )
    connection.commit()


def test_answer_delivery_is_allowed_only_for_settled_request_with_current_consents():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    _settle_request(connection, request_id)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.ai_consent.authorize_ai_answer_delivery(
            user_id=7, request_id=request_id, privacy_version=PRIVACY_VERSION
        )
    assert allowed is True
    connection.close()


def test_answer_delivery_is_denied_after_ai_consent_revocation():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    _settle_request(connection, request_id)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.ai_consent.revoke_ai_consent(user_id=7, now=NOW)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.ai_consent.authorize_ai_answer_delivery(
            user_id=7, request_id=request_id, privacy_version=PRIVACY_VERSION
        )
    assert allowed is False
    connection.close()


def test_answer_delivery_is_denied_after_privacy_revocation_and_general_fence_block():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    _settle_request(connection, request_id)
    connection.execute("DELETE FROM privacy_acceptances WHERE user_id=7")
    connection.execute(
        "UPDATE user_authorization_fences SET dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=7"
    )
    connection.commit()
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.ai_consent.authorize_ai_answer_delivery(
            user_id=7, request_id=request_id, privacy_version=PRIVACY_VERSION
        )
    assert allowed is False
    connection.close()


def test_answer_delivery_is_denied_while_ai_request_is_not_settled():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        request_id = _reserve(uow)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.ai_consent.authorize_ai_answer_delivery(
            user_id=7, request_id=request_id, privacy_version=PRIVACY_VERSION
        )
    assert allowed is False
    connection.close()
