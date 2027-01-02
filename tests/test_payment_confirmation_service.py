"""WP-B3 durable Telegram receipt and fenced settlement tests.

Every test uses an isolated temporary SQLite database. No application, production,
Neon, Infrlo, Telegram API, or configured user database is opened.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path

import pytest

import payment_confirmation_service as payment_service
from transaction_uow import PaymentEventReconciliationStatus, PaymentSettlementStatus
from user_authorization_fence import AuthorizationFenceConflict


USER_ID = 731
PLAN = "premium"
AMOUNT = 250
PAYLOAD = "ab:premium:731:wp-b3-test"
CHARGE_FIRST = "telegram-charge-first-wpb3"
CHARGE_RENEWAL = "telegram-charge-renewal-wpb3"
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
EXPIRY_FIRST = NOW + timedelta(days=30)
EXPIRY_RENEWAL = NOW + timedelta(days=60)
CONSENT_VERSION = "2026-12-29-v1"
CONSENT_HASH = "a" * 64
CONSENT_ACTION_ID = "telegram-callback-consent"


def _create_database(path: Path) -> None:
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
            CREATE TABLE payment_intents (
                payload TEXT PRIMARY KEY, user_id BIGINT NOT NULL,
                plan TEXT NOT NULL, currency TEXT NOT NULL, amount BIGINT NOT NULL,
                status TEXT NOT NULL, created_at TEXT NOT NULL,
                checkout_claimed_at TEXT, checkout_query_id TEXT,
                recurring_consent_version TEXT,
                recurring_consent_text_hash TEXT,
                recurring_consent_accepted_at TEXT,
                recurring_consent_action_id TEXT,
                recurring_consent_period_days BIGINT
            );
            CREATE TABLE payments (
                charge_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                user_id BIGINT NOT NULL, plan TEXT NOT NULL,
                currency TEXT NOT NULL, amount BIGINT NOT NULL,
                status TEXT NOT NULL DEFAULT 'paid', created_at TEXT NOT NULL,
                recurring_consent_version TEXT,
                recurring_consent_text_hash TEXT,
                recurring_consent_accepted_at TEXT,
                recurring_consent_action_id TEXT,
                recurring_consent_period_days BIGINT
            );
            CREATE TABLE subscriptions (
                user_id BIGINT PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL,
                starts_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                telegram_charge_id TEXT NOT NULL, auto_renew INTEGER NOT NULL DEFAULT 1,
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
                status TEXT NOT NULL DEFAULT 'needs_review',
                created_at TEXT NOT NULL, resolved_at TEXT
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
            VALUES
                (731,1,0,'authorized_restore','2026-12-25T12:00:00.000000Z');
            """
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def payment_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "wp-b3-payments.sqlite3"
    _create_database(path)
    monkeypatch.setattr(payment_service, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setattr(payment_service, "_now", lambda: NOW)
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _record(
    *,
    charge_id: str = CHARGE_FIRST,
    payload: str = PAYLOAD,
    user_id: int = USER_ID,
    currency: str = "XTR",
    amount: int = AMOUNT,
    is_recurring: bool = True,
    is_first_recurring: bool | None = True,
    expires_at: datetime | None = EXPIRY_FIRST,
) -> bool:
    return payment_service.record_telegram_payment_event(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency=currency,
        amount=amount,
        is_recurring=is_recurring,
        is_first_recurring=is_first_recurring,
        expires_at=expires_at,
    )


def _settle(
    *, charge_id: str = CHARGE_FIRST, user_id: int = USER_ID,
):
    return payment_service.settle_telegram_payment_event(
        charge_id=charge_id, user_id=user_id,
    )


def _seed_intent(path: Path, *, status: str = "checkout") -> None:
    with closing(_connect(path)) as connection:
        connection.execute(
            "INSERT INTO payment_intents "
            "(payload,user_id,plan,currency,amount,status,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                PAYLOAD, USER_ID, PLAN, "XTR", AMOUNT, status, NOW.isoformat(),
                CONSENT_VERSION, CONSENT_HASH, NOW.isoformat(), CONSENT_ACTION_ID, 30,
            ),
        )
        connection.commit()


def _one(path: Path, query: str, args: tuple = ()):
    with closing(_connect(path)) as connection:
        return connection.execute(query, args).fetchone()



def test_first_recurring_payment_without_explicit_consent_is_reviewed(payment_db: Path):
    _seed_intent(payment_db)
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payment_intents SET recurring_consent_version=NULL,"
            "recurring_consent_text_hash=NULL,recurring_consent_accepted_at=NULL,"
            "recurring_consent_action_id=NULL,recurring_consent_period_days=NULL "
            "WHERE payload=?",
            (PAYLOAD,),
        )
        connection.commit()

    assert _record() is True
    result = _settle()

    assert result.status is PaymentSettlementStatus.REVIEW_REQUIRED
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0
    payment = _one(
        payment_db,
        "SELECT recurring_consent_version,recurring_consent_text_hash "
        "FROM payments WHERE charge_id=?",
        (CHARGE_FIRST,),
    )
    assert tuple(payment) == (None, None)
    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_renewal_without_original_retained_consent_is_reviewed(payment_db: Path):
    _seed_intent(payment_db)
    assert _record() is True
    assert _settle().status is PaymentSettlementStatus.ACTIVATED

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payments SET recurring_consent_text_hash=NULL WHERE charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.commit()

    assert _record(
        charge_id=CHARGE_RENEWAL,
        is_first_recurring=False,
        expires_at=EXPIRY_RENEWAL,
    ) is True
    result = _settle(charge_id=CHARGE_RENEWAL)

    assert result.status is PaymentSettlementStatus.REVIEW_REQUIRED
    assert _one(
        payment_db, "SELECT expires_at FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )[0] == EXPIRY_FIRST.isoformat()

def test_t1_receipt_is_durable_without_an_authorization_fence(payment_db: Path):
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "DELETE FROM user_authorization_fences WHERE user_id=?", (USER_ID,)
        )
        connection.commit()

    assert _record() is True
    event = _one(
        payment_db,
        "SELECT status,user_id,payload FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )
    assert tuple(event) == ("received", USER_ID, PAYLOAD)
    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 0
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0


def test_identical_charge_receipt_is_idempotent(payment_db: Path):
    assert _record() is True
    assert _record() is False
    assert _one(payment_db, "SELECT COUNT(*) FROM telegram_payment_events")[0] == 1


def test_conflicting_charge_id_does_not_overwrite_original_receipt(payment_db: Path):
    assert _record() is True

    with pytest.raises(ValueError, match="conflicts with an existing payment event"):
        _record(amount=AMOUNT + 1)

    event = _one(
        payment_db,
        "SELECT amount,status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )
    assert tuple(event) == (AMOUNT, "received")


def test_first_recurring_payment_activates_entitlement_atomically(payment_db: Path):
    _seed_intent(payment_db)
    _record()

    result = _settle()

    assert result.status is PaymentSettlementStatus.ACTIVATED
    assert result.plan == PLAN
    assert _one(payment_db, "SELECT status FROM payment_intents WHERE payload=?", (PAYLOAD,))[0] == "paid"
    assert _one(payment_db, "SELECT status,plan FROM subscriptions WHERE user_id=?", (USER_ID,))[:] == ("active", PLAN)
    assert _one(payment_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_FIRST,))[0] == "paid"
    chain = _one(
        payment_db,
        "SELECT initial_charge_id,last_charge_id,state FROM telegram_subscription_chains WHERE user_id=?",
        (USER_ID,),
    )
    assert tuple(chain) == (CHARGE_FIRST, CHARGE_FIRST, "active")
    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"


def test_late_exact_event_for_refunded_charge_cannot_restore_entitlement(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    assert _settle().status is PaymentSettlementStatus.ACTIVATED

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payments SET status='refunded' WHERE charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.execute(
            "UPDATE subscriptions SET status='cancelled',auto_renew=0 WHERE user_id=?",
            (USER_ID,),
        )
        connection.execute(
            "UPDATE telegram_subscription_chains SET state='review_required',"
            "auto_renew='disabled' WHERE initial_charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.execute(
            "UPDATE telegram_payment_events SET status='received',failure_reason=NULL,"
            "processed_at=NULL WHERE charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.commit()

    result = _settle()

    assert result.status is PaymentSettlementStatus.ALREADY_PROCESSED
    assert _one(payment_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_FIRST,))[0] == "refunded"
    assert _one(payment_db, "SELECT status,auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,))[:] == ("cancelled", 0)
    assert _one(payment_db, "SELECT state,auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=?", (CHARGE_FIRST,))[:] == ("review_required", "disabled")
    assert _one(payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?", (CHARGE_FIRST,))[0] == "processed"
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 0


def test_manual_review_of_exact_refunded_charge_does_not_create_review_record(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    assert _settle().status is PaymentSettlementStatus.ACTIVATED

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payments SET status='refunded' WHERE charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.execute(
            "UPDATE subscriptions SET status='cancelled',auto_renew=0 WHERE user_id=?",
            (USER_ID,),
        )
        connection.execute(
            "UPDATE telegram_subscription_chains SET state='review_required',"
            "auto_renew='disabled' WHERE initial_charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.execute(
            "UPDATE telegram_payment_events SET status='received',failure_reason=NULL,"
            "processed_at=NULL WHERE charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.commit()

    assert payment_service.review_telegram_payment_event(
        charge_id=CHARGE_FIRST,
        user_id=USER_ID,
        reason="manual review replay",
    ) is True

    assert _one(payment_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_FIRST,))[0] == "refunded"
    assert _one(payment_db, "SELECT status,auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,))[:] == ("cancelled", 0)
    assert _one(payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?", (CHARGE_FIRST,))[0] == "processed"
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 0


def test_late_conflicting_event_for_refunded_charge_stays_review_only(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    assert _settle().status is PaymentSettlementStatus.ACTIVATED

    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE payments SET status='refunded' WHERE charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.execute(
            "UPDATE subscriptions SET status='cancelled',auto_renew=0 WHERE user_id=?",
            (USER_ID,),
        )
        connection.execute(
            "UPDATE telegram_subscription_chains SET state='review_required',"
            "auto_renew='disabled' WHERE initial_charge_id=?",
            (CHARGE_FIRST,),
        )
        connection.execute(
            "UPDATE telegram_payment_events SET payload=?,status='received',"
            "failure_reason=NULL,processed_at=NULL WHERE charge_id=?",
            (PAYLOAD + ':conflict', CHARGE_FIRST),
        )
        connection.commit()

    result = _settle()

    assert result.status is PaymentSettlementStatus.REVIEW_REQUIRED
    assert _one(payment_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_FIRST,))[0] == "refunded"
    assert _one(payment_db, "SELECT status,auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,))[:] == ("cancelled", 0)
    assert _one(payment_db, "SELECT state,auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=?", (CHARGE_FIRST,))[:] == ("review_required", "disabled")
    assert _one(payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?", (CHARGE_FIRST,))[0] == "needs_review"
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 0


def test_repeated_settlement_does_not_duplicate_payment_or_subscription(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    assert _settle().status is PaymentSettlementStatus.ACTIVATED

    result = _settle()

    assert result.status is PaymentSettlementStatus.ALREADY_PROCESSED
    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 1
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 1
    assert _one(payment_db, "SELECT COUNT(*) FROM telegram_subscription_chains")[0] == 1


def test_blocked_authorization_fence_routes_confirmed_payment_to_review(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    result = _settle()

    assert result.status is PaymentSettlementStatus.REVIEW_REQUIRED
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 1
    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_missing_authorization_fence_leaves_durable_event_unprocessed(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "DELETE FROM user_authorization_fences WHERE user_id=?", (USER_ID,)
        )
        connection.commit()

    with pytest.raises(AuthorizationFenceConflict, match="authorization fence is missing"):
        _settle()

    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"
    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 0
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0


def test_subscription_write_failure_rolls_back_all_settlement_rows(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "CREATE TRIGGER reject_subscription_insert BEFORE INSERT ON subscriptions "
            "BEGIN SELECT RAISE(ABORT,'test-only subscription failure'); END"
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="test-only subscription failure"):
        _settle()

    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 0
    assert _one(payment_db, "SELECT status FROM payment_intents WHERE payload=?", (PAYLOAD,))[0] == "checkout"
    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 0


def test_mismatched_invoice_is_recorded_for_manual_review(payment_db: Path):
    _record(amount=AMOUNT + 1)

    result = _settle()

    assert result.status is PaymentSettlementStatus.REVIEW_REQUIRED
    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 1
    assert _one(payment_db, "SELECT plan FROM payments WHERE charge_id=?", (CHARGE_FIRST,))[0] == "unmatched"
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0
    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_renewal_extends_existing_subscription_and_chain(payment_db: Path):
    _seed_intent(payment_db, status="paid")
    with closing(_connect(payment_db)) as connection:
        first_expiry = EXPIRY_FIRST.isoformat()
        connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days) "
            "VALUES (?,?,?,?,?,?,'paid',?,?,?,?,?,?)",
            (
                CHARGE_FIRST, PAYLOAD, USER_ID, PLAN, "XTR", AMOUNT, NOW.isoformat(),
                CONSENT_VERSION, CONSENT_HASH, NOW.isoformat(), CONSENT_ACTION_ID, 30,
            ),
        )
        connection.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (?,?, 'active',?,?,?,?,?,?)",
            (USER_ID,PLAN,NOW.isoformat(),first_expiry,CHARGE_FIRST,1,CHARGE_FIRST,NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?)",
            (CHARGE_FIRST,USER_ID,PAYLOAD,PLAN,"XTR",AMOUNT,CHARGE_FIRST,
             NOW.isoformat(),first_expiry,NOW.isoformat(),NOW.isoformat()),
        )
        connection.commit()

    _record(
        charge_id=CHARGE_RENEWAL,
        is_first_recurring=False,
        expires_at=EXPIRY_RENEWAL,
    )

    result = _settle(charge_id=CHARGE_RENEWAL)

    assert result.status is PaymentSettlementStatus.ACTIVATED
    assert result.plan == PLAN
    assert _one(payment_db, "SELECT last_payment_charge_id FROM subscriptions WHERE user_id=?", (USER_ID,))[0] == CHARGE_RENEWAL
    chain = _one(
        payment_db,
        "SELECT last_charge_id,expires_at FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (CHARGE_FIRST,),
    )
    assert chain["last_charge_id"] == CHARGE_RENEWAL
    assert datetime.fromisoformat(chain["expires_at"]) == EXPIRY_RENEWAL
    assert _one(
        payment_db, "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_RENEWAL,),
    )[0] == "processed"


def test_invalid_event_without_matching_intent_is_not_granted_entitlement(payment_db: Path):
    _record()

    result = _settle()

    assert result.status is PaymentSettlementStatus.REVIEW_REQUIRED
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 1



def test_failed_settlement_can_be_retried_from_durable_receipt(payment_db: Path):
    _seed_intent(payment_db)
    _record()
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "CREATE TRIGGER reject_subscription_insert BEFORE INSERT ON subscriptions "
            "BEGIN SELECT RAISE(ABORT,'test-only subscription failure'); END"
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="test-only subscription failure"):
        _settle()

    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"
    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 0
    assert _one(payment_db, "SELECT status FROM payment_intents WHERE payload=?", (PAYLOAD,))[0] == "checkout"

    with closing(_connect(payment_db)) as connection:
        connection.execute("DROP TRIGGER reject_subscription_insert")
        connection.commit()

    result = _settle()

    assert result.status is PaymentSettlementStatus.ACTIVATED
    assert _one(payment_db, "SELECT status FROM payments WHERE charge_id=?", (CHARGE_FIRST,))[0] == "paid"
    assert _one(payment_db, "SELECT status FROM subscriptions WHERE user_id=?", (USER_ID,))[0] == "active"
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"



def test_late_exact_renewal_event_is_processed_after_a_later_renewal(
    payment_db: Path,
):
    _seed_intent(payment_db, status="paid")
    later_charge = "telegram-charge-later-renewal-wpb3"
    later_expiry = NOW + timedelta(days=90)
    intermediate_created_at = EXPIRY_FIRST.isoformat()
    later_created_at = EXPIRY_RENEWAL.isoformat()

    with closing(_connect(payment_db)) as connection:
        connection.executemany(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,'paid',?)",
            [
                (CHARGE_FIRST, PAYLOAD, USER_ID, PLAN, "XTR", AMOUNT, NOW.isoformat()),
                (CHARGE_RENEWAL, PAYLOAD, USER_ID, PLAN, "XTR", AMOUNT, intermediate_created_at),
                (later_charge, PAYLOAD, USER_ID, PLAN, "XTR", AMOUNT, later_created_at),
            ],
        )
        connection.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,"
            "last_payment_charge_id,updated_at) VALUES (?,?, 'active',?,?,?,?,?,?)",
            (
                USER_ID, PLAN, NOW.isoformat(), later_expiry.isoformat(),
                CHARGE_FIRST, 1, later_charge, later_created_at,
            ),
        )
        connection.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?)",
            (
                CHARGE_FIRST, USER_ID, PAYLOAD, PLAN, "XTR", AMOUNT,
                later_charge, NOW.isoformat(), later_expiry.isoformat(),
                NOW.isoformat(), later_created_at,
            ),
        )
        connection.commit()

    _record(
        charge_id=CHARGE_RENEWAL,
        is_first_recurring=False,
        expires_at=EXPIRY_RENEWAL,
    )

    result = _settle(charge_id=CHARGE_RENEWAL)

    assert result.status is PaymentSettlementStatus.ALREADY_PROCESSED
    assert _one(
        payment_db,
        "SELECT last_payment_charge_id,expires_at FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )[:] == (later_charge, later_expiry.isoformat())
    assert _one(
        payment_db,
        "SELECT last_charge_id,expires_at FROM telegram_subscription_chains "
        "WHERE initial_charge_id=?",
        (CHARGE_FIRST,),
    )[:] == (later_charge, later_expiry.isoformat())
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_RENEWAL,),
    )[0] == "processed"
    assert _one(
        payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews"
    )[0] == 0


def _seed_existing_entitlement(
    path: Path,
    *,
    charge_id: str = CHARGE_FIRST,
    payload: str = PAYLOAD,
    event_expiry: datetime = EXPIRY_FIRST,
    is_first_recurring: bool = True,
    event_created_at: datetime = NOW,
    chain_initial_charge_id: str | None = None,
    chain_last_charge_id: str | None = None,
    chain_expiry: datetime | None = None,
    latest_created_at: datetime | None = None,
    event_status: str = "received",
    review_status: str | None = None,
    review_payload: str | None = None,
) -> None:
    """Seed an already-paid entitlement without settling the inbox event."""
    _seed_intent(path, status="paid")
    _record(
        charge_id=charge_id,
        payload=payload,
        is_first_recurring=is_first_recurring,
        expires_at=event_expiry,
    )
    initial_charge = chain_initial_charge_id or charge_id
    latest_charge = chain_last_charge_id or charge_id
    final_expiry = chain_expiry or event_expiry

    payments = {initial_charge: NOW, charge_id: event_created_at}
    if latest_charge not in payments:
        payments[latest_charge] = latest_created_at or (event_created_at + timedelta(days=30))

    with closing(_connect(path)) as connection:
        for payment_charge, created_at in payments.items():
            connection.execute(
                "INSERT INTO payments "
                "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
                "VALUES (?,?,?,?,?,?,'paid',?)",
                (
                    payment_charge, payload, USER_ID, PLAN, "XTR", AMOUNT,
                    created_at.isoformat(),
                ),
            )
        connection.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,"
            "last_payment_charge_id,updated_at) VALUES (?,?, 'active',?,?,?,?,?,?)",
            (
                USER_ID, PLAN, NOW.isoformat(), final_expiry.isoformat(),
                initial_charge, 1, latest_charge, NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?)",
            (
                initial_charge, USER_ID, payload, PLAN, "XTR", AMOUNT, latest_charge,
                NOW.isoformat(), final_expiry.isoformat(), NOW.isoformat(), NOW.isoformat(),
            ),
        )
        if event_status != "received":
            connection.execute(
                "UPDATE telegram_payment_events SET status=? WHERE charge_id=?",
                (event_status, charge_id),
            )
        if review_status is not None:
            connection.execute(
                "INSERT INTO confirmed_payment_reviews "
                "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
                "expires_at,reason,status,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    charge_id, USER_ID, review_payload or payload, "XTR", AMOUNT, 1,
                    int(is_first_recurring), event_expiry.isoformat(),
                    "test review", review_status, NOW.isoformat(),
                ),
            )
        connection.commit()


def _reconcile(charge_id: str = CHARGE_FIRST):
    return payment_service.reconcile_telegram_payment_event_as_processed(
        charge_id=charge_id,
    )


def test_reconciliation_marks_only_exact_existing_entitlement_without_changing_entitlement_rows(
    payment_db: Path,
):
    _seed_existing_entitlement(payment_db)
    before_payment = _one(
        payment_db,
        "SELECT charge_id,user_id,payload,plan,currency,amount,status,created_at "
        "FROM payments WHERE charge_id=?",
        (CHARGE_FIRST,),
    )
    before_intent = _one(
        payment_db,
        "SELECT payload,user_id,plan,currency,amount,status,created_at "
        "FROM payment_intents WHERE payload=?",
        (PAYLOAD,),
    )
    before_subscription = _one(
        payment_db,
        "SELECT user_id,plan,status,expires_at,telegram_charge_id,last_payment_charge_id "
        "FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )
    before_chain = _one(
        payment_db,
        "SELECT initial_charge_id,last_charge_id,state,expires_at "
        "FROM telegram_subscription_chains WHERE user_id=?",
        (USER_ID,),
    )

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.PROCESSED
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"
    assert tuple(before_payment) == tuple(_one(
        payment_db,
        "SELECT charge_id,user_id,payload,plan,currency,amount,status,created_at "
        "FROM payments WHERE charge_id=?",
        (CHARGE_FIRST,),
    ))
    assert tuple(before_intent) == tuple(_one(
        payment_db,
        "SELECT payload,user_id,plan,currency,amount,status,created_at "
        "FROM payment_intents WHERE payload=?",
        (PAYLOAD,),
    ))
    assert tuple(before_subscription) == tuple(_one(
        payment_db,
        "SELECT user_id,plan,status,expires_at,telegram_charge_id,last_payment_charge_id "
        "FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    ))
    assert tuple(before_chain) == tuple(_one(
        payment_db,
        "SELECT initial_charge_id,last_charge_id,state,expires_at "
        "FROM telegram_subscription_chains WHERE user_id=?",
        (USER_ID,),
    ))


def test_reconciliation_resolves_exact_review_and_event_atomically(payment_db: Path):
    _seed_existing_entitlement(
        payment_db, event_status="needs_review", review_status="needs_review",
    )

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.PROCESSED
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"
    review = _one(
        payment_db,
        "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
        (CHARGE_FIRST,),
    )
    assert review["status"] == "resolved"
    assert review["resolved_at"] is not None


def test_reconciliation_allows_legacy_needs_review_event_without_review_row(payment_db: Path):
    _seed_existing_entitlement(payment_db, event_status="needs_review")

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.PROCESSED
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"
    assert _one(payment_db, "SELECT COUNT(*) FROM confirmed_payment_reviews")[0] == 0


def test_reconciliation_is_idempotent_for_already_processed_event(payment_db: Path):
    _seed_existing_entitlement(payment_db, event_status="processed")

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.ALREADY_PROCESSED
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"


def test_reconciliation_fails_closed_before_storage_read_when_backend_is_postgres(monkeypatch):
    monkeypatch.setattr(payment_service, "_backend", lambda: "postgres")
    reads = []
    monkeypatch.setattr(
        payment_service,
        "get_telegram_payment_event",
        lambda charge_id: reads.append(charge_id),
    )

    with pytest.raises(RuntimeError, match="requires the approved SQLite"):
        payment_service.reconcile_telegram_payment_event_as_processed(
            charge_id="postgres-must-not-be-read",
        )

    assert reads == []


def test_reconciliation_returns_not_found_without_creating_records(payment_db: Path):
    result = _reconcile("missing-charge")

    assert result is PaymentEventReconciliationStatus.NOT_FOUND
    assert _one(payment_db, "SELECT COUNT(*) FROM payments")[0] == 0
    assert _one(payment_db, "SELECT COUNT(*) FROM subscriptions")[0] == 0


def test_reconciliation_refuses_when_exact_entitlement_is_missing(payment_db: Path):
    _record()
    _seed_intent(payment_db, status="paid")

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.NOT_RECONCILABLE
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"


def test_reconciliation_refuses_refunded_and_refund_pending_payments(payment_db: Path):
    for status in ("refunded", "refund_pending"):
        _seed_existing_entitlement(payment_db)
        with closing(_connect(payment_db)) as connection:
            connection.execute(
                "UPDATE payments SET status=? WHERE charge_id=?",
                (status, CHARGE_FIRST),
            )
            connection.commit()

        result = _reconcile()

        assert result is PaymentEventReconciliationStatus.NOT_RECONCILABLE
        assert _one(
            payment_db,
            "SELECT status FROM telegram_payment_events WHERE charge_id=?",
            (CHARGE_FIRST,),
        )[0] == "received"
        with closing(_connect(payment_db)) as connection:
            connection.execute("DELETE FROM confirmed_payment_reviews")
            connection.execute("DELETE FROM telegram_payment_events")
            connection.execute("DELETE FROM telegram_subscription_chains")
            connection.execute("DELETE FROM subscriptions")
            connection.execute("DELETE FROM payments")
            connection.execute("DELETE FROM payment_intents")
            connection.commit()


def test_reconciliation_fails_closed_on_review_identity_conflict(payment_db: Path):
    _seed_existing_entitlement(
        payment_db,
        event_status="needs_review",
        review_status="needs_review",
        review_payload="different-payload",
    )

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.CONFLICT
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"
    assert _one(
        payment_db,
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_reconciliation_rejects_review_row_when_event_is_not_in_review(payment_db: Path):
    _seed_existing_entitlement(
        payment_db, event_status="received", review_status="needs_review",
    )

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.CONFLICT
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"


def test_reconciliation_rejects_already_resolved_review_for_unprocessed_event(payment_db: Path):
    _seed_existing_entitlement(
        payment_db, event_status="needs_review", review_status="resolved",
    )

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.CONFLICT
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_reconciliation_refuses_when_authorization_fence_is_blocked(payment_db: Path):
    _seed_existing_entitlement(
        payment_db, event_status="needs_review", review_status="needs_review",
    )
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.FENCE_BLOCKED
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"
    assert _one(
        payment_db,
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_reconciliation_rejects_stale_initial_read_with_wrong_owner(payment_db: Path, monkeypatch):
    _seed_existing_entitlement(payment_db)
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (999,1,0,'authorized_restore',?)",
            (NOW.isoformat(),),
        )
        connection.commit()

    original_read = payment_service.get_telegram_payment_event

    def stale_owner_read(charge_id: str):
        event = dict(original_read(charge_id))
        event["user_id"] = 999
        return event

    monkeypatch.setattr(payment_service, "get_telegram_payment_event", stale_owner_read)

    result = _reconcile()

    assert result is PaymentEventReconciliationStatus.CONFLICT
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"


def test_reconciliation_fails_closed_when_authorization_fence_is_missing(payment_db: Path):
    _seed_existing_entitlement(payment_db)
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "DELETE FROM user_authorization_fences WHERE user_id=?", (USER_ID,)
        )
        connection.commit()

    with pytest.raises(AuthorizationFenceConflict, match="authorization fence is missing"):
        _reconcile()

    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "received"


def test_reconciliation_rolls_back_review_resolution_if_event_transition_fails(
    payment_db: Path,
):
    _seed_existing_entitlement(
        payment_db, event_status="needs_review", review_status="needs_review",
    )
    with closing(_connect(payment_db)) as connection:
        connection.execute(
            "CREATE TRIGGER reject_reconciled_event BEFORE UPDATE OF status "
            "ON telegram_payment_events WHEN NEW.status='processed' "
            "BEGIN SELECT RAISE(ABORT,'test-only reconciliation failure'); END"
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="test-only reconciliation failure"):
        _reconcile()

    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"
    assert _one(
        payment_db,
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "needs_review"


def test_reconciliation_accepts_earlier_event_after_later_renewal(payment_db: Path):
    later_charge = "telegram-charge-later-wpb3"
    _seed_existing_entitlement(
        payment_db,
        charge_id=CHARGE_RENEWAL,
        event_expiry=EXPIRY_RENEWAL,
        is_first_recurring=False,
        event_created_at=NOW + timedelta(days=30),
        chain_initial_charge_id=CHARGE_FIRST,
        chain_last_charge_id=later_charge,
        chain_expiry=NOW + timedelta(days=90),
        latest_created_at=NOW + timedelta(days=60),
    )

    result = _reconcile(CHARGE_RENEWAL)

    assert result is PaymentEventReconciliationStatus.PROCESSED
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_RENEWAL,),
    )[0] == "processed"
    assert _one(
        payment_db,
        "SELECT last_payment_charge_id FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )[0] == later_charge


def test_concurrent_reconciliation_is_idempotent(payment_db: Path, monkeypatch: pytest.MonkeyPatch):
    _seed_existing_entitlement(payment_db)
    original_read = payment_service.get_telegram_payment_event
    barrier = Barrier(2)

    def synchronized_read(charge_id: str):
        event = original_read(charge_id)
        barrier.wait(timeout=10)
        return event

    monkeypatch.setattr(payment_service, "get_telegram_payment_event", synchronized_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _reconcile(), range(2)))

    assert set(results) == {
        PaymentEventReconciliationStatus.PROCESSED,
        PaymentEventReconciliationStatus.ALREADY_PROCESSED,
    }
    assert _one(
        payment_db,
        "SELECT status FROM telegram_payment_events WHERE charge_id=?",
        (CHARGE_FIRST,),
    )[0] == "processed"
