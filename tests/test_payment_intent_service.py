"""WP-B2 payment intent and durable invoice-operation tests.

All SQL setup is confined to a temporary SQLite database owned by pytest.
No production, developer, or configured application database is opened.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

import payment_intent_service as payment_service
from external_operation import (
    ExternalOperationIdentityConflict,
    ExternalOperationLeaseError,
    ExternalOperationStatus,
    ExternalOperationUnknown,
)
from user_authorization_fence import AuthorizationFenceConflict


USER_ID = 731
PLAN = "premium"
AMOUNT = 250
PAYLOAD = "ab:premium:731:test-operation-0001"
PERIOD_DAYS = 30
CONSENT_VERSION = "recurring-v1"
CONSENT_HASH = "a" * 64
CONSENT_ACTION_ID = "callback-query-731"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
KEY_V1 = "11" * 32
KEY_V2 = "22" * 32


def _create_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        schema_path = (
            Path(__file__).resolve().parents[1]
            / "migrations"
            / "sqlite_external_operation_schema_v1.sql"
        )
        connection.executescript(schema_path.read_text(encoding="utf-8"))
        connection.executescript(
            """
            CREATE TABLE payment_intents (
                payload TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                plan TEXT NOT NULL,
                currency TEXT NOT NULL,
                amount BIGINT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                checkout_claimed_at TEXT,
                checkout_query_id TEXT,
                recurring_consent_version TEXT,
                recurring_consent_text_hash TEXT,
                recurring_consent_accepted_at TEXT,
                recurring_consent_action_id TEXT,
                recurring_consent_period_days BIGINT
            );
            CREATE TABLE subscriptions (
                user_id BIGINT PRIMARY KEY,
                plan TEXT NOT NULL,
                status TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                telegram_charge_id TEXT NOT NULL,
                auto_renew INTEGER NOT NULL DEFAULT 1,
                last_payment_charge_id TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            INSERT INTO user_authorization_fences (
                user_id, authorization_version, dispatch_blocked, reason, updated_at
            ) VALUES (
                731, 1, 0, 'authorized_restore', '2026-12-24T12:00:00.000000Z'
            );
            """
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def payment_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "wp-b2-payments.sqlite3"
    _create_database(path)
    monkeypatch.setattr(payment_service, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setattr(payment_service, "_now", lambda: NOW)
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_V1)
    monkeypatch.delenv("PAYMENT_HMAC_KEY_V2", raising=False)
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _operation(path: Path, operation_id: UUID) -> sqlite3.Row:
    with closing(_connect(path)) as connection:
        row = connection.execute(
            "SELECT * FROM external_operations WHERE operation_id=?",
            (str(operation_id),),
        ).fetchone()
    assert row is not None
    return row


def _payment_intent(path: Path, payload: str = PAYLOAD) -> sqlite3.Row | None:
    with closing(_connect(path)) as connection:
        return connection.execute(
            "SELECT * FROM payment_intents WHERE payload=?", (payload,)
        ).fetchone()


def _reserve(path: Path, payload: str = PAYLOAD) -> UUID:
    operation_id = payment_service.reserve_payment_invoice_operation(
        user_id=USER_ID,
        plan=PLAN,
        amount=AMOUNT,
        payload=payload,
        subscription_period_days=PERIOD_DAYS,
        recurring_consent_version=CONSENT_VERSION,
        recurring_consent_text_hash=CONSENT_HASH,
        recurring_consent_accepted_at=NOW,
        recurring_consent_action_id=CONSENT_ACTION_ID,
    )
    assert isinstance(operation_id, UUID)
    return operation_id


def _start(operation_id: UUID) -> tuple[UUID, int]:
    lease_token, fencing_version = payment_service.start_payment_invoice_operation(
        user_id=USER_ID,
        operation_id=operation_id,
    )
    assert isinstance(lease_token, UUID)
    return lease_token, fencing_version


def _finish(
    operation_id: UUID,
    lease: tuple[UUID, int],
    target: ExternalOperationStatus,
    *,
    payload: str | None = None,
) -> None:
    payment_service.finish_payment_invoice_operation(
        user_id=USER_ID,
        operation_id=operation_id,
        lease_token=lease[0],
        fencing_version=lease[1],
        target=target,
        payload=payload,
    )


def _checkout(
    *,
    payload: str = PAYLOAD,
    amount: int = AMOUNT,
    query_id: str = "pre-checkout-query-1",
) -> bool:
    return payment_service.claim_payment_intent_checkout(
        payload=payload,
        user_id=USER_ID,
        currency="XTR",
        amount=amount,
        query_id=query_id,
        allowed_plans=(PLAN,),
        subscription_period_days=PERIOD_DAYS,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=PERIOD_DAYS,
    )


def test_reservation_creates_intent_and_prepared_operation_atomically(payment_db: Path):
    operation_id = _reserve(payment_db)

    intent = _payment_intent(payment_db)
    operation = _operation(payment_db, operation_id)

    assert intent["status"] == "expired"
    assert intent["user_id"] == USER_ID
    assert intent["amount"] == AMOUNT
    assert intent["recurring_consent_version"] == CONSENT_VERSION
    assert intent["recurring_consent_text_hash"] == CONSENT_HASH
    assert intent["recurring_consent_accepted_at"] == NOW.isoformat()
    assert intent["recurring_consent_action_id"] == CONSENT_ACTION_ID
    assert intent["recurring_consent_period_days"] == PERIOD_DAYS
    assert operation["domain"] == "payment"
    assert operation["status"] == "prepared"
    assert operation["fingerprint_schema_version"] == 2
    assert operation["reference_key_version"] == "V1"
    with closing(_connect(payment_db)) as connection:
        alias = connection.execute(
            "SELECT created_at FROM external_operation_identity_aliases "
            "WHERE operation_id=?",
            (str(operation_id),),
        ).fetchone()
    assert alias["created_at"] == "2026-12-24T12:00:00.000000Z"


def test_reservation_rolls_back_intent_when_operation_prepare_fails(
    payment_db: Path, monkeypatch: pytest.MonkeyPatch
):
    def fail_prepare(*args, **kwargs):
        raise RuntimeError("simulated prepare failure")

    monkeypatch.setattr(
        payment_service.ExternalOperationCoordinator, "prepare_in", fail_prepare
    )

    with pytest.raises(RuntimeError, match="simulated prepare failure"):
        _reserve(payment_db)

    assert _payment_intent(payment_db) is None
    with closing(_connect(payment_db)) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM external_operations"
        ).fetchone()[0]
    assert count == 0


def test_second_live_intent_is_not_reserved(payment_db: Path):
    first_operation = _reserve(payment_db)
    second = payment_service.reserve_payment_invoice_operation(
        user_id=USER_ID,
        plan=PLAN,
        amount=AMOUNT,
        payload="ab:premium:731:test-operation-0002",
        subscription_period_days=PERIOD_DAYS,
        recurring_consent_version=CONSENT_VERSION,
        recurring_consent_text_hash=CONSENT_HASH,
        recurring_consent_accepted_at=NOW,
        recurring_consent_action_id=CONSENT_ACTION_ID,
    )

    assert isinstance(first_operation, UUID)
    assert second is None
    with closing(_connect(payment_db)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM payment_intents"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM external_operations"
        ).fetchone()[0] == 1


def test_blocked_authorization_fence_prevents_payment_reservation(payment_db: Path):
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2, "
            "dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    with pytest.raises(RuntimeError, match="payment dispatch is blocked"):
        _reserve(payment_db)

    assert _payment_intent(payment_db) is None


def test_missing_authorization_fence_prevents_payment_reservation(payment_db: Path):
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "DELETE FROM user_authorization_fences WHERE user_id=?", (USER_ID,)
        )
        connection.commit()

    with pytest.raises(AuthorizationFenceConflict, match="authorization fence is missing"):
        _reserve(payment_db)

    assert _payment_intent(payment_db) is None


def test_claim_moves_prepared_operation_to_running_before_provider_call(payment_db: Path):
    operation_id = _reserve(payment_db)

    lease = _start(operation_id)

    operation = _operation(payment_db, operation_id)
    assert operation["status"] == "running"
    assert operation["lease_token"] == str(lease[0])
    assert operation["fencing_version"] == lease[1]
    assert _payment_intent(payment_db)["status"] == "pending"


def test_successful_provider_outcome_allows_pre_checkout(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    assert _operation(payment_db, operation_id)["status"] == "succeeded"
    assert _checkout() is True
    assert _payment_intent(payment_db)["status"] == "checkout"


def test_pre_checkout_is_idempotent_only_for_the_same_query(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    assert _checkout(query_id="query-same") is True
    assert _checkout(query_id="query-same") is True
    assert _checkout(query_id="query-different") is False


def test_pre_checkout_rejects_amount_mismatch(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    assert _checkout(amount=AMOUNT + 1) is False
    assert _payment_intent(payment_db)["status"] == "pending"


@pytest.mark.parametrize(
    "created_at",
    [
        (NOW - timedelta(minutes=31)).isoformat(),
        (NOW + timedelta(minutes=2)).isoformat(),
    ],
)
def test_pre_checkout_rejects_stale_or_future_invoice_age(
    payment_db: Path, created_at: str,
):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payment_intents SET created_at=? WHERE payload=?",
            (created_at, PAYLOAD),
        )
        connection.commit()

    assert _checkout() is False
    assert _payment_intent(payment_db)["status"] == "pending"


def test_pre_checkout_rejects_unconfirmed_invoice_operation(payment_db: Path):
    _reserve(payment_db)

    assert _checkout() is False
    assert _payment_intent(payment_db)["status"] == "pending"


def test_pre_checkout_rejects_missing_recurring_consent(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payment_intents SET recurring_consent_text_hash=NULL WHERE payload=?",
            (PAYLOAD,),
        )
        connection.commit()

    assert _checkout() is False
    assert _payment_intent(payment_db)["status"] == "pending"


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("recurring_consent_version", "recurring-v2"),
        ("recurring_consent_text_hash", "b" * 64),
        ("recurring_consent_period_days", PERIOD_DAYS + 1),
    ],
)
def test_pre_checkout_rejects_changed_recurring_consent(
    payment_db: Path, column: str, value,
):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            f"UPDATE payment_intents SET {column}=? WHERE payload=?",
            (value, PAYLOAD),
        )
        connection.commit()

    assert _checkout() is False
    assert _payment_intent(payment_db)["status"] == "pending"


def test_reservation_rejects_malformed_recurring_consent(payment_db: Path):
    with pytest.raises(ValueError, match="recurring consent"):
        payment_service.reserve_payment_invoice_operation(
            user_id=USER_ID,
            plan=PLAN,
            amount=AMOUNT,
            payload="ab:premium:731:bad-consent",
            subscription_period_days=PERIOD_DAYS,
            recurring_consent_version=CONSENT_VERSION,
            recurring_consent_text_hash="not-a-sha256-hash",
            recurring_consent_accepted_at=NOW,
            recurring_consent_action_id=CONSENT_ACTION_ID,
        )

    assert _payment_intent(payment_db, "ab:premium:731:bad-consent") is None


def test_unknown_provider_outcome_is_not_automatically_retried_or_checked_out(
    payment_db: Path,
):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.UNKNOWN)

    assert _operation(payment_db, operation_id)["status"] == "unknown"
    assert _payment_intent(payment_db)["status"] == "pending"
    assert _checkout() is False
    with pytest.raises(ExternalOperationUnknown):
        _start(operation_id)


def test_definitive_provider_rejection_closes_intent_and_operation(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(
        operation_id,
        lease,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        payload=PAYLOAD,
    )

    assert _operation(payment_db, operation_id)["status"] == "retryable_failure"
    assert _payment_intent(payment_db)["status"] == "failed"
    assert _checkout() is False


def test_stale_lease_cannot_finalize_invoice_operation(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)

    with pytest.raises(ExternalOperationLeaseError):
        _finish(
            operation_id,
            (lease[0], lease[1] + 1),
            ExternalOperationStatus.SUCCEEDED,
        )

    assert _operation(payment_db, operation_id)["status"] == "running"


def test_checkout_resolves_retained_hmac_alias_after_key_rotation(
    payment_db: Path, monkeypatch: pytest.MonkeyPatch
):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)
    _finish(operation_id, lease, ExternalOperationStatus.SUCCEEDED)

    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V2")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V2", KEY_V2)

    assert _checkout() is True
    operation = _operation(payment_db, operation_id)
    assert operation["reference_key_version"] == "V1"


def test_keyring_loads_active_and_retained_versions():
    from payment_hmac_keyring import load_payment_hmac_keyring

    keyring = load_payment_hmac_keyring({
        "PAYMENT_HMAC_ACTIVE_KEY_VERSION": "V2",
        "PAYMENT_HMAC_KEY_V1": KEY_V1,
        "PAYMENT_HMAC_KEY_V2": KEY_V2,
    })

    assert keyring.active_version == "V2"
    assert keyring.active_key == bytes.fromhex(KEY_V2)
    active_identity = keyring.active_payment_identity(
        user_id=USER_ID,
        provider="telegram",
        operation_type="telegram_stars_invoice_link",
        reference_kind="invoice_payload",
        provider_reference=PAYLOAD,
    )
    assert active_identity.reference_key_version == "V2"
    assert "amount_units" in payment_service._PAYMENT_FINGERPRINT_SCHEMA.allowed_fields
    assert payment_service._PAYMENT_FINGERPRINT_SCHEMA.version == 2
    assert [identity.reference_key_version for identity in keyring.payment_identity_aliases(
        user_id=USER_ID,
        provider="telegram",
        operation_type="telegram_stars_invoice_link",
        reference_kind="invoice_payload",
        provider_reference=PAYLOAD,
    )] == ["V1", "V2"]


@pytest.mark.parametrize(
    "environment",
    [
        {},
        {
            "PAYMENT_HMAC_ACTIVE_KEY_VERSION": "V1",
            "PAYMENT_HMAC_KEY_V1": "11" * 31,
        },
        {
            "PAYMENT_HMAC_ACTIVE_KEY_VERSION": "V1",
            "PAYMENT_HMAC_KEY_V1": "1" * 63,
        },
        {
            "PAYMENT_HMAC_ACTIVE_KEY_VERSION": "V2",
            "PAYMENT_HMAC_KEY_V1": KEY_V1,
        },
    ],
)
def test_keyring_rejects_missing_or_invalid_active_secret(environment: dict[str, str]):
    from payment_hmac_keyring import load_payment_hmac_keyring

    with pytest.raises(ValueError):
        load_payment_hmac_keyring(environment)



def test_start_rejects_operation_owned_by_another_user(payment_db: Path):
    other_user_id = USER_ID + 1
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,?,?,?,?)",
            (
                other_user_id, 1, 0, "authorized_restore",
                "2026-12-24T12:00:00.000000Z",
            ),
        )
        connection.commit()

    operation_id = payment_service.reserve_payment_invoice_operation(
        user_id=other_user_id,
        plan=PLAN,
        amount=AMOUNT,
        payload="ab:premium:732:foreign-start-operation",
        subscription_period_days=PERIOD_DAYS,
        recurring_consent_version=CONSENT_VERSION,
        recurring_consent_text_hash=CONSENT_HASH,
        recurring_consent_accepted_at=NOW,
        recurring_consent_action_id=CONSENT_ACTION_ID,
    )
    assert isinstance(operation_id, UUID)

    with pytest.raises(ExternalOperationIdentityConflict, match="user/payment scope"):
        payment_service.start_payment_invoice_operation(
            user_id=USER_ID,
            operation_id=operation_id,
        )

    assert _operation(payment_db, operation_id)["status"] == "prepared"


def test_finish_rejects_operation_owned_by_another_user(payment_db: Path):
    operation_id = _reserve(payment_db)
    lease = _start(operation_id)

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,?,?,?,?)",
            (
                USER_ID + 1, 1, 0, "authorized_restore",
                "2026-12-24T12:00:00.000000Z",
            ),
        )
        connection.commit()

    with pytest.raises(ExternalOperationIdentityConflict, match="user/payment scope"):
        payment_service.finish_payment_invoice_operation(
            user_id=USER_ID + 1,
            operation_id=operation_id,
            lease_token=lease[0],
            fencing_version=lease[1],
            target=ExternalOperationStatus.UNKNOWN,
        )

    assert _operation(payment_db, operation_id)["status"] == "running"
    assert _payment_intent(payment_db)["status"] == "pending"



def test_start_rejects_expired_prepared_invoice_operation(
    payment_db: Path, monkeypatch: pytest.MonkeyPatch,
):
    operation_id = _reserve(payment_db)
    monkeypatch.setattr(
        payment_service, "_now", lambda: NOW + timedelta(minutes=31)
    )
    replacement_operation_id = payment_service.reserve_payment_invoice_operation(
        user_id=USER_ID,
        plan=PLAN,
        amount=AMOUNT,
        payload="ab:premium:731:replacement-operation",
        subscription_period_days=PERIOD_DAYS,
        recurring_consent_version=CONSENT_VERSION,
        recurring_consent_text_hash=CONSENT_HASH,
        recurring_consent_accepted_at=NOW,
        recurring_consent_action_id=CONSENT_ACTION_ID,
    )
    assert isinstance(replacement_operation_id, UUID)
    assert _payment_intent(payment_db)["status"] == "expired"

    with pytest.raises(ExternalOperationLeaseError, match="invoice operation is expired"):
        payment_service.start_payment_invoice_operation(
            user_id=USER_ID,
            operation_id=operation_id,
        )

    assert _operation(payment_db, operation_id)["status"] == "prepared"
    assert _payment_intent(payment_db)["status"] == "pending"
