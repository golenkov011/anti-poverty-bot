import sqlite3

import pytest

from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager
from transaction_uow import TransactionPurpose, UserDataCapabilitySet, UserPrivacyAcceptance
from user_authorization_fence import AuthorizationFenceConflict


def _connection_with_lifecycle_rows(*, with_acceptance=True):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (
            user_id INTEGER PRIMARY KEY,
            accepted_at TEXT NOT NULL,
            version TEXT NOT NULL
        );
        INSERT INTO user_authorization_fences
            (user_id, authorization_version, dispatch_blocked, reason, updated_at)
        VALUES (7, 1, 0, NULL, '2026-12-28T00:00:00Z');
        """
    )
    if with_acceptance:
        connection.execute(
            "INSERT INTO privacy_acceptances (user_id, accepted_at, version) "
            "VALUES (7, '2026-12-28T00:00:00Z', 'privacy-v1')"
        )
    connection.commit()
    return connection


def _manager(connection):
    return DefaultTransactionManager(
        SQLiteTransactionSessionFactory(
            _connection_factory=lambda: connection,
            _capability_builder=sqlite_capability_builder,
        )
    )


def test_user_data_uow_is_a_write_purpose_with_its_own_exact_capability_set():
    connection = _connection_with_lifecycle_rows()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        assert uow.purpose is TransactionPurpose.USER_DATA
        assert uow.authorization_fence is not None
        assert uow.privacy_consent is not None
        assert not hasattr(uow, "payment")
        assert not hasattr(uow, "external_operations")
        assert connection.in_transaction

    connection.close()


def test_user_data_consent_read_requires_the_same_user_fence_first():
    connection = _connection_with_lifecycle_rows()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.privacy_consent.get_privacy_acceptance(user_id=7)
        uow.authorization_fence.lock_authorization_fence(7)
        acceptance = uow.privacy_consent.get_privacy_acceptance(user_id=7)

        assert acceptance.user_id == 7
        assert acceptance.version == "privacy-v1"
        assert acceptance.accepted_at.isoformat() == "2026-12-28T00:00:00+00:00"

    connection.close()


def test_user_data_consent_read_is_user_scoped_and_missing_row_is_none():
    connection = _connection_with_lifecycle_rows(with_acceptance=False)
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.privacy_consent.get_privacy_acceptance(user_id=8)
        assert uow.privacy_consent.get_privacy_acceptance(user_id=7) is None

    connection.close()


def test_user_data_uow_rolls_back_on_body_failure():
    connection = _connection_with_lifecycle_rows()
    manager = _manager(connection)

    with pytest.raises(ArithmeticError, match="abort lifecycle transaction"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            raise ArithmeticError("abort lifecycle transaction")

    connection.close()


def test_user_data_session_route_is_one_shot_and_rejects_read_only():
    connection = _connection_with_lifecycle_rows()
    factory = SQLiteTransactionSessionFactory(
        _connection_factory=lambda: connection,
        _capability_builder=sqlite_capability_builder,
    )
    session = factory()
    session.begin(read_only=True)
    with pytest.raises(RuntimeError, match="write transaction"):
        session.user_data_capabilities()
    session.rollback()
    session.close()
    connection.close()


def test_user_data_capability_builder_returns_a_narrow_capability_set():
    connection = _connection_with_lifecycle_rows()
    connection.execute("BEGIN IMMEDIATE")
    capabilities = sqlite_capability_builder(connection, TransactionPurpose.USER_DATA)
    assert isinstance(capabilities, UserDataCapabilitySet)
    assert not hasattr(capabilities, "payment")
    assert not hasattr(capabilities, "external_operations")
    connection.rollback()
    connection.close()

def test_user_data_uow_fails_closed_when_authorization_fence_is_missing():
    connection = _connection_with_lifecycle_rows()
    connection.execute("DELETE FROM user_authorization_fences WHERE user_id=7")
    connection.commit()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        with pytest.raises(AuthorizationFenceConflict, match="missing"):
            uow.authorization_fence.lock_authorization_fence(7)

    connection.close()


def test_privacy_acceptance_record_rejects_naive_timestamps():
    from datetime import datetime

    with pytest.raises(ValueError, match="timezone-aware"):
        UserPrivacyAcceptance(
            user_id=7,
            accepted_at=datetime(2026, 12, 28),
            version="privacy-v1",
        )

def test_user_data_session_route_builds_capabilities_only_once():
    connection = _connection_with_lifecycle_rows()
    factory = SQLiteTransactionSessionFactory(
        _connection_factory=lambda: connection,
        _capability_builder=sqlite_capability_builder,
    )
    session = factory()
    session.begin(read_only=False)

    assert isinstance(session.user_data_capabilities(), UserDataCapabilitySet)
    with pytest.raises(RuntimeError, match="already built"):
        session.user_data_capabilities()

    session.rollback()
    session.close()
