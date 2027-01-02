"""WP-B4.4.1 tests for the unified subscription-cancellation service.

All cases use an isolated temporary SQLite database and a stub Telegram call.
No application database, live Telegram API, Neon, Infrlo, or production service
is accessed. These tests are prepared for later execution; they are not run here.
"""
from __future__ import annotations

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import subscription_cancellation_service as cancellation
from subscription_cancellation_service import (
    CancellationActorKind,
    CancellationRequest,
    CancellationResultStatus,
)


USER_ID = 731
ADMIN_ID = 9001
INITIAL_CHARGE_ID = "telegram-cancel-test-charge"
PAYLOAD = "ab:premium:731:wp-b441-test"
PLAN = "premium"
CURRENCY = "XTR"
AMOUNT = 250
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
STARTS_AT = NOW - timedelta(days=1)
EXPIRES_AT = NOW + timedelta(days=29)
KEY_HEX = "22" * 32


def _db_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _create_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        schema = (
            Path(__file__).resolve().parents[1]
            / "migrations"
            / "sqlite_external_operation_schema_v1.sql"
        )
        connection.executescript(schema.read_text(encoding="utf-8"))
        connection.executescript(
            """
            CREATE TABLE payments (
                charge_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                user_id BIGINT NOT NULL, plan TEXT NOT NULL,
                currency TEXT NOT NULL, amount BIGINT NOT NULL,
                status TEXT NOT NULL DEFAULT 'paid', created_at TEXT NOT NULL
            );
            CREATE TABLE subscriptions (
                user_id BIGINT PRIMARY KEY, plan TEXT NOT NULL,
                status TEXT NOT NULL, starts_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, telegram_charge_id TEXT NOT NULL,
                auto_renew INTEGER NOT NULL DEFAULT 1,
                last_payment_charge_id TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE telegram_subscription_chains (
                initial_charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL,
                invoice_payload TEXT NOT NULL, plan TEXT NOT NULL,
                currency TEXT NOT NULL, amount BIGINT NOT NULL,
                last_charge_id TEXT NOT NULL, starts_at TEXT NOT NULL,
                expires_at TEXT, auto_renew TEXT NOT NULL DEFAULT 'unknown',
                state TEXT NOT NULL DEFAULT 'unknown', review_reason TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE subscription_cancel_confirmations (
                initial_charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL,
                admin_id BIGINT NOT NULL, created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reviewed_by_admin_id BIGINT, reviewed_at TEXT
            );
            INSERT INTO user_authorization_fences
                (user_id, authorization_version, dispatch_blocked, reason, updated_at)
            VALUES
                (731, 1, 0, 'authorized_restore', '2026-12-25T12:00:00+00:00');
            """
        )
        connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,'paid',?)",
            (
                INITIAL_CHARGE_ID, PAYLOAD, USER_ID, PLAN, CURRENCY, AMOUNT,
                NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,"
            "auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (?,?, 'active',?,?,?,?,?,?)",
            (
                USER_ID, PLAN, STARTS_AT.isoformat(), EXPIRES_AT.isoformat(),
                INITIAL_CHARGE_ID, 1, INITIAL_CHARGE_ID, NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
            "last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?)",
            (
                INITIAL_CHARGE_ID, USER_ID, PAYLOAD, PLAN, CURRENCY, AMOUNT,
                INITIAL_CHARGE_ID, STARTS_AT.isoformat(), EXPIRES_AT.isoformat(),
                NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def cancellation_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "wp-b441-subscription-cancellation.sqlite3"
    _create_database(path)
    monkeypatch.setattr(cancellation, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_HEX)
    monkeypatch.setenv("PAYMENT_WORKFLOW_KEY_VERSION", "V1")
    monkeypatch.setattr(cancellation, "_now", lambda: NOW)
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _one(path: Path, query: str, args: tuple = ()):
    with closing(_connect(path)) as connection:
        return connection.execute(query, args).fetchone()


def _request(
    *,
    actor_id: int = USER_ID,
    actor_kind: CancellationActorKind = CancellationActorKind.USER,
) -> CancellationRequest:
    return CancellationRequest(
        user_id=USER_ID,
        initial_charge_id=INITIAL_CHARGE_ID,
        actor_id=actor_id,
        actor_kind=actor_kind,
    )


def _operation(path: Path):
    return _one(
        path,
        "SELECT status,completed_at,lease_token,attempt_count "
        "FROM external_operations WHERE operation_type=?",
        ("telegram_subscription_auto_renew_cancel",),
    )


def _assert_entitlement_unchanged(path: Path, *, auto_renew: int) -> None:
    subscription = _one(
        path,
        "SELECT auto_renew,expires_at,last_payment_charge_id "
        "FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )
    chain = _one(
        path,
        "SELECT auto_renew,expires_at,last_charge_id,state "
        "FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )
    assert subscription["auto_renew"] == auto_renew
    assert subscription["expires_at"] == EXPIRES_AT.isoformat()
    assert subscription["last_payment_charge_id"] == INITIAL_CHARGE_ID
    assert chain["auto_renew"] == ("disabled" if auto_renew == 0 else "enabled")
    assert chain["expires_at"] == EXPIRES_AT.isoformat()
    assert chain["last_charge_id"] == INITIAL_CHARGE_ID
    assert chain["state"] == "active"
    assert _one(path, "SELECT COUNT(*) FROM payments")[0] == 1


def test_success_commits_running_before_telegram_and_finalizes_atomically(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        operation = _operation(cancellation_db)
        assert operation["status"] == "running"
        assert operation["lease_token"] is not None
        _assert_entitlement_unchanged(cancellation_db, auto_renew=1)
        return True

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.SUCCEEDED
    assert result.expires_at == EXPIRES_AT
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    operation = _operation(cancellation_db)
    assert operation["status"] == "succeeded"
    assert operation["completed_at"] is not None
    assert operation["lease_token"] is None
    _assert_entitlement_unchanged(cancellation_db, auto_renew=0)


def test_new_cancellation_operation_has_stable_subscription_workflow_id(
    cancellation_db: Path,
):
    async def telegram_call(_user, _charge):
        return True

    asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call
        )
    )
    operation = _one(
        cancellation_db,
        "SELECT workflow_id FROM external_operations WHERE operation_type=?",
        ("telegram_subscription_auto_renew_cancel",),
    )
    assert operation["workflow_id"] is not None


def test_legacy_prepared_cancellation_without_workflow_identity_never_dispatches_again(
    cancellation_db: Path,
):
    calls = []

    async def uncertain_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return False

    first = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=uncertain_call
        )
    )
    assert first.status is CancellationResultStatus.UNKNOWN

    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE external_operations SET status='prepared',workflow_id=NULL,"
            "attempt_count=0,fencing_version=0,lease_owner=NULL,lease_token=NULL,"
            "lease_expires_at=NULL,completed_at=NULL WHERE operation_type=?",
            ("telegram_subscription_auto_renew_cancel",),
        )
        connection.commit()

    from external_operation import ExternalOperationIdentityConflict

    with pytest.raises(ExternalOperationIdentityConflict, match="no workflow correlation"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=uncertain_call
            )
        )

    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_false_provider_result_is_unknown_and_does_not_change_local_state(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return False

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.UNKNOWN
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    operation = _operation(cancellation_db)
    assert operation["status"] == "unknown"
    assert operation["completed_at"] is None
    assert operation["lease_token"] is None
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_provider_exception_is_unknown_and_never_automatically_retried(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        raise TimeoutError("simulated provider timeout")

    first = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )
    second = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert first.status is CancellationResultStatus.UNKNOWN
    assert second.status is CancellationResultStatus.UNKNOWN
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    assert _operation(cancellation_db)["status"] == "unknown"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_needs_review_operation_returns_needs_review_without_provider_retry(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return False

    first = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )
    assert first.status is CancellationResultStatus.UNKNOWN

    with closing(_connect(cancellation_db)) as connection:
        updated = connection.execute(
            "UPDATE external_operations SET status='needs_review',"
            "updated_at=? WHERE operation_type=? AND status='unknown'",
            (
                NOW.isoformat(),
                "telegram_subscription_auto_renew_cancel",
            ),
        )
        assert updated.rowcount == 1
        connection.commit()

    second = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert second.status is CancellationResultStatus.NEEDS_REVIEW
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    assert _operation(cancellation_db)["status"] == "needs_review"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def _seed_review_acknowledgement_case(
    path: Path, *, needs_review: bool = True, status: str = "processing"
) -> None:
    async def provider_timeout(_user_id: int, _charge_id: str) -> bool:
        raise TimeoutError("simulated provider timeout")

    asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(actor_id=ADMIN_ID, actor_kind=CancellationActorKind.ADMIN),
            telegram_call=provider_timeout,
        )
    )
    with closing(_connect(path)) as connection:
        if needs_review:
            connection.execute(
                "UPDATE external_operations SET status='needs_review' "
                "WHERE operation_type=?",
                ("telegram_subscription_auto_renew_cancel",),
            )
        connection.execute(
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES (?,?,?,?,?)",
            (INITIAL_CHARGE_ID, USER_ID, ADMIN_ID, NOW.isoformat(), status),
        )
        connection.commit()


def test_operator_acknowledgement_closes_only_exact_needs_review_queue_row(
    cancellation_db: Path,
):
    _seed_review_acknowledgement_case(cancellation_db)

    result = cancellation.acknowledge_chain_cancel_review(
        INITIAL_CHARGE_ID, ADMIN_ID
    )

    assert result is cancellation.CancellationReviewAcknowledgementStatus.ACKNOWLEDGED
    confirmation = _one(
        cancellation_db,
        "SELECT user_id,admin_id,status,reviewed_by_admin_id,reviewed_at "
        "FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )
    assert confirmation["user_id"] == USER_ID
    assert confirmation["admin_id"] == ADMIN_ID
    assert confirmation["status"] == "acknowledged_unresolved"
    assert confirmation["reviewed_by_admin_id"] == ADMIN_ID
    assert confirmation["reviewed_at"] == _db_timestamp(NOW)
    assert _operation(cancellation_db)["status"] == "needs_review"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_operator_acknowledgement_is_idempotent_and_preserves_original_review_time(
    cancellation_db: Path,
):
    _seed_review_acknowledgement_case(cancellation_db)
    first = cancellation.acknowledge_chain_cancel_review(INITIAL_CHARGE_ID, ADMIN_ID)
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE external_operations SET status='succeeded',completed_at=? "
            "WHERE operation_type=?",
            (NOW.isoformat(), "telegram_subscription_auto_renew_cancel"),
        )
        connection.commit()
    second = cancellation.acknowledge_chain_cancel_review(INITIAL_CHARGE_ID, ADMIN_ID)

    assert first is cancellation.CancellationReviewAcknowledgementStatus.ACKNOWLEDGED
    assert second is cancellation.CancellationReviewAcknowledgementStatus.ALREADY_ACKNOWLEDGED
    confirmation = _one(
        cancellation_db,
        "SELECT admin_id,reviewed_by_admin_id,reviewed_at,status "
        "FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )
    assert confirmation["admin_id"] == ADMIN_ID
    assert confirmation["reviewed_by_admin_id"] == ADMIN_ID
    assert confirmation["reviewed_at"] == _db_timestamp(NOW)
    assert confirmation["status"] == "acknowledged_unresolved"


def test_concurrent_operator_acknowledgements_are_idempotent(
    cancellation_db: Path,
):
    _seed_review_acknowledgement_case(cancellation_db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda _index: cancellation.acknowledge_chain_cancel_review(
                INITIAL_CHARGE_ID, ADMIN_ID
            ),
            range(2),
        ))

    assert sorted(result.value for result in results) == [
        "acknowledged",
        "already_acknowledged",
    ]
    confirmation = _one(
        cancellation_db,
        "SELECT COUNT(*),MAX(reviewed_by_admin_id),MAX(reviewed_at) "
        "FROM subscription_cancel_confirmations "
        "WHERE initial_charge_id=? AND status='acknowledged_unresolved'",
        (INITIAL_CHARGE_ID,),
    )
    assert confirmation[0] == 1
    assert confirmation[1] == ADMIN_ID
    assert confirmation[2] == _db_timestamp(NOW)
    assert _operation(cancellation_db)["status"] == "needs_review"


def test_operator_acknowledgement_rejects_unknown_external_operation(
    cancellation_db: Path,
):
    _seed_review_acknowledgement_case(cancellation_db, needs_review=False)

    result = cancellation.acknowledge_chain_cancel_review(
        INITIAL_CHARGE_ID, ADMIN_ID
    )

    assert result is cancellation.CancellationReviewAcknowledgementStatus.CONFLICT
    assert _one(
        cancellation_db,
        "SELECT status FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )["status"] == "processing"
    assert _operation(cancellation_db)["status"] == "unknown"


@pytest.mark.parametrize("reason", ["privacy_revoke", "account_close"])
def test_operator_acknowledgement_is_blocked_by_lifecycle_fence(
    cancellation_db: Path, reason: str,
):
    _seed_review_acknowledgement_case(cancellation_db)
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason=? WHERE user_id=?",
            (reason, USER_ID),
        )
        connection.commit()

    result = cancellation.acknowledge_chain_cancel_review(
        INITIAL_CHARGE_ID, ADMIN_ID
    )

    assert result is cancellation.CancellationReviewAcknowledgementStatus.FENCE_BLOCKED
    assert _one(
        cancellation_db,
        "SELECT status,reviewed_by_admin_id,reviewed_at "
        "FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )["status"] == "processing"
    assert _operation(cancellation_db)["status"] == "needs_review"


def test_operator_acknowledgement_rejects_non_processing_confirmation(
    cancellation_db: Path,
):
    _seed_review_acknowledgement_case(cancellation_db, status="pending")

    result = cancellation.acknowledge_chain_cancel_review(
        INITIAL_CHARGE_ID, ADMIN_ID
    )

    assert result is cancellation.CancellationReviewAcknowledgementStatus.CONFLICT
    assert _one(
        cancellation_db,
        "SELECT status,reviewed_by_admin_id,reviewed_at "
        "FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )["status"] == "pending"


def test_cancellation_of_coroutine_records_unknown_and_reraises(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=telegram_call,
            )
        )

    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    assert _operation(cancellation_db)["status"] == "unknown"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_blocked_authorization_fence_prevents_external_dispatch(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    with pytest.raises(PermissionError, match="authorization fence blocks"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=telegram_call,
            )
        )

    assert calls == []
    assert _one(cancellation_db, "SELECT COUNT(*) FROM external_operations")[0] == 0
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_missing_or_unpaid_exact_chain_does_not_dispatch(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE payments SET status='refunded' WHERE charge_id=?",
            (INITIAL_CHARGE_ID,),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.NOT_FOUND
    assert calls == []
    assert _one(cancellation_db, "SELECT COUNT(*) FROM external_operations")[0] == 0
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_successful_replay_is_already_disabled_without_second_provider_call(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    first = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )
    second = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert first.status is CancellationResultStatus.SUCCEEDED
    assert second.status is CancellationResultStatus.ALREADY_DISABLED
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    assert _operation(cancellation_db)["status"] == "succeeded"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=0)


def test_admin_and_user_cancellation_share_same_operation_identity(
    cancellation_db: Path,
):
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    user_result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )
    admin_result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(actor_id=ADMIN_ID, actor_kind=CancellationActorKind.ADMIN),
            telegram_call=telegram_call,
        )
    )

    assert user_result.status is CancellationResultStatus.SUCCEEDED
    assert admin_result.status is CancellationResultStatus.ALREADY_DISABLED
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    assert _one(cancellation_db, "SELECT COUNT(*) FROM external_operations")[0] == 1


def test_fence_blocked_after_provider_success_still_allows_narrow_local_finalization(
    cancellation_db: Path,
):
    async def telegram_call(user_id: int, charge_id: str) -> bool:
        with closing(_connect(cancellation_db)) as connection:
            connection.execute(
                "UPDATE user_authorization_fences SET authorization_version=2,"
                "dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
                (USER_ID,),
            )
            connection.commit()
        return True

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.SUCCEEDED
    fence = _one(
        cancellation_db,
        "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
        (USER_ID,),
    )
    assert tuple(fence) == (1, "privacy_revoke")
    _assert_entitlement_unchanged(cancellation_db, auto_renew=0)


def test_t3_failure_rolls_back_local_state_and_quarantines_operation_without_retry(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_subscription_auto_renew_disable
            BEFORE UPDATE OF auto_renew ON subscriptions
            WHEN NEW.auto_renew=0
            BEGIN
                SELECT RAISE(ABORT, 'forced T3 failure');
            END;
            """
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    with pytest.raises(sqlite3.IntegrityError, match="forced T3 failure"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=telegram_call,
            )
        )

    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    assert _operation(cancellation_db)["status"] == "needs_review"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)

    replay = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )
    assert replay.status is CancellationResultStatus.NEEDS_REVIEW
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]


def test_quarantine_storage_failure_keeps_running_no_retry_fence(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.executescript(
            """
            CREATE TRIGGER reject_subscription_auto_renew_disable
            BEFORE UPDATE OF auto_renew ON subscriptions
            WHEN NEW.auto_renew=0
            BEGIN
                SELECT RAISE(ABORT, 'forced T3 failure');
            END;
            CREATE TRIGGER reject_operation_quarantine
            BEFORE UPDATE OF status ON external_operations
            WHEN NEW.status='needs_review'
            BEGIN
                SELECT RAISE(ABORT, 'forced quarantine failure');
            END;
            """
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    with pytest.raises(sqlite3.IntegrityError, match="forced T3 failure"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=telegram_call,
            )
        )

    assert _operation(cancellation_db)["status"] == "running"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)

    replay = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )
    assert replay.status is CancellationResultStatus.IN_PROGRESS
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]


def test_chain_change_between_t2_and_t3_fails_closed(
    cancellation_db: Path,
):
    async def telegram_call(user_id: int, charge_id: str) -> bool:
        with closing(_connect(cancellation_db)) as connection:
            connection.execute(
                "UPDATE telegram_subscription_chains SET last_charge_id=? "
                "WHERE initial_charge_id=?",
                ("newer-charge", INITIAL_CHARGE_ID),
            )
            connection.execute(
                "UPDATE subscriptions SET last_payment_charge_id=? WHERE user_id=?",
                ("newer-charge", USER_ID),
            )
            connection.commit()
        return True

    with pytest.raises(RuntimeError, match="snapshot changed"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=telegram_call,
            )
        )

    assert _operation(cancellation_db)["status"] == "needs_review"
    assert _one(
        cancellation_db,
        "SELECT auto_renew FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )[0] == 1
    assert _one(
        cancellation_db,
        "SELECT auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )[0] == "enabled"
    assert _one(cancellation_db, "SELECT COUNT(*) FROM payments")[0] == 1


def test_request_validation_rejects_another_users_user_actor():
    with pytest.raises(ValueError, match="must match the subscription owner"):
        CancellationRequest(
            user_id=USER_ID,
            initial_charge_id=INITIAL_CHARGE_ID,
            actor_id=ADMIN_ID,
            actor_kind=CancellationActorKind.USER,
        )


def test_actor_identity_is_not_stored_as_plaintext_in_operation_audit(
    cancellation_db: Path,
):
    async def telegram_call(user_id: int, charge_id: str) -> bool:
        return True

    asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(actor_id=ADMIN_ID, actor_kind=CancellationActorKind.ADMIN),
            telegram_call=telegram_call,
        )
    )

    audit = _one(
        cancellation_db,
        "SELECT actor_ref_hash FROM external_operation_audit_events LIMIT 1",
    )
    assert audit is not None
    assert audit["actor_ref_hash"] is not None
    assert str(ADMIN_ID) not in audit["actor_ref_hash"]



def test_chain_identity_change_between_reservation_and_claim_blocks_telegram_dispatch(
    cancellation_db: Path, monkeypatch: pytest.MonkeyPatch,
):
    original_claim = cancellation._claim
    calls = []

    def mutate_chain_then_claim(request, keyring, operation_id, expected_snapshot):
        with closing(_connect(cancellation_db)) as connection:
            connection.execute(
                "UPDATE telegram_subscription_chains SET last_charge_id=? "
                "WHERE initial_charge_id=?",
                ("renewed-charge-after-reservation", INITIAL_CHARGE_ID),
            )
            connection.execute(
                "UPDATE subscriptions SET last_payment_charge_id=? WHERE user_id=?",
                ("renewed-charge-after-reservation", USER_ID),
            )
            connection.commit()
        return original_claim(request, keyring, operation_id, expected_snapshot)

    monkeypatch.setattr(cancellation, "_claim", mutate_chain_then_claim)

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    from external_operation import ExternalOperationIdentityConflict

    with pytest.raises(
        ExternalOperationIdentityConflict,
        match="changed between cancellation reservation and claim",
    ):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(), telegram_call=telegram_call,
            )
        )

    assert calls == []
    assert _operation(cancellation_db)["status"] == "prepared"
    subscription = _one(
        cancellation_db,
        "SELECT auto_renew,last_payment_charge_id FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )
    assert subscription["auto_renew"] == 1
    assert subscription["last_payment_charge_id"] == "renewed-charge-after-reservation"



def test_expired_running_cancellation_becomes_unknown_without_redispatch(
    cancellation_db: Path, monkeypatch: pytest.MonkeyPatch,
):
    keyring = cancellation.load_payment_hmac_keyring()
    record, snapshot = cancellation._reserve(_request(), keyring)
    assert record is not None
    assert snapshot is not None
    claimed = cancellation._claim(_request(), keyring, record.envelope.operation_id, snapshot)
    assert claimed is not None
    current, lease = claimed
    assert lease is not None
    assert _operation(cancellation_db)["status"] == "running"

    monkeypatch.setattr(
        cancellation, "_now", lambda: NOW + timedelta(minutes=6)
    )
    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.UNKNOWN
    assert calls == []
    assert _operation(cancellation_db)["status"] == "unknown"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)



def test_running_cancellation_without_lease_expiry_is_quarantined(
    cancellation_db: Path,
):
    keyring = cancellation.load_payment_hmac_keyring()
    record, snapshot = cancellation._reserve(_request(), keyring)
    assert record is not None
    assert snapshot is not None
    claimed = cancellation._claim(_request(), keyring, record.envelope.operation_id, snapshot)
    assert claimed is not None
    current, lease = claimed
    assert lease is not None

    with closing(_connect(cancellation_db)) as connection:
        # Simulate damaged persisted metadata despite the production CHECK constraint.
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute(
            "UPDATE external_operations SET lease_expires_at=NULL WHERE operation_type=?",
            ("telegram_subscription_auto_renew_cancel",),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.NEEDS_REVIEW
    assert calls == []
    assert _operation(cancellation_db)["status"] == "needs_review"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_cancellation_is_blocked_while_same_chain_refund_is_unknown(
    cancellation_db: Path,
):
    from payment_hmac_keyring import load_payment_hmac_keyring
    from uuid import uuid4

    workflow_id = load_payment_hmac_keyring().workflow_id(
        key_version="V1",
        purpose="subscription-chain",
        user_id=USER_ID,
        reference=INITIAL_CHARGE_ID,
    )
    operation_id = str(uuid4())
    with closing(sqlite3.connect(cancellation_db)) as connection:
        connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) "
            "VALUES (?,'payment','telegram_star_payment_refund','telegram',?,"
            "NULL,?,'hmac-sha256-v1','V1',?,1,?,'unknown',1,1,NULL,NULL,NULL,?,?,?,NULL)",
            (
                operation_id, USER_ID, "c" * 64, "d" * 64, str(workflow_id),
                NOW.isoformat(), NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.commit()

    async def forbidden_telegram_call(_user_id: int, _charge_id: str) -> bool:
        pytest.fail("cancellation must not dispatch while refund is unresolved")

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=forbidden_telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.NEEDS_REVIEW
    # T1 may leave a PREPARED cancellation record, but T2 must not claim it
    # or call Telegram while the refund operation remains unresolved.
    assert _operation(cancellation_db)["status"] == "prepared"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)


def test_cancellation_does_not_dispatch_when_legacy_chain_payment_is_refund_pending(
    cancellation_db: Path,
):
    with closing(sqlite3.connect(cancellation_db)) as connection:
        connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,'refund_pending',?)",
            (
                "legacy-pending-renewal", PAYLOAD, USER_ID, PLAN, CURRENCY,
                AMOUNT, NOW.isoformat(),
            ),
        )
        connection.commit()

    async def forbidden_telegram_call(_user_id: int, _charge_id: str) -> bool:
        pytest.fail("cancellation must not dispatch while a chain payment is refund_pending")

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(), telegram_call=forbidden_telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.NOT_FOUND
    assert _operation(cancellation_db) is None
    assert _one(
        cancellation_db,
        "SELECT status FROM payments WHERE charge_id='legacy-pending-renewal'",
    )["status"] == "refund_pending"
    assert _one(
        cancellation_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )["auto_renew"] == 1
    assert _one(
        cancellation_db,
        "SELECT auto_renew,state FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )[:] == ("enabled", "active")



def test_account_close_actor_can_disable_renewal_while_account_fence_is_blocked(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='account_close' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        fence = _one(
            cancellation_db,
            "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
            (USER_ID,),
        )
        assert fence["dispatch_blocked"] == 1
        assert fence["reason"] == "account_close"
        return True

    result = asyncio.run(
        cancellation.execute_subscription_cancellation(
            _request(actor_kind=CancellationActorKind.ACCOUNT_CLOSE),
            telegram_call=telegram_call,
        )
    )

    assert result.status is CancellationResultStatus.SUCCEEDED
    assert calls == [(USER_ID, INITIAL_CHARGE_ID)]
    fence = _one(
        cancellation_db,
        "SELECT authorization_version,dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
        (USER_ID,),
    )
    assert fence["dispatch_blocked"] == 1
    assert fence["reason"] == "account_close"
    _assert_entitlement_unchanged(cancellation_db, auto_renew=0)


def test_regular_user_cancellation_cannot_bypass_account_close_fence(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='account_close' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    with pytest.raises(PermissionError, match="authorization fence"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(actor_kind=CancellationActorKind.USER),
                telegram_call=telegram_call,
            )
        )

    assert calls == []
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)



def test_account_close_actor_cannot_use_a_different_blocked_fence_reason(
    cancellation_db: Path,
):
    with closing(_connect(cancellation_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id: int, charge_id: str) -> bool:
        calls.append((user_id, charge_id))
        return True

    with pytest.raises(PermissionError, match="requires the ACCOUNT_CLOSE fence"):
        asyncio.run(
            cancellation.execute_subscription_cancellation(
                _request(actor_kind=CancellationActorKind.ACCOUNT_CLOSE),
                telegram_call=telegram_call,
            )
        )

    assert calls == []
    _assert_entitlement_unchanged(cancellation_db, auto_renew=1)
