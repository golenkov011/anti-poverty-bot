import sqlite3

import pytest

import sqlite_payment_capabilities as sqlite_caps
from transaction_uow import TransactionPurpose


def _payment_capabilities(connection):
    connection.execute(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        INSERT INTO user_authorization_fences
            (user_id, authorization_version, dispatch_blocked, reason, updated_at)
        VALUES (1, 0, 1, NULL, '2026-12-24T00:00:00.000000Z')
        """
    )
    connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    return sqlite_caps.sqlite_capability_builder(
        connection, TransactionPurpose.PREPARE
    )


def test_payment_scope_lock_requires_an_active_transaction():
    connection = sqlite3.connect(":memory:")
    order = sqlite_caps._SQLiteLockOrder()
    payment = sqlite_caps.SQLitePaymentTransactionCapability(connection, order)

    with pytest.raises(RuntimeError, match="outside its owning transaction"):
        payment.lock_payment_scope(1)

    connection.close()


def test_payment_scope_lock_requires_authorization_fence_first():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)

    with pytest.raises(RuntimeError, match="authorization fence before payment scope"):
        capabilities.payment.lock_payment_scope(1)

    connection.rollback()
    connection.close()


def test_payment_scope_lock_requires_the_same_user_as_authorization_fence():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)
    capabilities.authorization_fence.lock_authorization_fence(1)

    with pytest.raises(RuntimeError, match="same user's authorization fence"):
        capabilities.payment.lock_payment_scope(2)

    connection.rollback()
    connection.close()


def test_repeated_payment_scope_lock_for_the_same_user_is_allowed():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)
    capabilities.authorization_fence.lock_authorization_fence(1)

    capabilities.payment.lock_payment_scope(1)
    capabilities.payment.lock_payment_scope(1)

    connection.rollback()
    connection.close()


def test_external_operation_repository_guard_requires_payment_scope_lock():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)

    with pytest.raises(RuntimeError, match="PaymentTransactionCapability must lock this user first"):
        capabilities.external_operations._require_payment_lock(1)

    connection.rollback()
    connection.close()


def test_begin_immediate_serializes_writers_and_rollback_releases_the_lock(tmp_path):
    database = tmp_path / "sqlite-writer-locks.db"
    setup = sqlite3.connect(database)
    setup.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
    setup.close()

    first = sqlite3.connect(database, timeout=0)
    second = sqlite3.connect(database, timeout=0)
    try:
        first.execute("BEGIN IMMEDIATE")

        with pytest.raises(sqlite3.OperationalError, match="locked"):
            second.execute("BEGIN IMMEDIATE")

        first.rollback()
        second.execute("BEGIN IMMEDIATE")
        assert second.in_transaction
        second.rollback()
    finally:
        first.close()
        second.close()
