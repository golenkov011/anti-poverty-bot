from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import postgres_authorization_fence as postgres_fence
from user_authorization_fence import (
    AuthorizationFenceConflict,
    AuthorizationFenceReason,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
)


class _Status:
    IDLE = 0
    INTRANS = 2


class _Cursor:
    def __init__(self, row=None, rowcount=0):
        self._row = row
        self.rowcount = rowcount

    def fetchone(self):
        return self._row


class _Connection:
    def __init__(self, rows=None):
        self.info = SimpleNamespace(transaction_status=_Status.INTRANS)
        self.rows = list(rows or [])
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        row = self.rows.pop(0) if self.rows else None
        return _Cursor(row=row, rowcount=1 if row is not None else 0)


@pytest.fixture
def status(monkeypatch):
    monkeypatch.setattr(postgres_fence, "TransactionStatus", _Status)


def _row(*, user_id=7, version=1, blocked=False, reason="authorized_restore"):
    return {
        "user_id": user_id,
        "authorization_version": version,
        "dispatch_blocked": blocked,
        "reason": reason,
        "updated_at": "2027-01-02T10:00:00Z",
    }


def _capability(connection):
    order = postgres_fence.PostgresTransactionLockOrder()
    return postgres_fence.PostgresAuthorizationFenceCapability(connection, order), order


def test_lock_uses_exact_user_row_for_update_and_records_lock_order(status):
    connection = _Connection([_row()])
    capability, order = _capability(connection)

    record = capability.lock_authorization_fence(7)

    assert record == UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=1,
        dispatch_blocked=False,
        reason=AuthorizationFenceReason.AUTHORIZED_RESTORE,
        updated_at=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
    )
    sql, params = connection.calls[0]
    assert "WHERE user_id=%s FOR UPDATE" in sql
    assert params == (7,)
    assert order.fence_user_id == 7
    assert order.fence_dispatch_blocked is False


def test_missing_fence_fails_closed_without_insert(status):
    connection = _Connection()
    capability, order = _capability(connection)

    with pytest.raises(AuthorizationFenceConflict, match="missing"):
        capability.lock_authorization_fence(7)

    assert len(connection.calls) == 1
    assert connection.calls[0][0].lstrip().upper().startswith("SELECT")
    assert order.fence_user_id is None


@pytest.mark.parametrize("user_id", [0, -1, True, "7"])
def test_lock_rejects_invalid_user_id(status, user_id):
    connection = _Connection([_row()])
    capability, _ = _capability(connection)

    with pytest.raises(ValueError, match="positive"):
        capability.lock_authorization_fence(user_id)

    assert connection.calls == []


def test_lock_rejects_second_user_in_same_transaction(status):
    connection = _Connection([_row()])
    capability, _ = _capability(connection)
    capability.lock_authorization_fence(7)

    with pytest.raises(RuntimeError, match="multiple users"):
        capability.lock_authorization_fence(8)

    assert len(connection.calls) == 1


def test_snapshot_requires_same_user_lock_and_reads_exact_row(status):
    connection = _Connection([_row(), _row()])
    capability, _ = _capability(connection)

    with pytest.raises(RuntimeError, match="locked"):
        capability.read_authorization_fence_snapshot(7)

    capability.lock_authorization_fence(7)
    snapshot = capability.read_authorization_fence_snapshot(7)

    assert snapshot.user_id == 7
    assert snapshot.authorization_version == 1
    assert snapshot.dispatch_blocked is False
    assert "FOR UPDATE" not in connection.calls[1][0]


def test_transition_uses_compare_and_swap_and_returning(status):
    updated_row = _row(version=2, blocked=True, reason="privacy_revoke")
    updated_row["updated_at"] = "2027-01-02T11:00:00Z"
    connection = _Connection([_row(), _row(), updated_row])
    capability, order = _capability(connection)
    capability.lock_authorization_fence(7)
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=1,
        reason=AuthorizationFenceReason.PRIVACY_REVOKE,
        dispatch_blocked=True,
        updated_at=datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc),
    )

    updated = capability.transition_authorization_fence(transition)

    sql, params = connection.calls[2]
    assert "WHERE user_id=%s AND authorization_version=%s" in sql
    assert "RETURNING" in sql
    assert params[-2:] == (7, 1)
    assert updated.authorization_version == 2
    assert updated.dispatch_blocked is True
    assert order.fence_dispatch_blocked is True


def test_transition_rejects_stale_version_without_mutating_lock_state(status):
    connection = _Connection([_row(), _row(), None])
    capability, order = _capability(connection)
    capability.lock_authorization_fence(7)
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=0,
        reason=AuthorizationFenceReason.PRIVACY_REVOKE,
        dispatch_blocked=True,
        updated_at=datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc),
    )

    with pytest.raises(AuthorizationFenceConflict, match="version is stale"):
        capability.transition_authorization_fence(transition)

    assert order.fence_dispatch_blocked is False
    assert len(connection.calls) == 2
    assert all(not sql.lstrip().upper().startswith("UPDATE") for sql, _ in connection.calls)


def test_transition_rejects_compare_and_swap_miss_without_mutating_lock_state(status):
    connection = _Connection([_row(), _row(), None])
    capability, order = _capability(connection)
    capability.lock_authorization_fence(7)
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=1,
        reason=AuthorizationFenceReason.PRIVACY_REVOKE,
        dispatch_blocked=True,
        updated_at=datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc),
    )

    with pytest.raises(AuthorizationFenceConflict, match="compare-and-swap"):
        capability.transition_authorization_fence(transition)

    assert order.fence_dispatch_blocked is False
    assert len(connection.calls) == 3
    assert connection.calls[2][0].lstrip().upper().startswith("UPDATE")


def test_transition_requires_fence_lock_before_update(status):
    connection = _Connection()
    capability, _ = _capability(connection)
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=1,
        reason=AuthorizationFenceReason.PRIVACY_REVOKE,
        dispatch_blocked=True,
        updated_at=datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc),
    )

    with pytest.raises(RuntimeError, match="locked"):
        capability.transition_authorization_fence(transition)

    assert connection.calls == []


def test_malformed_persisted_state_fails_closed(status):
    connection = _Connection([_row(blocked=False, reason="privacy_revoke")])
    capability, _ = _capability(connection)

    with pytest.raises(AuthorizationFenceConflict, match="invalid"):
        capability.lock_authorization_fence(7)

def test_lock_requires_an_active_owning_transaction(status):
    connection = _Connection([_row()])
    connection.info.transaction_status = _Status.IDLE
    capability, _ = _capability(connection)

    with pytest.raises(RuntimeError, match="active owning transaction"):
        capability.lock_authorization_fence(7)

    assert connection.calls == []


def test_snapshot_cannot_be_read_for_another_user(status):
    connection = _Connection([_row()])
    capability, _ = _capability(connection)
    capability.lock_authorization_fence(7)

    with pytest.raises(RuntimeError, match="locked"):
        capability.read_authorization_fence_snapshot(8)

    assert len(connection.calls) == 1
