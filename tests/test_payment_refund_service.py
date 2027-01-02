from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

import payment_refund_service as refunds
from payment_refund_service import (
    RefundRequest,
    RefundResultStatus,
)


USER_ID = 731
ADMIN_ID = 9001
CHARGE_ID = "telegram-refund-test-charge"
PAYLOAD = "ab:helper:731:wp-b442-test"
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
KEY_HEX = "33" * 32


def _create_database(path: Path, *, payment_status="paid", plan="helper", with_chain=True):
    connection = sqlite3.connect(path)
    try:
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
            CREATE TABLE confirmed_payment_reviews (
                charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL,
                payload TEXT NOT NULL, currency TEXT NOT NULL, amount BIGINT NOT NULL,
                is_recurring INTEGER NOT NULL, is_first_recurring INTEGER,
                expires_at TEXT, reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'needs_review', created_at TEXT NOT NULL,
                resolved_at TEXT
            );
            CREATE TABLE telegram_payment_events (
                charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL,
                payload TEXT NOT NULL, currency TEXT NOT NULL, amount BIGINT NOT NULL,
                is_recurring INTEGER NOT NULL, is_first_recurring INTEGER,
                expires_at TEXT, status TEXT NOT NULL DEFAULT 'received',
                failure_reason TEXT, received_at TEXT NOT NULL, processed_at TEXT
            );
            INSERT INTO user_authorization_fences
                (user_id,authorization_version,dispatch_blocked,reason,updated_at)
            VALUES (731,1,0,'authorized_restore','2026-12-27T12:00:00+00:00');
            """
        )
        connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                CHARGE_ID, PAYLOAD, USER_ID, plan, "XTR", 100,
                payment_status, NOW.isoformat(),
            ),
        )
        if with_chain:
            connection.execute(
                "INSERT INTO subscriptions "
                "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,"
                "auto_renew,last_payment_charge_id,updated_at) "
                "VALUES (?,?, 'active',?,?,?,?,?,?)",
                (
                    USER_ID, plan, NOW.isoformat(), "2027-01-27T12:00:00+00:00",
                    CHARGE_ID, 0, CHARGE_ID, NOW.isoformat(),
                ),
            )
            connection.execute(
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
                "last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,'disabled','active',?,?)",
                (
                    CHARGE_ID, USER_ID, PAYLOAD, plan, "XTR", 100, CHARGE_ID,
                    NOW.isoformat(), "2027-01-27T12:00:00+00:00",
                    NOW.isoformat(), NOW.isoformat(),
                ),
            )
        connection.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,reason,created_at) "
            "VALUES (?,?,?,?,?,0,'test review',?)",
            (CHARGE_ID, USER_ID, PAYLOAD, "XTR", 100, NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,received_at) "
            "VALUES (?,?,?,?,?,0,?)",
            (CHARGE_ID, USER_ID, PAYLOAD, "XTR", 100, NOW.isoformat()),
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def refund_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "wp-b442-payment-refund.sqlite3"
    _create_database(path)
    monkeypatch.setattr(refunds, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_HEX)
    monkeypatch.setenv("PAYMENT_WORKFLOW_KEY_VERSION", "V1")
    monkeypatch.setattr(refunds, "_now", lambda: NOW)
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _one(path: Path, query: str, args: tuple = ()):
    with closing(_connect(path)) as connection:
        return connection.execute(query, args).fetchone()


def _request() -> RefundRequest:
    return RefundRequest(user_id=USER_ID, charge_id=CHARGE_ID, actor_id=ADMIN_ID)


def test_confirmed_provider_refund_finalizes_ledger_and_operation_atomically(
    refund_db: Path,
):
    calls = []

    async def telegram_call(user_id, charge_id):
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert calls == [(USER_ID, CHARGE_ID)]
    assert _one(refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,))["status"] == "refunded"
    assert _one(refund_db, "SELECT status,auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,))["status"] == "cancelled"
    assert _one(refund_db, "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?", (CHARGE_ID,))["status"] == "resolved"
    assert _one(refund_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?", (CHARGE_ID,))["status"] == "processed"
    assert _one(refund_db, "SELECT state FROM telegram_subscription_chains WHERE initial_charge_id=?", (CHARGE_ID,))["state"] == "review_required"
    operation = _one(
        refund_db,
        "SELECT status,workflow_id FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )
    assert operation["status"] == "succeeded"
    from payment_hmac_keyring import load_payment_hmac_keyring
    expected_workflow_id = load_payment_hmac_keyring().workflow_id(
        key_version="V1",
        purpose="subscription-chain",
        user_id=USER_ID,
        reference=CHARGE_ID,
    )
    assert operation["workflow_id"] == str(expected_workflow_id)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("fingerprint_schema_version", 2),
        ("workflow_id", str(uuid4())),
    ],
)
def test_refunded_replay_requires_exact_operation_fingerprint_and_workflow(
    refund_db: Path, column: str, value,
):
    async def successful_call(_user_id, _charge_id):
        return True

    first = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=successful_call)
    )
    assert first.status is RefundResultStatus.SUCCEEDED

    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute(
            f"UPDATE external_operations SET {column}=? WHERE operation_type=?",
            (value, "telegram_star_payment_refund"),
        )
        connection.commit()

    async def forbidden_provider_call(_user_id, _charge_id):
        pytest.fail("refunded replay must never call Telegram again")

    replay = asyncio.run(
        refunds.execute_payment_refund(
            _request(), telegram_call=forbidden_provider_call
        )
    )
    assert replay.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refunded"


def test_concurrent_refund_commands_share_one_running_external_operation(
    refund_db: Path,
):
    async def scenario():
        calls = []
        provider_started = asyncio.Event()
        release_provider = asyncio.Event()

        async def telegram_call(user_id, charge_id):
            calls.append((user_id, charge_id))
            provider_started.set()
            await release_provider.wait()
            return True

        first_task = asyncio.create_task(
            refunds.execute_payment_refund(
                _request(), telegram_call=telegram_call
            )
        )
        await provider_started.wait()

        second = await refunds.execute_payment_refund(
            _request(), telegram_call=telegram_call
        )
        assert second.status is RefundResultStatus.IN_PROGRESS
        assert calls == [(USER_ID, CHARGE_ID)]

        release_provider.set()
        first = await first_task
        assert first.status is RefundResultStatus.SUCCEEDED
        assert calls == [(USER_ID, CHARGE_ID)]

    asyncio.run(scenario())


def test_confirmed_refund_finalizes_even_if_dispatch_fence_blocks_after_provider_success(
    refund_db: Path,
):
    async def telegram_call(user_id, charge_id):
        with closing(sqlite3.connect(refund_db)) as connection:
            connection.execute(
                "UPDATE user_authorization_fences SET dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
                (user_id,),
            )
            connection.commit()
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refunded"
    assert _one(
        refund_db, "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
        (USER_ID,),
    )["dispatch_blocked"] == 1


def test_uncertain_provider_result_is_unknown_and_never_retried(
    refund_db: Path,
):
    calls = []

    async def telegram_call(user_id, charge_id):
        calls.append((user_id, charge_id))
        return False

    first = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )
    second = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert first.status is RefundResultStatus.UNKNOWN
    assert second.status is RefundResultStatus.UNKNOWN
    assert calls == [(USER_ID, CHARGE_ID)]
    assert _one(refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,))["status"] == "refund_pending"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "unknown"


def test_unknown_refund_reconciles_only_from_exact_positive_history_evidence(
    refund_db: Path,
):
    async def telegram_call(user_id, charge_id):
        return False

    first = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )
    assert first.status is RefundResultStatus.UNKNOWN

    result = refunds.reconcile_confirmed_payment_refund(
        _request(),
        transaction_id=CHARGE_ID,
        receiver_user_id=USER_ID,
        pages_fetched=1,
        query_complete=True,
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert _one(refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,))["status"] == "refunded"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "succeeded"


@pytest.mark.parametrize(
    "evidence",
    [
        {"transaction_id": "different-charge", "receiver_user_id": USER_ID, "pages_fetched": 1, "query_complete": True},
        {"transaction_id": CHARGE_ID, "receiver_user_id": USER_ID + 1, "pages_fetched": 1, "query_complete": True},
        {"transaction_id": CHARGE_ID, "receiver_user_id": USER_ID, "pages_fetched": 1, "query_complete": False},
    ],
)
def test_inexact_or_incomplete_history_cannot_confirm_refund(
    refund_db: Path, evidence,
):
    async def telegram_call(user_id, charge_id):
        return False

    asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )
    result = refunds.reconcile_confirmed_payment_refund(_request(), **evidence)

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,))["status"] == "refund_pending"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "unknown"


def test_exact_history_evidence_can_resolve_needs_review_after_atomic_finalize_failure(
    refund_db: Path,
):
    async def telegram_call(user_id, charge_id):
        with closing(sqlite3.connect(refund_db)) as connection:
            connection.execute(
                "CREATE TRIGGER reject_refund_chain BEFORE UPDATE ON telegram_subscription_chains "
                "BEGIN SELECT RAISE(ABORT, 'injected chain update failure'); END"
            )
            connection.commit()
        return True

    first = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )
    assert first.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refund_pending"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "needs_review"

    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute("DROP TRIGGER reject_refund_chain")
        connection.commit()

    result = refunds.reconcile_confirmed_payment_refund(
        _request(),
        transaction_id=CHARGE_ID,
        receiver_user_id=USER_ID,
        pages_fetched=1,
        query_complete=True,
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refunded"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "succeeded"


def test_legacy_refund_pending_without_operation_is_manual_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    path = tmp_path / "legacy-refund-pending.sqlite3"
    _create_database(path, payment_status="refund_pending")
    monkeypatch.setattr(refunds, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_HEX)
    monkeypatch.setenv("PAYMENT_WORKFLOW_KEY_VERSION", "V1")
    monkeypatch.setattr(refunds, "_now", lambda: NOW)
    calls = []

    async def telegram_call(user_id, charge_id):
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert calls == []
    assert _one(path, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,))["status"] == "refund_pending"
    assert _one(path, "SELECT COUNT(*) AS n FROM external_operations")["n"] == 0


def test_refunding_intermediate_renewal_preserves_newer_active_entitlement(
    refund_db: Path,
):
    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute(
            "UPDATE telegram_subscription_chains "
            "SET initial_charge_id='initial-charge',last_charge_id='latest-charge',"
            "auto_renew='enabled' "
            "WHERE initial_charge_id=?",
            (CHARGE_ID,),
        )
        connection.execute(
            "INSERT INTO payments VALUES "
            "('initial-charge',?,731,'helper','XTR',100,'paid',?)",
            (PAYLOAD, NOW.isoformat()),
        )
        connection.execute(
            "UPDATE subscriptions SET last_payment_charge_id='latest-charge',auto_renew=1 WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    async def telegram_call(user_id, charge_id):
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    subscription = _one(
        refund_db, "SELECT status,auto_renew,last_payment_charge_id FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )
    assert subscription["status"] == "active"
    assert subscription["auto_renew"] == 1
    assert subscription["last_payment_charge_id"] == "latest-charge"
    chain = _one(
        refund_db,
        "SELECT state,last_charge_id FROM telegram_subscription_chains WHERE initial_charge_id='initial-charge'",
    )
    assert chain["state"] == "review_required"
    assert chain["last_charge_id"] == "latest-charge"


def test_unmatched_payment_uses_refund_only_workflow_and_never_creates_entitlement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    path = tmp_path / "unmatched-refund.sqlite3"
    _create_database(path, plan="unmatched", with_chain=False)
    monkeypatch.setattr(refunds, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_HEX)
    monkeypatch.setenv("PAYMENT_WORKFLOW_KEY_VERSION", "V1")
    monkeypatch.setattr(refunds, "_now", lambda: NOW)

    async def telegram_call(user_id, charge_id):
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert _one(path, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,))["status"] == "refunded"
    assert _one(path, "SELECT COUNT(*) AS n FROM subscriptions")["n"] == 0
    operation = _one(
        path,
        "SELECT workflow_id FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )
    assert operation["workflow_id"] is not None


def test_unmatched_refund_never_mutates_a_subscription_with_colliding_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    path = tmp_path / "unmatched-colliding-payload.sqlite3"
    _create_database(path, plan="unmatched", with_chain=False)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO payments VALUES "
            "('initial-helper-charge',?,731,'helper','XTR',100,'paid',?)",
            (PAYLOAD, NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO subscriptions VALUES "
            "(731,'helper','active',?,?, 'initial-helper-charge',1,"
            "'telegram-refund-test-charge',?)",
            (NOW.isoformat(), "2027-01-27T12:00:00+00:00", NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
            "last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES ('initial-helper-charge',731,?,'helper','XTR',100,"
            "'initial-helper-charge',?,?,'enabled','active',?,?)",
            (
                PAYLOAD, NOW.isoformat(), "2027-01-27T12:00:00+00:00",
                NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.commit()
    monkeypatch.setattr(refunds, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_HEX)
    monkeypatch.setenv("PAYMENT_WORKFLOW_KEY_VERSION", "V1")
    monkeypatch.setattr(refunds, "_now", lambda: NOW)

    async def telegram_call(user_id, charge_id):
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    subscription = _one(
        path, "SELECT status,auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )
    assert subscription["status"] == "active"
    assert subscription["auto_renew"] == 1
    assert _one(
        path,
        "SELECT state FROM telegram_subscription_chains WHERE initial_charge_id=?",
        ("initial-helper-charge",),
    )["state"] == "active"


def test_ambiguous_subscription_chain_never_dispatches_refund(
    refund_db: Path,
):
    with closing(_connect(refund_db)) as connection:
        connection.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
            "last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?)",
            (
                "another-initial", USER_ID, PAYLOAD, "helper", "XTR", 100,
                "another-initial", NOW.isoformat(), "2027-01-27T12:00:00+00:00",
                NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id, charge_id):
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert calls == []
    assert _one(
        refund_db, "SELECT COUNT(*) AS n FROM external_operations"
    )["n"] == 0

def test_refund_service_fails_closed_when_postgres_adapter_is_not_available(monkeypatch):
    monkeypatch.setattr(refunds, "_backend", lambda: "postgres")

    with pytest.raises(
        RuntimeError,
        match="payment refund currently requires the approved SQLite adapter",
    ):
        refunds._connection_factory()


def test_expired_running_refund_recovers_from_exact_history_after_review_write_failure(
    refund_db: Path, monkeypatch: pytest.MonkeyPatch,
):
    async def telegram_call(user_id, charge_id):
        with closing(sqlite3.connect(refund_db)) as connection:
            connection.executescript(
                """
                CREATE TRIGGER reject_refund_chain BEFORE UPDATE ON telegram_subscription_chains
                BEGIN SELECT RAISE(ABORT, 'injected chain update failure'); END;
                CREATE TRIGGER reject_refund_needs_review
                BEFORE UPDATE OF status ON external_operations
                WHEN NEW.status='needs_review'
                BEGIN SELECT RAISE(ABORT, 'injected review write failure'); END;
                """
            )
            connection.commit()
        return True

    first = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )
    assert first.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "running"

    with closing(sqlite3.connect(refund_db)) as connection:
        connection.executescript(
            "DROP TRIGGER reject_refund_chain; DROP TRIGGER reject_refund_needs_review;"
        )
        connection.commit()

    monkeypatch.setattr(refunds, "_now", lambda: NOW + timedelta(minutes=6))
    result = refunds.reconcile_confirmed_payment_refund(
        _request(),
        transaction_id=CHARGE_ID,
        receiver_user_id=USER_ID,
        pages_fetched=1,
        query_complete=True,
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refunded"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "succeeded"


def test_exact_history_does_not_expire_a_live_running_refund_lease(refund_db: Path):
    keyring = refunds.load_payment_hmac_keyring()
    status, reservation = refunds._reserve(_request(), keyring)
    assert status is RefundResultStatus.IN_PROGRESS
    assert reservation is not None

    result = refunds.reconcile_confirmed_payment_refund(
        _request(),
        transaction_id=CHARGE_ID,
        receiver_user_id=USER_ID,
        pages_fetched=1,
        query_complete=True,
    )

    assert result.status is RefundResultStatus.IN_PROGRESS
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refund_pending"
    assert _one(
        refund_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        ("telegram_star_payment_refund",),
    )["status"] == "running"



def test_refund_is_blocked_while_same_chain_cancellation_is_unknown(
    refund_db: Path,
):
    from payment_hmac_keyring import load_payment_hmac_keyring

    workflow_id = load_payment_hmac_keyring().workflow_id(
        key_version="V1",
        purpose="subscription-chain",
        user_id=USER_ID,
        reference=CHARGE_ID,
    )
    operation_id = str(uuid4())
    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) "
            "VALUES (?,'payment','telegram_subscription_auto_renew_cancel','telegram',?,"
            "NULL,?,'hmac-sha256-v1','V1',?,1,?,'unknown',1,1,NULL,NULL,NULL,?,?,?,NULL)",
            (
                operation_id, USER_ID, "a" * 64, "b" * 64, str(workflow_id),
                NOW.isoformat(), NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.commit()

    async def forbidden_telegram_call(_user_id, _charge_id):
        pytest.fail("refund must not dispatch while cancellation is unresolved")

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=forbidden_telegram_call)
    )

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "paid"


def test_refund_is_blocked_by_legacy_cancellation_alias_without_workflow_id(
    refund_db: Path,
):
    from payment_hmac_keyring import load_payment_hmac_keyring

    keyring = load_payment_hmac_keyring()
    aliases = keyring.payment_identity_aliases(
        user_id=USER_ID,
        provider="telegram",
        operation_type="telegram_subscription_auto_renew_cancel",
        reference_kind="telegram_subscription_chain_cancel",
        provider_reference=CHARGE_ID,
    )
    operation_id = str(uuid4())
    alias = aliases[0]
    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) "
            "VALUES (?,'payment','telegram_subscription_auto_renew_cancel','telegram',?,"
            "NULL,?,?,?,?,1,NULL,'prepared',0,0,NULL,NULL,NULL,?,?,?,NULL)",
            (
                operation_id, USER_ID, alias.external_reference_hash,
                alias.reference_algorithm_version, alias.reference_key_version,
                "e" * 64, NOW.isoformat(), NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO external_operation_identity_aliases "
            "(domain,user_id,provider,operation_type,external_reference_hash,"
            "reference_algorithm_version,reference_key_version,operation_id,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                alias.external_reference_hash, alias.reference_algorithm_version,
                alias.reference_key_version, operation_id, NOW.isoformat(),
            ),
        )
        connection.commit()

    async def forbidden_telegram_call(_user_id, _charge_id):
        pytest.fail("refund must not dispatch around a legacy cancellation operation")

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=forbidden_telegram_call)
    )

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "paid"


def test_refund_is_allowed_after_same_chain_cancellation_succeeded(refund_db: Path):
    from payment_hmac_keyring import load_payment_hmac_keyring

    keyring = load_payment_hmac_keyring()
    cancellation_identity = keyring.active_payment_identity(
        user_id=USER_ID,
        provider="telegram",
        operation_type=refunds._CANCEL_OPERATION_TYPE,
        reference_kind=refunds._CANCEL_REFERENCE_KIND,
        provider_reference=CHARGE_ID,
    )
    expected_cancellation_fingerprint = refunds.build_payment_operation_fingerprint(
        schema=refunds._CANCEL_FINGERPRINT_SCHEMA,
        operation_type=refunds._CANCEL_OPERATION_TYPE,
        user_id=USER_ID,
        provider="telegram",
        parameters={
            "plan_code": "helper",
            "currency_code": "XTR",
            "amount_units": 100,
        },
    )
    workflow_id = load_payment_hmac_keyring().workflow_id(
        key_version="V1",
        purpose="subscription-chain",
        user_id=USER_ID,
        reference=CHARGE_ID,
    )
    operation_id = str(uuid4())
    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) "
            "VALUES (?,'payment','telegram_subscription_auto_renew_cancel','telegram',?,"
            "NULL,?,?,?, ?,1,?,'succeeded',1,1,NULL,NULL,NULL,?,?,?,?)",
            (
                operation_id, USER_ID, cancellation_identity.external_reference_hash,
                cancellation_identity.reference_algorithm_version,
                cancellation_identity.reference_key_version,
                expected_cancellation_fingerprint.value,
                str(workflow_id), NOW.isoformat(), NOW.isoformat(),
                NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.commit()

    calls = []

    async def successful_telegram_call(user_id, charge_id):
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(
            _request(), telegram_call=successful_telegram_call
        )
    )

    assert result.status is RefundResultStatus.SUCCEEDED
    assert calls == [(USER_ID, CHARGE_ID)]
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "refunded"


def test_refund_rejects_succeeded_cancellation_with_conflicting_fingerprint(
    refund_db: Path,
):
    from payment_hmac_keyring import load_payment_hmac_keyring

    keyring = load_payment_hmac_keyring()
    workflow_id = keyring.workflow_id(
        key_version="V1",
        purpose="subscription-chain",
        user_id=USER_ID,
        reference=CHARGE_ID,
    )
    aliases = keyring.payment_identity_aliases(
        user_id=USER_ID,
        provider="telegram",
        operation_type="telegram_subscription_auto_renew_cancel",
        reference_kind="telegram_subscription_chain_cancel",
        provider_reference=CHARGE_ID,
    )
    alias = aliases[0]
    operation_id = str(uuid4())
    with closing(sqlite3.connect(refund_db)) as connection:
        connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) "
            "VALUES (?,'payment','telegram_subscription_auto_renew_cancel','telegram',?,"
            "NULL,?,?,?,?,1,?,'succeeded',1,1,NULL,NULL,NULL,?,?,?,?)",
            (
                operation_id, USER_ID, alias.external_reference_hash,
                alias.reference_algorithm_version, alias.reference_key_version,
                "e" * 64, str(workflow_id), NOW.isoformat(), NOW.isoformat(),
                NOW.isoformat(), NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO external_operation_identity_aliases "
            "(domain,user_id,provider,operation_type,external_reference_hash,"
            "reference_algorithm_version,reference_key_version,operation_id,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                alias.external_reference_hash, alias.reference_algorithm_version,
                alias.reference_key_version, operation_id, NOW.isoformat(),
            ),
        )
        connection.commit()

    async def forbidden_telegram_call(_user_id, _charge_id):
        pytest.fail("refund must not trust a succeeded operation with a conflicting fingerprint")

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=forbidden_telegram_call)
    )

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "paid"

@pytest.mark.parametrize("provider_auto_renew", ["enabled", "unknown"])
def test_current_chain_refund_is_blocked_when_provider_auto_renew_is_not_confirmed_disabled(
    refund_db: Path, provider_auto_renew: str,
):
    # Simulate local subscription state drifting from the provider-chain ledger:
    # the subscription flag says disabled, but provider-chain state is not disabled.
    with closing(_connect(refund_db)) as connection:
        connection.execute(
            "UPDATE subscriptions SET auto_renew=0 WHERE user_id=?",
            (USER_ID,),
        )
        connection.execute(
            "UPDATE telegram_subscription_chains SET auto_renew=? WHERE initial_charge_id=?",
            (provider_auto_renew, CHARGE_ID),
        )
        connection.commit()

    calls = []

    async def telegram_call(user_id, charge_id):
        calls.append((user_id, charge_id))
        return True

    result = asyncio.run(
        refunds.execute_payment_refund(_request(), telegram_call=telegram_call)
    )

    assert result.status is RefundResultStatus.NEEDS_REVIEW
    assert calls == []
    assert _one(
        refund_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_ID,)
    )["status"] == "paid"
    assert _one(
        refund_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )["auto_renew"] == 0
    assert _one(
        refund_db, "SELECT auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (CHARGE_ID,),
    )["auto_renew"] == provider_auto_renew
    assert _one(
        refund_db, "SELECT COUNT(*) AS n FROM external_operations"
    )["n"] == 0
