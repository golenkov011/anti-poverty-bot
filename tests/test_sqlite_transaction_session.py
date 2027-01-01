import sqlite3

import pytest

from sqlite_transaction_session import (
    SQLiteTransactionSession,
    SQLiteTransactionSessionFactory,
)
from transaction_manager import DefaultTransactionManager
from transaction_uow import (
    PaymentCapabilitySet, PaymentRefundCapabilitySet, ReminderDispatchCapabilitySet,
    TransactionPurpose,
)


class _Fence:
    def lock_authorization_fence(self, user_id):
        return None

    def read_authorization_fence_snapshot(self, user_id):
        return None

    def transition_authorization_fence(self, transition):
        return None


class _Payment:
    def lock_payment_scope(self, user_id):
        return None


class _PaymentIntents:
    def reserve_payment_intent(self, **kwargs):
        return True

    def claim_payment_intent_for_checkout(self, **kwargs):
        return True

    def create_premium_plan(self, **kwargs):
        return 1

    def mark_payment_intent_failed(self, **kwargs):
        return True


class _Refund:
    def record_orphan_star_payment_for_refund(self, **kwargs):
        return True

    def get_payment_for_refund(self, **kwargs):
        return None

    def list_refund_chain_candidates(self, **kwargs):
        return ()

    def mark_refund_pending(self, **kwargs):
        return False

    def finalize_refund(self, **kwargs):
        return False

    def reconcile_refunded_payment(self, **kwargs):
        return False


class _ExternalOperations:
    def lock_payment_scope(self, user_id):
        return None

    def get_operation(self, operation_id):
        return None

    def get_operation_by_identity(self, identity):
        return None

    def get_operation_by_workflow(self, **kwargs):
        return None

    def register_identity_aliases(self, **kwargs):
        return None

    def insert_operation_if_absent(self, *args, **kwargs):
        return None

    def claim_operation(self, *args, **kwargs):
        return None

    def transition_operation(self, *args, **kwargs):
        return None

    def release_expired_claimed_operation(self, *args, **kwargs):
        return None

    def release_claimed_operation_if_not_started(self, *args, **kwargs):
        return None

    def expire_running_operation(self, *args, **kwargs):
        return None

    def reconcile_unknown(self, *args, **kwargs):
        return None

    def mark_operation_needs_review(self, *args, **kwargs):
        return None


class _Recovery:
    def get_user_id(self, **kwargs):
        return None

    def prepare_first_payment(self, **kwargs):
        return None

    def prepare_renewal_payment(self, **kwargs):
        return None

    def claim_confirmation(self, **kwargs):
        return False

    def release_confirmation(self, **kwargs):
        return False

    def recover_first_payment(self, **kwargs):
        return False

    def recover_renewal_payment(self, **kwargs):
        return False


class _Readiness:
    def get_external_operation_readiness(self, context):
        return None


def _payment_capabilities():
    return PaymentCapabilitySet(
        authorization_fence=_Fence(),
        payment=_Payment(),
        payment_intents=_PaymentIntents(),
        external_operations=_ExternalOperations(),
    )


class _TrackedConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.commit_calls = 0
        self.rollback_calls = 0
        self.close_calls = 0
        self.fail_begin_after_start = False
        self.fail_foreign_keys_setup = False
        self.fail_rollback = False
        self.fail_commit = False
        self.fail_close = False

    def execute(self, sql, parameters=()):
        if self.fail_foreign_keys_setup and sql == "PRAGMA foreign_keys = ON":
            raise OSError("injected foreign-key setup failure")
        if self.fail_begin_after_start and sql == "BEGIN IMMEDIATE":
            super().execute(sql, parameters)
            raise ValueError("injected begin failure")
        return super().execute(sql, parameters)

    def commit(self):
        self.commit_calls += 1
        if self.fail_commit:
            raise OSError("injected commit failure")
        return super().commit()

    def rollback(self):
        self.rollback_calls += 1
        if self.fail_rollback:
            raise OSError("injected rollback failure")
        return super().rollback()

    def close(self):
        self.close_calls += 1
        if self.fail_close:
            raise OSError("injected close failure")
        return super().close()


def _connection():
    return sqlite3.connect(":memory:", factory=_TrackedConnection)




class _ReminderOccurrences:
    def assert_reminder_fence_locked(self, user_id):
        return None

    def list_due_occurrences(self, **kwargs):
        return ()

    def get_occurrence(self, occurrence_id):
        return None

    def lock_occurrence(self, occurrence_id):
        return None

    def insert_occurrence_if_absent(self, occurrence):
        return occurrence

    def link_external_operation(self, occurrence_id, operation_id):
        return None

    def transition_occurrence_state(self, *args, **kwargs):
        return False

    def purge_after_blocked_dispatch(self, occurrence_id):
        return False


class _ReminderSource:
    def get_due_snapshot(self, **kwargs):
        return None

    def get_dispatch_snapshot(self, *args, **kwargs):
        return None

    def advance_after_success(self, *args, **kwargs):
        return False


class _ReminderExternalOperations:
    def assert_reminder_fence_locked(self, user_id):
        return None

    def assert_ready_to_commit(self):
        return None

    def get_operation(self, operation_id):
        return None

    def insert_operation(self, record, **kwargs):
        return record

    def claim_operation(self, **kwargs):
        return None

    def transition_operation(self, **kwargs):
        return None

    def release_expired_claimed_operation(self, **kwargs):
        return None

    def release_claimed_operation_if_not_started(self, **kwargs):
        return None

    def expire_running_operation(self, **kwargs):
        return None

    def mark_operation_needs_review(self, **kwargs):
        return None

    def reconcile_unknown(self, **kwargs):
        return None


def _reminder_capabilities():
    return ReminderDispatchCapabilitySet(
        authorization_fence=_Fence(),
        occurrences=_ReminderOccurrences(),
        external_operations=_ReminderExternalOperations(),
        source=_ReminderSource(),
    )


def _builder(connection, purpose):
    if purpose is TransactionPurpose.READINESS:
        return _Readiness()
    if purpose is TransactionPurpose.REMINDER_DISPATCH:
        return _reminder_capabilities()
    if purpose is TransactionPurpose.REFUND:
        return PaymentRefundCapabilitySet(
            authorization_fence=_Fence(),
            payment=_Payment(),
            external_operations=_ExternalOperations(),
            refund=_Refund(),
        )
    if purpose is TransactionPurpose.PAYMENT_RECOVERY:
        return (_Fence(), _Payment(), _Recovery())
    return _payment_capabilities()


def _factory(connection=None, *, builder=_builder):
    return SQLiteTransactionSessionFactory(
        _connection_factory=(lambda: connection) if connection is not None else _connection,
        _capability_builder=builder,
    )


def test_factory_rejects_non_callable_dependencies():
    with pytest.raises(TypeError, match="connection_factory"):
        SQLiteTransactionSessionFactory(None, _builder)
    with pytest.raises(TypeError, match="capability_builder"):
        SQLiteTransactionSessionFactory(_connection, None)


def test_factory_creates_one_session_per_connection_request():
    calls = []
    def connect():
        calls.append(True)
        return _connection()

    factory = SQLiteTransactionSessionFactory(connect, _builder)
    first = factory()
    second = factory()
    assert len(calls) == 2
    assert first is not second
    first.close()
    second.close()


def test_factory_rejects_non_sqlite_connection():
    factory = SQLiteTransactionSessionFactory(lambda: object(), _builder)
    with pytest.raises(TypeError, match="sqlite3.Connection"):
        factory()


def test_factory_closes_and_rejects_non_idle_connection():
    connection = _connection()
    connection.execute("BEGIN")
    factory = _factory(connection)
    with pytest.raises(RuntimeError, match="fresh idle"):
        factory()
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_write_begin_enables_foreign_keys_and_uses_begin_immediate():
    connection = _connection()
    session = SQLiteTransactionSession(connection, _builder)
    session.begin(read_only=False)
    assert connection.in_transaction
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA query_only").fetchone()[0] == 0
    session.rollback()
    session.close()


def test_readiness_begin_is_explicit_and_query_only():
    connection = _connection()
    session = SQLiteTransactionSession(connection, _builder)
    session.begin(read_only=True)
    assert connection.in_transaction
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        connection.execute("CREATE TABLE forbidden (id INTEGER)")
    session.rollback()
    session.close()


def test_begin_rejects_already_active_connection_without_stealing_transaction():
    connection = _connection()
    connection.execute("BEGIN")
    session = SQLiteTransactionSession(connection, _builder)
    with pytest.raises(RuntimeError, match="idle"):
        session.begin(read_only=False)
    assert connection.in_transaction
    connection.rollback()
    session.close()


def test_begin_rejects_invalid_read_only_type():
    session = SQLiteTransactionSession(_connection(), _builder)
    with pytest.raises(TypeError, match="read_only"):
        session.begin(read_only=1)
    session.close()


def test_begin_cannot_be_called_twice():
    session = SQLiteTransactionSession(_connection(), _builder)
    session.begin(read_only=False)
    session.rollback()
    with pytest.raises(RuntimeError, match="more than once"):
        session.begin(read_only=False)
    session.close()


@pytest.mark.parametrize("purpose", [
    TransactionPurpose.PREPARE,
    TransactionPurpose.CLAIM,
    TransactionPurpose.FINALIZE,
    TransactionPurpose.RECONCILE,
])
def test_payment_capabilities_are_limited_to_payment_write_purposes(purpose):
    seen = []
    def builder(connection, requested):
        seen.append(requested)
        return _payment_capabilities()

    session = SQLiteTransactionSession(_connection(), builder)
    session.begin(read_only=False)
    assert isinstance(session.payment_capabilities(purpose=purpose), PaymentCapabilitySet)
    assert seen == [purpose]
    session.rollback()
    session.close()


def test_payment_capabilities_rejected_in_read_only_session():
    session = SQLiteTransactionSession(_connection(), _builder)
    session.begin(read_only=True)
    with pytest.raises(RuntimeError, match="write transaction"):
        session.payment_capabilities(purpose=TransactionPurpose.PREPARE)
    session.rollback()
    session.close()


def test_readiness_capability_only_available_in_read_only_session():
    session = SQLiteTransactionSession(_connection(), _builder)
    session.begin(read_only=True)
    assert isinstance(session.readiness_capability(), _Readiness)
    session.rollback()
    session.close()


def test_readiness_capability_rejected_in_write_session():
    session = SQLiteTransactionSession(_connection(), _builder)
    session.begin(read_only=False)
    with pytest.raises(RuntimeError, match="read-only"):
        session.readiness_capability()
    session.rollback()
    session.close()


def test_wrong_capability_type_is_rejected():
    session = SQLiteTransactionSession(_connection(), lambda connection, purpose: object())
    session.begin(read_only=False)
    with pytest.raises(TypeError, match="invalid payment"):
        session.payment_capabilities(purpose=TransactionPurpose.PREPARE)
    session.rollback()
    session.close()


def test_capabilities_can_only_be_built_once():
    session = SQLiteTransactionSession(_connection(), _builder)
    session.begin(read_only=False)
    session.payment_capabilities(purpose=TransactionPurpose.PREPARE)
    with pytest.raises(RuntimeError, match="already built"):
        session.payment_capabilities(purpose=TransactionPurpose.PREPARE)
    session.rollback()
    session.close()


def test_refund_capabilities_use_separate_one_shot_session_route():
    connection = _connection()
    session = SQLiteTransactionSession(connection, _builder)
    session.begin(read_only=False)

    capabilities = session.payment_refund_capabilities()

    assert isinstance(capabilities, PaymentRefundCapabilitySet)
    with pytest.raises(ValueError, match="reject this transaction purpose"):
        session.payment_capabilities(purpose=TransactionPurpose.REFUND)
    with pytest.raises(RuntimeError, match="already built"):
        session.payment_refund_capabilities()

    session.rollback()
    session.close()


def test_refund_capability_route_rejects_wrong_builder_type():
    session = SQLiteTransactionSession(
        _connection(), lambda connection, purpose: _payment_capabilities()
    )
    session.begin(read_only=False)
    with pytest.raises(TypeError, match="invalid refund capability set"):
        session.payment_refund_capabilities()
    session.rollback()
    session.close()


def test_generic_payment_manager_rejects_refund_purpose_before_opening_session():
    manager = DefaultTransactionManager(
        lambda: pytest.fail("generic payment UoW must reject REFUND before opening a session")
    )

    with pytest.raises(ValueError, match="does not accept READINESS"):
        manager.payment_unit_of_work(purpose=TransactionPurpose.REFUND)


def test_manager_refund_uow_exposes_only_refund_capability_set():
    connection = _connection()
    manager = DefaultTransactionManager(_factory(connection))

    with manager.payment_refund_unit_of_work() as uow:
        assert uow.purpose is TransactionPurpose.REFUND
        assert isinstance(uow.refund, _Refund)
        assert isinstance(uow.payment, _Payment)
        assert isinstance(uow.external_operations, _ExternalOperations)
        assert not hasattr(uow, "payment_intents")
        assert not hasattr(uow, "settlement")

    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    assert connection.close_calls == 1


def test_manager_clean_exit_commits_once_and_closes_once():
    connection = _connection()
    manager = DefaultTransactionManager(_factory(connection))
    with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE) as uow:
        assert uow.purpose is TransactionPurpose.PREPARE
        assert uow.authorization_fence is not None
    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    assert connection.close_calls == 1


def test_manager_body_exception_rolls_back_once_and_closes_once():
    connection = _connection()
    manager = DefaultTransactionManager(_factory(connection))
    with pytest.raises(ZeroDivisionError):
        with manager.payment_unit_of_work(purpose=TransactionPurpose.CLAIM):
            raise ZeroDivisionError("body failure")
    assert connection.commit_calls == 0
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1


def test_manager_begin_failure_preserves_primary_error_and_closes_once_after_rollback_failure():
    connection = _connection()
    connection.fail_begin_after_start = True
    connection.fail_rollback = True
    manager = DefaultTransactionManager(_factory(connection))
    with pytest.raises(ValueError, match="injected begin failure") as caught:
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            pytest.fail("body must not be entered")
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1
    assert any("SQLite begin cleanup rollback also failed" in note for note in caught.value.__notes__)


def test_manager_commit_failure_is_not_retried_and_cleanup_rolls_back_once():
    connection = _connection()
    connection.fail_commit = True
    manager = DefaultTransactionManager(_factory(connection))
    with pytest.raises(RuntimeError, match="commit failed; outcome may be unknown"):
        with manager.payment_unit_of_work(purpose=TransactionPurpose.FINALIZE):
            pass
    assert connection.commit_calls == 1
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1


def test_manager_rollback_failure_does_not_retry_and_still_closes():
    connection = _connection()
    connection.fail_rollback = True
    manager = DefaultTransactionManager(_factory(connection))
    with pytest.raises(ArithmeticError) as caught:
        with manager.payment_unit_of_work(purpose=TransactionPurpose.RECONCILE):
            raise ArithmeticError("primary body failure")
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1
    assert any("Rollback also failed" in note for note in caught.value.__notes__)


def test_close_failure_is_secondary_to_primary_body_exception():
    connection = _connection()
    connection.fail_close = True
    manager = DefaultTransactionManager(_factory(connection))
    with pytest.raises(KeyError) as caught:
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            raise KeyError("primary")
    assert connection.close_calls == 1
    assert any("Session close also failed" in note for note in caught.value.__notes__)


def test_session_rejects_repeated_close_and_operations_after_close():
    session = SQLiteTransactionSession(_connection(), _builder)
    session.begin(read_only=False)
    session.close()
    with pytest.raises(RuntimeError, match="more than once"):
        session.close()
    with pytest.raises(RuntimeError, match="closed"):
        session.commit()



def test_manager_readiness_uow_is_end_to_end_read_only_and_commits_once():
    connection = _connection()
    manager = DefaultTransactionManager(_factory(connection))

    with manager.readiness_unit_of_work() as uow:
        assert uow.purpose is TransactionPurpose.READINESS
        assert isinstance(uow.readiness, _Readiness)
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("CREATE TABLE readiness_write_forbidden (id INTEGER)")

    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    assert connection.close_calls == 1


def test_manager_capability_builder_exception_rolls_back_and_closes_before_body():
    connection = _connection()
    sentinel = LookupError("capability construction failed")

    def failing_builder(connection, purpose):
        assert purpose is TransactionPurpose.PREPARE
        raise sentinel

    manager = DefaultTransactionManager(_factory(connection, builder=failing_builder))
    with pytest.raises(LookupError) as caught:
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            pytest.fail("body must not be entered")

    assert caught.value is sentinel
    assert connection.commit_calls == 0
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1


def test_manager_rejects_wrong_capability_composition_and_cleans_up():
    connection = _connection()

    def wrong_composition_builder(connection, purpose):
        assert purpose is TransactionPurpose.PREPARE
        return PaymentCapabilitySet(
            authorization_fence=object(),
            payment=_Payment(),
            payment_intents=_PaymentIntents(),
            external_operations=_ExternalOperations(),
        )

    manager = DefaultTransactionManager(
        _factory(connection, builder=wrong_composition_builder)
    )
    with pytest.raises(TypeError, match="authorization-fence capability"):
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            pytest.fail("body must not be entered")

    assert connection.commit_calls == 0
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1


def test_manager_surfaces_close_failure_after_successful_commit():
    connection = _connection()
    connection.fail_close = True
    manager = DefaultTransactionManager(_factory(connection))

    with pytest.raises(RuntimeError, match="connection close failed"):
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            pass

    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    assert connection.close_calls == 1


def test_manager_setup_failure_before_begin_preserves_error_without_rollback():
    connection = _connection()
    connection.fail_foreign_keys_setup = True
    manager = DefaultTransactionManager(_factory(connection))

    with pytest.raises(OSError, match="foreign-key setup failure") as caught:
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            pytest.fail("body must not be entered")

    assert type(caught.value) is OSError
    assert connection.in_transaction is False
    assert connection.commit_calls == 0
    assert connection.rollback_calls == 0
    assert connection.close_calls == 1


def test_manager_failed_begin_rollback_failure_closes_connection_as_final_boundary():
    connection = _connection()
    connection.fail_begin_after_start = True
    connection.fail_rollback = True
    manager = DefaultTransactionManager(_factory(connection))

    with pytest.raises(ValueError, match="injected begin failure") as caught:
        with manager.payment_unit_of_work(purpose=TransactionPurpose.PREPARE):
            pytest.fail("body must not be entered")

    assert type(caught.value) is ValueError
    assert connection.rollback_calls == 1
    assert connection.close_calls == 1
    assert any(
        "SQLite begin cleanup rollback also failed" in note
        for note in caught.value.__notes__
    )
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")



def test_recovery_capabilities_use_separate_one_shot_session_route():
    connection = _connection()
    session = SQLiteTransactionSession(connection, _builder)
    session.begin(read_only=False)

    fence, payment, recovery = session.payment_recovery_capabilities()

    assert isinstance(fence, _Fence)
    assert isinstance(payment, _Payment)
    assert isinstance(recovery, _Recovery)
    with pytest.raises(RuntimeError, match="fresh write transaction"):
        session.payment_recovery_capabilities()
    session.rollback()
    session.close()


def test_manager_recovery_uow_exposes_only_fenced_recovery_capabilities():
    connection = _connection()
    manager = DefaultTransactionManager(_factory(connection))

    with manager.payment_recovery_unit_of_work() as uow:
        assert uow.purpose is TransactionPurpose.PAYMENT_RECOVERY
        assert isinstance(uow.authorization_fence, _Fence)
        assert isinstance(uow.payment, _Payment)
        assert isinstance(uow.recovery, _Recovery)
        assert not hasattr(uow, "payment_intents")
        assert not hasattr(uow, "settlement")
        assert not hasattr(uow, "external_operations")

    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    assert connection.close_calls == 1


def test_reminder_dispatch_session_builds_only_its_capability_set():
    connection = _connection()
    session = SQLiteTransactionSession(connection, _builder)
    session.begin(read_only=False)

    capabilities = session.reminder_dispatch_capabilities()

    assert isinstance(capabilities, ReminderDispatchCapabilitySet)
    assert isinstance(capabilities.authorization_fence, _Fence)
    assert isinstance(capabilities.occurrences, _ReminderOccurrences)
    assert isinstance(capabilities.external_operations, _ReminderExternalOperations)
    with pytest.raises(RuntimeError, match="already built"):
        session.reminder_dispatch_capabilities()

    session.commit()
    session.close()


def test_reminder_dispatch_capabilities_reject_read_only_session():
    connection = _connection()
    session = SQLiteTransactionSession(connection, _builder)
    session.begin(read_only=True)

    with pytest.raises(RuntimeError, match="write transaction"):
        session.reminder_dispatch_capabilities()

    session.rollback()
    session.close()


def test_reminder_dispatch_manager_composes_narrow_fenced_uow():
    manager = DefaultTransactionManager(_factory())

    with manager.reminder_dispatch_unit_of_work() as uow:
        assert uow.purpose is TransactionPurpose.REMINDER_DISPATCH
        assert isinstance(uow.authorization_fence, _Fence)
        assert isinstance(uow.occurrences, _ReminderOccurrences)
        assert isinstance(uow.external_operations, _ReminderExternalOperations)
        assert not hasattr(uow, "payment")
        assert not hasattr(uow, "payment_intents")
