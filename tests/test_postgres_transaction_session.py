from types import SimpleNamespace

import pytest

import postgres_transaction_session as postgres_session
from transaction_uow import (
    PaymentCapabilitySet,
    PaymentRefundCapabilitySet,
    TransactionPurpose,
    UserDataCapabilitySet,
)


class _Status:
    IDLE = 0
    INTRANS = 2


class _FakeConnection:
    def __init__(self, status=_Status.IDLE):
        self.info = SimpleNamespace(transaction_status=status)
        self.autocommit = False
        self.row_factory = None
        self.commands = []
        self.commit_calls = 0
        self.rollback_calls = 0
        self.close_calls = 0
        self.fail_commit = False
        self.fail_rollback = False
        self.fail_close = False
        self.fail_begin = False
        self.fail_begin_after_start = False

    def execute(self, sql):
        self.commands.append(sql)
        if sql in {"BEGIN", "BEGIN READ ONLY"}:
            if self.fail_begin:
                raise OSError("private begin detail")
            self.info.transaction_status = _Status.INTRANS
            if self.fail_begin_after_start:
                raise OSError("private begin-after-start detail")

    def commit(self):
        self.commit_calls += 1
        if self.fail_commit:
            raise OSError("private provider detail")
        self.info.transaction_status = _Status.IDLE

    def rollback(self):
        self.rollback_calls += 1
        if self.fail_rollback:
            raise OSError("private rollback detail")
        self.info.transaction_status = _Status.IDLE

    def close(self):
        self.close_calls += 1
        if self.fail_close:
            raise OSError("private close detail")


@pytest.fixture
def fake_driver(monkeypatch):
    monkeypatch.setattr(postgres_session.psycopg, "Connection", _FakeConnection)
    monkeypatch.setattr(postgres_session, "TransactionStatus", _Status)
    return postgres_session


def _builder(connection, purpose):
    if purpose is TransactionPurpose.USER_DATA:
        return UserDataCapabilitySet(*([object()] * 10))
    return object()


def _factory(connection, builder=_builder):
    return postgres_session.PostgresTransactionSessionFactory(
        connection_factory=lambda: connection,
        capability_builder=builder,
    )


def test_payment_capability_set_is_returned_once(fake_driver):
    connection = _FakeConnection()
    expected = PaymentCapabilitySet(*([object()] * 4))
    session = _factory(
        connection, lambda conn, purpose: expected
    )()
    session.begin(read_only=False)

    assert session.payment_capabilities(
        purpose=TransactionPurpose.PREPARE
    ) is expected
    with pytest.raises(RuntimeError, match="already built"):
        session.payment_capabilities(
            purpose=TransactionPurpose.PREPARE
        )

    session.rollback()
    session.close()


def test_refund_capability_set_is_returned_once(fake_driver):
    connection = _FakeConnection()
    expected = PaymentRefundCapabilitySet(*([object()] * 4))
    session = _factory(
        connection, lambda conn, purpose: expected
    )()
    session.begin(read_only=False)

    assert session.payment_refund_capabilities() is expected
    with pytest.raises(RuntimeError, match="already built"):
        session.payment_refund_capabilities()

    session.rollback()
    session.close()


def test_factory_rejects_non_callable_dependencies(fake_driver):
    with pytest.raises(TypeError, match="connection_factory"):
        fake_driver.PostgresTransactionSessionFactory(None, _builder)
    with pytest.raises(TypeError, match="capability_builder"):
        fake_driver.PostgresTransactionSessionFactory(lambda: _FakeConnection(), None)


def test_factory_configures_one_fresh_connection_without_sql(fake_driver):
    connections = [_FakeConnection(), _FakeConnection()]
    calls = []

    def connect():
        connection = connections[len(calls)]
        calls.append(connection)
        return connection

    factory = fake_driver.PostgresTransactionSessionFactory(connect, _builder)
    first = factory()
    second = factory()

    assert first is not second
    assert len(calls) == 2
    for connection in connections:
        assert connection.autocommit is True
        assert connection.row_factory is fake_driver.dict_row
        assert connection.commands == []
        assert connection.close_calls == 0
    first.close()
    second.close()


def test_factory_rejects_non_psycopg_connection(fake_driver):
    factory = fake_driver.PostgresTransactionSessionFactory(lambda: object(), _builder)
    with pytest.raises(TypeError, match="psycopg"):
        factory()


def test_factory_closes_connection_that_is_already_in_transaction(fake_driver):
    connection = _FakeConnection(status=_Status.INTRANS)
    with pytest.raises(RuntimeError, match="idle"):
        _factory(connection)()
    assert connection.close_calls == 1


@pytest.mark.parametrize(
    ("read_only", "expected_sql"),
    [(True, "BEGIN READ ONLY"), (False, "BEGIN")],
)
def test_begin_uses_only_fixed_transaction_statement(fake_driver, read_only, expected_sql):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=read_only)

    assert connection.commands == [expected_sql]
    assert connection.info.transaction_status == _Status.INTRANS

    session.rollback()
    session.close()


def test_begin_rejects_non_bool_and_repeated_attempt(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()

    with pytest.raises(TypeError, match="read_only"):
        session.begin(read_only=1)

    session.begin(read_only=False)
    with pytest.raises(RuntimeError, match="more than once"):
        session.begin(read_only=False)

    session.rollback()
    session.close()


def test_capability_access_requires_active_transaction_and_correct_mode(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()

    with pytest.raises(RuntimeError, match="active"):
        session.user_data_capabilities()

    session.begin(read_only=True)
    with pytest.raises(RuntimeError, match="write"):
        session.user_data_capabilities()
    session.rollback()
    session.close()

    with pytest.raises(RuntimeError, match="closed"):
        session.user_data_capabilities()


def test_user_data_builder_must_return_complete_capability_set(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=False)

    result = session.user_data_capabilities()

    assert type(result) is UserDataCapabilitySet
    with pytest.raises(RuntimeError, match="already built"):
        session.user_data_capabilities()

    session.rollback()
    session.close()


def test_wrong_user_data_builder_result_fails_closed(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection, lambda connection, purpose: object())()
    session.begin(read_only=False)

    with pytest.raises(TypeError, match="user-data capability set"):
        session.user_data_capabilities()

    session.rollback()
    session.close()


def test_commit_is_attempted_once_and_close_is_attempted_once(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=False)

    session.commit()

    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    session.close()
    assert connection.close_calls == 1
    with pytest.raises(RuntimeError, match="more than once"):
        session.close()


def test_failed_commit_is_unknown_and_never_retried(fake_driver):
    connection = _FakeConnection()
    connection.fail_commit = True
    session = _factory(connection)()
    session.begin(read_only=False)

    with pytest.raises(fake_driver.PostgresCommitOutcomeUnknown):
        session.commit()

    assert connection.commit_calls == 1
    session.rollback()
    session.close()


def test_rollback_failure_does_not_expose_provider_message(fake_driver):
    connection = _FakeConnection()
    connection.fail_rollback = True
    session = _factory(connection)()
    session.begin(read_only=False)

    with pytest.raises(RuntimeError) as error:
        session.rollback()

    assert "private rollback detail" not in str(error.value)
    assert connection.rollback_calls == 1
    session.close()


def test_session_does_not_publish_connection_property(fake_driver):
    session = _factory(_FakeConnection())()
    assert not hasattr(session, "connection")
    session.close()



def test_factory_normalizes_connection_factory_failure(fake_driver):
    factory = fake_driver.PostgresTransactionSessionFactory(
        lambda: (_ for _ in ()).throw(OSError("private connect detail")),
        _builder,
    )
    with pytest.raises(fake_driver.PostgresTransactionConfigurationError) as error:
        factory()
    assert "private connect detail" not in str(error.value)


def test_begin_rejects_connection_that_becomes_non_idle(fake_driver):
    connection = _FakeConnection(status=_Status.INTRANS)
    session = fake_driver.PostgresTransactionSession(connection, _builder)
    with pytest.raises(RuntimeError, match="idle"):
        session.begin(read_only=False)
    assert connection.commands == []
    session.close()


def test_begin_failure_is_normalized_and_connection_can_be_closed(fake_driver):
    connection = _FakeConnection()
    connection.fail_begin = True
    session = _factory(connection)()
    with pytest.raises(fake_driver.PostgresTransactionError) as error:
        session.begin(read_only=False)
    assert "private begin detail" not in str(error.value)
    assert connection.rollback_calls == 0
    session.close()


def test_readiness_capability_is_available_only_in_read_only_mode(fake_driver):
    class Readiness:
        def get_external_operation_readiness(self, context):
            return None

    connection = _FakeConnection()
    session = _factory(connection, lambda conn, purpose: Readiness())()
    session.begin(read_only=True)
    assert isinstance(session.readiness_capability(), Readiness)
    session.rollback()
    session.close()


def test_readiness_capability_rejects_write_transaction(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=False)
    with pytest.raises(RuntimeError, match="read-only"):
        session.readiness_capability()
    session.rollback()
    session.close()


def test_capability_builder_failure_is_normalized(fake_driver):
    connection = _FakeConnection()
    session = _factory(
        connection,
        lambda conn, purpose: (_ for _ in ()).throw(OSError("private query detail")),
    )()
    session.begin(read_only=False)
    with pytest.raises(fake_driver.PostgresTransactionError) as error:
        session.user_data_capabilities()
    assert "private query detail" not in str(error.value)
    with pytest.raises(RuntimeError, match="already built"):
        session.user_data_capabilities()
    session.rollback()
    session.close()


def test_capability_access_after_commit_is_rejected(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=False)
    session.commit()
    with pytest.raises(RuntimeError, match="active"):
        session.user_data_capabilities()
    session.close()


def test_rollback_is_attempted_at_most_once(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=False)
    session.rollback()
    with pytest.raises(RuntimeError, match="more than once"):
        session.rollback()
    assert connection.rollback_calls == 1
    session.close()


def test_failed_close_does_not_expose_provider_message(fake_driver):
    connection = _FakeConnection()
    connection.fail_close = True
    session = _factory(connection)()
    with pytest.raises(fake_driver.PostgresTransactionError) as error:
        session.close()
    assert "private close detail" not in str(error.value)
    with pytest.raises(RuntimeError, match="more than once"):
        session.close()



def test_builder_receives_private_connection_and_exact_purpose(fake_driver):
    connection = _FakeConnection()
    received = []

    def builder(actual_connection, purpose):
        received.append((actual_connection, purpose))
        return UserDataCapabilitySet(*([object()] * 10))

    session = _factory(connection, builder)()
    session.begin(read_only=False)
    session.user_data_capabilities()

    assert received == [(connection, TransactionPurpose.USER_DATA)]
    session.rollback()
    session.close()


def test_begin_failure_cannot_be_retried(fake_driver):
    connection = _FakeConnection()
    connection.fail_begin = True
    session = _factory(connection)()

    with pytest.raises(fake_driver.PostgresTransactionError):
        session.begin(read_only=False)
    with pytest.raises(RuntimeError, match="more than once"):
        session.begin(read_only=False)

    session.close()


def test_uncertain_commit_does_not_issue_rollback_when_connection_is_idle(fake_driver):
    connection = _FakeConnection()
    connection.fail_commit = True
    session = _factory(connection)()
    session.begin(read_only=False)

    with pytest.raises(fake_driver.PostgresCommitOutcomeUnknown):
        session.commit()

    connection.info.transaction_status = _Status.IDLE
    session.rollback()
    assert connection.commit_calls == 1
    assert connection.rollback_calls == 0
    session.close()


def test_factory_does_not_issue_sql_or_read_schema(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()

    assert connection.commands == []
    assert connection.info.transaction_status == _Status.IDLE
    session.close()



def test_commit_rejects_transaction_that_is_no_longer_active(fake_driver):
    connection = _FakeConnection()
    session = _factory(connection)()
    session.begin(read_only=False)
    connection.info.transaction_status = _Status.IDLE

    with pytest.raises(fake_driver.PostgresCommitOutcomeUnknown):
        session.commit()

    assert connection.commit_calls == 0
    session.close()



def test_begin_failure_after_server_start_rolls_back_before_returning(fake_driver):
    connection = _FakeConnection()
    connection.fail_begin_after_start = True
    session = _factory(connection)()

    with pytest.raises(fake_driver.PostgresTransactionError):
        session.begin(read_only=False)

    assert connection.rollback_calls == 1
    assert connection.info.transaction_status == _Status.IDLE
    with pytest.raises(RuntimeError, match="more than once"):
        session.begin(read_only=False)
    session.close()
