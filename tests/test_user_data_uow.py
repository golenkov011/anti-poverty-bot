import sqlite3
import uuid
from datetime import datetime, timezone

import pytest

import commercial_storage
from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager

from transaction_uow import (
    AccountCloseCancellationOutcome,
    AccountCloseCancellationReceipt,
    TransactionPurpose,
    UserDataCapabilitySet,
    UserDataLifecycleCapability,
    UserPrivacyAcceptance,
)
from user_authorization_fence import (
    AuthorizationFenceConflict,
    AuthorizationFenceReason,
    AuthorizationFenceTransition,
)


class _SharedMemoryDatabase:
    """Keep an anchor alive while each transaction receives a fresh SQLite connection."""

    def __init__(self):
        self._uri = f"file:user-data-test-{uuid.uuid4().hex}?mode=memory&cache=shared"
        self._anchor = sqlite3.connect(self._uri, uri=True)
        self._anchor.row_factory = sqlite3.Row

    def new_connection(self):
        connection = sqlite3.connect(self._uri, uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def __getattr__(self, name):
        return getattr(self._anchor, name)


def _connection_with_lifecycle_rows(*, with_acceptance=True, db_path=None):
    connection = (
        sqlite3.connect(str(db_path)) if db_path is not None
        else _SharedMemoryDatabase()
    )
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
        CREATE TABLE user_answers (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE diagnostic_progress (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE financial_snapshots (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE plan_diagnostic_links (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE task_reminders (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE task_schedule_events (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE action_tasks (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE action_plan_revisions (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE user_reminders (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE ai_consents (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE ai_usage (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE ai_requests (request_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, payload TEXT);
        CREATE TABLE ai_request_reconciliation_confirmations (request_id TEXT PRIMARY KEY, payload TEXT);
        CREATE TABLE expense_breakdowns (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE payment_intents (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE payment_recovery_confirmations (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE terms_acceptances (user_id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE payments (user_id INTEGER NOT NULL, charge_id TEXT PRIMARY KEY);
        CREATE TABLE subscriptions (user_id INTEGER PRIMARY KEY, status TEXT NOT NULL, telegram_charge_id TEXT NOT NULL, auto_renew INTEGER NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE telegram_subscription_chains (user_id INTEGER NOT NULL, initial_charge_id TEXT NOT NULL, auto_renew TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'active');
        CREATE TABLE external_operations (user_id INTEGER NOT NULL, operation_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'succeeded');
        CREATE TABLE reminder_deliveries (
            occurrence_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
            external_operation_id TEXT UNIQUE,
            FOREIGN KEY(external_operation_id) REFERENCES external_operations(operation_id)
        );
        INSERT INTO user_authorization_fences
            (user_id, authorization_version, dispatch_blocked, reason, updated_at)
        VALUES (7, 1, 0, 'authorized_restore', '2026-12-28T00:00:00Z');
        INSERT INTO subscriptions (user_id,status,telegram_charge_id,auto_renew,updated_at)
        VALUES (7,'active','charge-7',1,'2026-12-28T00:00:00Z');
        INSERT INTO payments (user_id,charge_id) VALUES (7,'charge-7');
        INSERT INTO external_operations (user_id,operation_id) VALUES (7,'operation-7');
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
            _connection_factory=connection.new_connection,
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
        assert isinstance(uow.lifecycle, UserDataLifecycleCapability)
        assert not hasattr(uow, "payment")
        assert not hasattr(uow, "external_operations")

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


def test_user_data_uow_propagates_body_failure():
    connection = _connection_with_lifecycle_rows()
    manager = _manager(connection)

    with pytest.raises(ArithmeticError, match="abort lifecycle transaction"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            raise ArithmeticError("abort lifecycle transaction")

    connection.close()


def test_user_data_session_route_rejects_read_only():
    connection = _connection_with_lifecycle_rows()
    factory = SQLiteTransactionSessionFactory(
        _connection_factory=connection.new_connection,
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
    capabilities = sqlite_capability_builder(connection._anchor, TransactionPurpose.USER_DATA)
    assert isinstance(capabilities, UserDataCapabilitySet)
    assert isinstance(capabilities.lifecycle, UserDataLifecycleCapability)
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
        _connection_factory=connection.new_connection,
        _capability_builder=sqlite_capability_builder,
    )
    session = factory()
    session.begin(read_only=False)

    assert isinstance(session.user_data_capabilities(), UserDataCapabilitySet)
    with pytest.raises(RuntimeError, match="already built"):
        session.user_data_capabilities()

    session.rollback()
    session.close()




def _manager_for_path(db_path):
    return DefaultTransactionManager(
        SQLiteTransactionSessionFactory(
            _connection_factory=lambda: sqlite3.connect(db_path),
            _capability_builder=sqlite_capability_builder,
        )
    )


def _seed_user_product_data(connection):
    tables = (
        "user_answers", "diagnostic_progress", "financial_snapshots",
        "plan_diagnostic_links", "task_reminders", "task_schedule_events",
        "action_tasks", "action_plan_revisions", "user_reminders", "ai_consents",
        "ai_usage", "expense_breakdowns", "payment_intents",
        "payment_recovery_confirmations", "terms_acceptances",
    )
    for table in tables:
        connection.execute(f"INSERT INTO {table} (user_id,payload) VALUES (7,'private')")
    connection.execute(
        "INSERT INTO ai_requests (request_id,user_id,payload) VALUES ('request-7',7,'private')"
    )
    connection.execute(
        "INSERT INTO ai_request_reconciliation_confirmations (request_id,payload) "
        "VALUES ('request-7','private')"
    )
    connection.execute(
        "INSERT INTO reminder_deliveries (occurrence_id,user_id,external_operation_id) "
        "VALUES ('occurrence-7',7,'operation-7')"
    )
    connection.commit()


def _blocked_transition(reason):
    return AuthorizationFenceTransition(
        user_id=7,
        expected_version=1,
        reason=reason,
        dispatch_blocked=True,
        updated_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
    )


def test_privacy_revoke_atomically_blocks_fence_and_deletes_product_data_but_retains_payment_evidence(tmp_path):
    db_path = str(tmp_path / "privacy-revoke.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.lifecycle.revoke_privacy_consent(transition=_blocked_transition(
            AuthorizationFenceReason.PRIVACY_REVOKE
        ))

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (2, 1, "privacy_revoke")
    assert observer.execute("SELECT COUNT(*) FROM privacy_acceptances WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM ai_requests WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM ai_request_reconciliation_confirmations").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM reminder_deliveries WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM payments WHERE user_id=7").fetchone()[0] == 1
    assert observer.execute("SELECT COUNT(*) FROM external_operations WHERE user_id=7").fetchone()[0] == 1
    subscription = observer.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=7"
    ).fetchone()
    assert subscription == ("active", 1)
    observer.close()


def test_account_close_atomically_blocks_fence_deletes_product_data_and_retains_financial_ledger(tmp_path):
    db_path = str(tmp_path / "account-close.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute("UPDATE subscriptions SET auto_renew=0 WHERE user_id=7")
    setup.execute(
        "INSERT INTO telegram_subscription_chains (user_id,initial_charge_id,auto_renew) "
        "VALUES (7,'charge-7','disabled')"
    )
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.lifecycle.close_account(
            transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
            cancellation=AccountCloseCancellationReceipt(
                user_id=7,
                outcome=AccountCloseCancellationOutcome.SUCCEEDED,
                verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                initial_charge_id="charge-7",
            ),
            now=datetime(2026, 12, 28, tzinfo=timezone.utc),
        )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (2, 1, "account_close")
    assert observer.execute("SELECT COUNT(*) FROM terms_acceptances WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM reminder_deliveries WHERE user_id=7").fetchone()[0] == 0
    subscription = observer.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=7"
    ).fetchone()
    assert subscription == ("cancelled", 0)
    assert observer.execute("SELECT COUNT(*) FROM payments WHERE user_id=7").fetchone()[0] == 1
    assert observer.execute("SELECT COUNT(*) FROM external_operations WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_user_data_lifecycle_requires_fence_lock_before_deletion(tmp_path):
    db_path = str(tmp_path / "missing-fence-lock.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.lifecycle.revoke_privacy_consent(transition=_blocked_transition(
                AuthorizationFenceReason.PRIVACY_REVOKE
            ))

    observer = sqlite3.connect(db_path)
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_user_data_lifecycle_rolls_back_fence_transition_when_product_delete_fails(tmp_path):
    db_path = str(tmp_path / "lifecycle-rollback.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute("DROP TABLE action_tasks")
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(sqlite3.OperationalError):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.revoke_privacy_consent(transition=_blocked_transition(
                AuthorizationFenceReason.PRIVACY_REVOKE
            ))

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM privacy_acceptances WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_account_close_rejects_cancellation_receipt_for_another_user(tmp_path):
    db_path = str(tmp_path / "mismatched-cancellation.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(ValueError, match="does not match the account owner"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.close_account(
                transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
                cancellation=AccountCloseCancellationReceipt(
                    user_id=8,
                    outcome=AccountCloseCancellationOutcome.ALREADY_DISABLED,
                    verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                    initial_charge_id="charge-7",
                ),
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_account_close_rejects_cancellation_receipt_for_a_different_chain(tmp_path):
    db_path = str(tmp_path / "mismatched-chain.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(ValueError, match="does not match the current subscription chain"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.close_account(
                transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
                cancellation=AccountCloseCancellationReceipt(
                    user_id=7,
                    outcome=AccountCloseCancellationOutcome.SUCCEEDED,
                    verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                    initial_charge_id="different-charge",
                ),
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_account_close_rejects_no_subscription_receipt_when_subscription_is_active(tmp_path):
    db_path = str(tmp_path / "false-no-subscription.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(ValueError, match="active or auto-renewing subscription requires exact cancellation evidence"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.close_account(
                transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
                cancellation=AccountCloseCancellationReceipt(
                    user_id=7,
                    outcome=AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION,
                    verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                ),
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_account_close_rejects_no_active_subscription_receipt_when_provider_chain_is_unknown(tmp_path):
    db_path = str(tmp_path / "unknown-provider-chain.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute(
        "UPDATE subscriptions SET status='cancelled',auto_renew=0 WHERE user_id=7"
    )
    setup.execute(
        "INSERT INTO telegram_subscription_chains (user_id,initial_charge_id,auto_renew) "
        "VALUES (7,'charge-7','unknown')"
    )
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(ValueError, match="enabled or unknown provider chain"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.close_account(
                transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
                cancellation=AccountCloseCancellationReceipt(
                    user_id=7,
                    outcome=AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION,
                    verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                ),
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_privacy_revoke_lifecycle_creates_only_a_blocked_fence_for_legacy_user(tmp_path):
    db_path = str(tmp_path / "legacy-user-revoke.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute("DELETE FROM user_authorization_fences WHERE user_id=7")
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        uow.lifecycle.revoke_privacy_consent_for_user(
            user_id=7,
            now=datetime(2026, 12, 28, tzinfo=timezone.utc),
        )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (1, 1, "privacy_revoke")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 0
    observer.close()


def test_privacy_revoke_cannot_replace_account_close_fence(tmp_path):
    db_path = str(tmp_path / "revoke-after-close.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute(
        "UPDATE user_authorization_fences SET authorization_version=2,"
        "dispatch_blocked=1,reason='account_close' WHERE user_id=7"
    )
    # A committed ACCOUNT_CLOSE transition withdraws privacy consent atomically.
    setup.execute("DELETE FROM privacy_acceptances WHERE user_id=7")
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(RuntimeError, match="account close is already in progress"):
        with manager.user_data_unit_of_work() as uow:
            uow.lifecycle.revoke_privacy_consent_for_user(
                user_id=7,
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (2, 1, "account_close")
    assert observer.execute("SELECT COUNT(*) FROM privacy_acceptances WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_account_close_fence_is_committed_before_any_provider_cancellation(tmp_path):
    db_path = str(tmp_path / "account-close-begin.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        fence = uow.lifecycle.begin_account_close_for_user(
            user_id=7,
            now=datetime(2026, 12, 28, tzinfo=timezone.utc),
        )
        assert fence.dispatch_blocked is True
        assert fence.reason is AuthorizationFenceReason.ACCOUNT_CLOSE

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (2, 1, "account_close")
    assert observer.execute("SELECT COUNT(*) FROM privacy_acceptances WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_account_close_begin_creates_only_a_blocked_fence_for_legacy_user(tmp_path):
    db_path = str(tmp_path / "legacy-user-account-close.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute("DELETE FROM user_authorization_fences WHERE user_id=7")
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        fence = uow.lifecycle.begin_account_close_for_user(
            user_id=7,
            now=datetime(2026, 12, 28, tzinfo=timezone.utc),
        )
        assert fence.dispatch_blocked is True
        assert fence.reason is AuthorizationFenceReason.ACCOUNT_CLOSE

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (1, 1, "account_close")
    observer.close()



def test_commercial_storage_privacy_revoke_uses_the_shared_user_data_uow(tmp_path, monkeypatch):
    db_path = str(tmp_path / "commercial-storage-revoke.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)

    commercial_storage.revoke_privacy_consent(7)

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (2, 1, "privacy_revoke")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute("SELECT COUNT(*) FROM payments WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_commercial_storage_lifecycle_fails_closed_without_postgres_adapter(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    with pytest.raises(commercial_storage.StorageError, match="PostgreSQL user-data lifecycle adapter"):
        commercial_storage.revoke_privacy_consent(7)



def test_commercial_storage_account_close_commits_fence_then_finalizes_with_exact_receipt(tmp_path, monkeypatch):
    db_path = str(tmp_path / "commercial-storage-account-close.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute(
        "INSERT INTO telegram_subscription_chains (user_id,initial_charge_id,auto_renew) "
        "VALUES (7,'charge-7','enabled')"
    )
    setup.commit()
    setup.close()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)

    fence = commercial_storage.begin_account_close(7)
    assert fence.dispatch_blocked is True
    assert fence.reason is AuthorizationFenceReason.ACCOUNT_CLOSE
    state = commercial_storage.get_account_close_subscription_state(7)
    assert state["subscription"]["telegram_charge_id"] == "charge-7"
    assert state["chain_auto_renew"] == "enabled"

    connection = sqlite3.connect(db_path)
    connection.execute(
        "UPDATE subscriptions SET auto_renew=0 WHERE user_id=7"
    )
    connection.execute(
        "UPDATE telegram_subscription_chains SET auto_renew='disabled' "
        "WHERE user_id=7 AND initial_charge_id='charge-7'"
    )
    connection.commit()
    connection.close()

    commercial_storage.finalize_account_close(
        7,
        AccountCloseCancellationReceipt(
            user_id=7,
            outcome=AccountCloseCancellationOutcome.SUCCEEDED,
            verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
            initial_charge_id="charge-7",
        ),
    )

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (3, 1, "account_close")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 0
    assert observer.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=7"
    ).fetchone() == ("cancelled", 0)
    assert observer.execute("SELECT COUNT(*) FROM payments WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_commercial_storage_account_close_keeps_fence_and_data_if_provider_chain_unknown(tmp_path, monkeypatch):
    db_path = str(tmp_path / "commercial-storage-unknown-chain.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute(
        "UPDATE subscriptions SET status='cancelled',auto_renew=0 WHERE user_id=7"
    )
    setup.execute(
        "INSERT INTO telegram_subscription_chains (user_id,initial_charge_id,auto_renew) "
        "VALUES (7,'charge-7','unknown')"
    )
    setup.commit()
    setup.close()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)

    commercial_storage.begin_account_close(7)
    receipt = AccountCloseCancellationReceipt(
        user_id=7,
        outcome=AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION,
        verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
    )
    with pytest.raises(ValueError, match="enabled or unknown provider chain"):
        commercial_storage.finalize_account_close(7, receipt)

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (1, "account_close")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_account_close_rejects_receipt_when_exact_provider_chain_record_is_missing(tmp_path):
    db_path = str(tmp_path / "missing-provider-chain.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute("UPDATE subscriptions SET auto_renew=0 WHERE user_id=7")
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(ValueError, match="provider chain is missing"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.close_account(
                transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
                cancellation=AccountCloseCancellationReceipt(
                    user_id=7,
                    outcome=AccountCloseCancellationOutcome.ALREADY_DISABLED,
                    verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                    initial_charge_id="charge-7",
                ),
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_explicit_privacy_reacceptance_atomically_restores_a_revoked_user(tmp_path, monkeypatch):
    db_path = str(tmp_path / "privacy-restore.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)

    commercial_storage.revoke_privacy_consent(7)
    commercial_storage.accept_privacy_consent(7, version="privacy-v2-explicit")

    observer = sqlite3.connect(db_path)
    fence = observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone()
    assert fence == (3, 0, "authorized_restore")
    acceptance = observer.execute(
        "SELECT user_id,version FROM privacy_acceptances WHERE user_id=7"
    ).fetchone()
    assert acceptance == (7, "privacy-v2-explicit")
    observer.close()


def test_explicit_privacy_reacceptance_cannot_restore_an_account_being_closed(tmp_path, monkeypatch):
    db_path = str(tmp_path / "privacy-restore-after-close.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.close()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)

    commercial_storage.begin_account_close(7)
    with pytest.raises(RuntimeError, match="account close is irreversible"):
        commercial_storage.accept_privacy_consent(7, version="privacy-v2-explicit")

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (2, 1, "account_close")
    assert observer.execute("SELECT COUNT(*) FROM privacy_acceptances WHERE user_id=7").fetchone()[0] == 0
    observer.close()


def test_explicit_privacy_acceptance_creates_a_fence_only_in_blocked_then_restored_states(tmp_path, monkeypatch):
    db_path = str(tmp_path / "privacy-first-acceptance.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    setup.execute("DELETE FROM user_authorization_fences WHERE user_id=7")
    setup.commit()
    setup.close()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)

    commercial_storage.accept_privacy_consent(7, version="privacy-v2-explicit")

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM privacy_acceptances WHERE user_id=7").fetchone()[0] == 1
    observer.close()



def test_account_close_rejects_disabled_provider_chain_that_is_in_review_state(tmp_path):
    db_path = str(tmp_path / "review-provider-chain.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute("UPDATE subscriptions SET auto_renew=0 WHERE user_id=7")
    setup.execute(
        "INSERT INTO telegram_subscription_chains (user_id,initial_charge_id,auto_renew,state) "
        "VALUES (7,'charge-7','disabled','review_required')"
    )
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with pytest.raises(ValueError, match="provider chain is missing or not locally confirmed disabled"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.lifecycle.close_account(
                transition=_blocked_transition(AuthorizationFenceReason.ACCOUNT_CLOSE),
                cancellation=AccountCloseCancellationReceipt(
                    user_id=7,
                    outcome=AccountCloseCancellationOutcome.ALREADY_DISABLED,
                    verified_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
                    initial_charge_id="charge-7",
                ),
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=7"
    ).fetchone() == (1, 0, "authorized_restore")
    assert observer.execute("SELECT COUNT(*) FROM user_answers WHERE user_id=7").fetchone()[0] == 1
    observer.close()


def test_privacy_revoke_retains_only_reminder_occurrences_with_inflight_operations(tmp_path):
    db_path = str(tmp_path / "privacy-revoke-inflight-reminder.sqlite")
    setup = _connection_with_lifecycle_rows(db_path=db_path)
    _seed_user_product_data(setup)
    setup.execute(
        "UPDATE external_operations SET status='running' WHERE operation_id='operation-7'"
    )
    setup.commit()
    setup.close()
    manager = _manager_for_path(db_path)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.lifecycle.revoke_privacy_consent(
            transition=_blocked_transition(AuthorizationFenceReason.PRIVACY_REVOKE)
        )

    observer = sqlite3.connect(db_path)
    assert observer.execute(
        "SELECT COUNT(*) FROM reminder_deliveries WHERE user_id=7"
    ).fetchone()[0] == 1
    observer.close()
