"""WP-B4.3 subscription-update integration tests.

Every test uses an isolated temporary SQLite database. No application database,
Neon, Infrlo, production service, or Telegram API is opened.
"""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

import subscription_update_service as update_service
from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationStatus,
    PaymentFingerprintSchema,
    build_payment_operation_fingerprint,
)
from external_operation_coordinator import ExternalOperationCoordinator
from payment_hmac_keyring import load_payment_hmac_keyring


USER_ID = 731
OTHER_USER_ID = 732
BOT_IDENTITY = "test-bot"
PAYLOAD = "ab:premium:731:wp-b43-test"
INITIAL_CHARGE_ID = "telegram-charge-first-wpb43"
PLAN = "premium"
CURRENCY = "XTR"
AMOUNT = 250
CONSENT_VERSION = "2026-12-29-v1"
CONSENT_HASH = "b" * 64
CONSENT_ACTION_ID = "provider-update-consent"
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
STARTS_AT = NOW - timedelta(days=1)
EXPIRES_AT = NOW + timedelta(days=29)
KEY_HEX = "11" * 32
CANCEL_OPERATION_TYPE = "telegram_subscription_auto_renew_cancel"
CANCEL_REFERENCE_KIND = "telegram_subscription_chain_cancel"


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
                status TEXT NOT NULL DEFAULT 'paid', created_at TEXT NOT NULL,
                recurring_consent_version TEXT,
                recurring_consent_text_hash TEXT,
                recurring_consent_accepted_at TEXT,
                recurring_consent_action_id TEXT,
                recurring_consent_period_days BIGINT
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
            CREATE TABLE telegram_subscription_update_inbox (
                bot_identity TEXT NOT NULL, update_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL, payload_digest TEXT NOT NULL,
                digest_algorithm_version TEXT NOT NULL,
                digest_key_version TEXT NOT NULL, state TEXT NOT NULL,
                received_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'received',
                chain_initial_charge_id TEXT, sequence_epoch INTEGER,
                failure_reason TEXT, processed_at TEXT,
                cancellation_reconciliation_status TEXT NOT NULL DEFAULT 'not_applicable'
                    CHECK (cancellation_reconciliation_status IN
                        ('not_applicable','pending','completed','needs_review')),
                cancellation_reconciliation_reason TEXT,
                PRIMARY KEY (bot_identity, update_id)
            );
            CREATE TABLE telegram_subscription_update_conflicts (
                bot_identity TEXT NOT NULL, update_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL, incoming_fingerprint TEXT NOT NULL,
                received_at TEXT NOT NULL,
                PRIMARY KEY (bot_identity, update_id, incoming_fingerprint)
            );
            CREATE INDEX idx_telegram_subscription_update_canceled_reconciliation_pending
                ON telegram_subscription_update_inbox
                    (received_at,user_id,bot_identity,update_id)
                WHERE status='processed' AND state='canceled'
                  AND cancellation_reconciliation_status='pending';
            INSERT INTO user_authorization_fences
                (user_id, authorization_version, dispatch_blocked, reason, updated_at)
            VALUES
                (731, 1, 0, 'authorized_restore', '2026-12-25T12:00:00+00:00'),
                (732, 1, 0, 'authorized_restore', '2026-12-25T12:00:00+00:00');
            """
        )
        connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days) "
            "VALUES (?,?,?,?,?,?,'paid',?,?,?,?,?,?)",
            (
                INITIAL_CHARGE_ID, PAYLOAD, USER_ID, PLAN, CURRENCY, AMOUNT,
                NOW.isoformat(), CONSENT_VERSION, CONSENT_HASH, NOW.isoformat(),
                CONSENT_ACTION_ID, 30,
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
def update_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "wp-b43-subscription-updates.sqlite3"
    _create_database(path)
    monkeypatch.setattr(update_service, "_backend", lambda: "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", KEY_HEX)
    monkeypatch.setattr(update_service, "_now", lambda: NOW)
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _one(path: Path, query: str, args: tuple = ()):
    with closing(_connect(path)) as connection:
        return connection.execute(query, args).fetchone()


def _record_update(
    *, update_id: int, state: str = "canceled",
    user_id: int = USER_ID, invoice_payload: str = PAYLOAD,
) -> str:
    return update_service.record_subscription_update(
        bot_identity=BOT_IDENTITY,
        update_id=update_id,
        user_id=user_id,
        invoice_payload=invoice_payload,
        state=state,
    )


def _seed_cancellation_operation(path: Path, *, running: bool) -> None:
    keyring = load_payment_hmac_keyring()
    aliases = keyring.payment_identity_aliases(
        user_id=USER_ID,
        provider="telegram",
        operation_type=CANCEL_OPERATION_TYPE,
        reference_kind=CANCEL_REFERENCE_KIND,
        provider_reference=INITIAL_CHARGE_ID,
    )
    identity = aliases[0]
    fingerprint_schema = PaymentFingerprintSchema(
        operation_type=CANCEL_OPERATION_TYPE,
        version=1,
        allowed_fields=frozenset({"plan_code", "currency_code", "amount_units"}),
    )
    fingerprint = build_payment_operation_fingerprint(
        schema=fingerprint_schema,
        operation_type=CANCEL_OPERATION_TYPE,
        user_id=USER_ID,
        provider="telegram",
        parameters={
            "plan_code": PLAN,
            "currency_code": CURRENCY,
            "amount_units": AMOUNT,
        },
    )
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(),
        domain=ExternalOperationDomain.PAYMENT,
        operation_type=CANCEL_OPERATION_TYPE,
        provider="telegram",
        fingerprint=fingerprint,
        created_at=NOW,
        user_id=USER_ID,
        external_reference_hash=identity.external_reference_hash,
        reference_algorithm_version=identity.reference_algorithm_version,
        reference_key_version=identity.reference_key_version,
        fingerprint_schema_version=1,
    )
    manager = update_service._manager()
    coordinator = ExternalOperationCoordinator(
        object(),
        clock=lambda: NOW,
        lease_policy=lambda _domain, _operation_type: timedelta(minutes=5),
    )
    with manager.subscription_cancellation_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(USER_ID)
        uow.payment.lock_payment_scope(USER_ID)
        coordinator.prepare_in(
            uow.external_operations,
            envelope,
            actor_ref_hash=None,
            identity_aliases=aliases,
        )
        if running:
            _, lease = coordinator.claim_in(
                uow.external_operations,
                envelope.operation_id,
                owner_id="wp-b43-test-worker",
                actor_ref_hash=None,
            )
            coordinator.mark_running_in(
                uow.external_operations,
                envelope.operation_id,
                lease_token=lease.lease_token,
                fencing_version=lease.fencing_version,
                actor_ref_hash=None,
            )




def test_recovery_scan_returns_oldest_received_receipt_per_user_without_sensitive_fields(
    update_db: Path,
):
    assert _record_update(update_id=2101, state="canceled") == "inserted"
    assert _record_update(update_id=2102, state="active") == "inserted"
    assert _record_update(
        update_id=2201, state="failed", user_id=OTHER_USER_ID,
        invoice_payload="ab:premium:732:wp-b43-test",
    ) == "inserted"
    with closing(_connect(update_db)) as connection:
        connection.execute(
            "UPDATE telegram_subscription_update_inbox SET status='needs_review' "
            "WHERE bot_identity=? AND update_id=?",
            (BOT_IDENTITY, 2102),
        )
        connection.commit()

    candidates = update_service.scan_pending_subscription_update_recovery_candidates(
        after_user_id=None, limit=10,
    )

    assert [(item.user_id, item.update_id, item.state) for item in candidates] == [
        (USER_ID, 2101, "canceled"),
        (OTHER_USER_ID, 2201, "failed"),
    ]
    assert all(not hasattr(item, "payload_digest") for item in candidates)
    assert all(not hasattr(item, "invoice_payload") for item in candidates)
    assert all(item.received_at == NOW for item in candidates)


def test_recovery_scan_uses_user_id_keyset_pagination(update_db: Path):
    _record_update(update_id=2301, user_id=USER_ID)
    _record_update(
        update_id=2302, user_id=OTHER_USER_ID,
        invoice_payload="ab:premium:732:wp-b43-test",
    )

    first_page = update_service.scan_pending_subscription_update_recovery_candidates(
        after_user_id=None, limit=1,
    )
    second_page = update_service.scan_pending_subscription_update_recovery_candidates(
        after_user_id=first_page[-1].user_id, limit=1,
    )
    final_page = update_service.scan_pending_subscription_update_recovery_candidates(
        after_user_id=second_page[-1].user_id, limit=1,
    )

    assert [item.user_id for item in first_page] == [USER_ID]
    assert [item.user_id for item in second_page] == [OTHER_USER_ID]
    assert final_page == ()


@pytest.mark.parametrize("limit", [0, -1, 101, True, 1.5])
def test_recovery_scan_rejects_invalid_page_size_before_database_access(
    update_db: Path, limit,
):
    with pytest.raises(ValueError, match="limit"):
        update_service.scan_pending_subscription_update_recovery_candidates(
            after_user_id=None, limit=limit,
        )


@pytest.mark.parametrize("after_user_id", [0, -1, True, "731"])
def test_recovery_scan_rejects_invalid_user_cursor_before_database_access(
    update_db: Path, after_user_id,
):
    with pytest.raises(ValueError, match="after_user_id"):
        update_service.scan_pending_subscription_update_recovery_candidates(
            after_user_id=after_user_id, limit=10,
        )


def test_provider_active_state_cannot_enable_auto_renew_without_user_consent(
    update_db: Path,
):
    with closing(_connect(update_db)) as connection:
        connection.execute(
            "UPDATE payments SET recurring_consent_text_hash=NULL "
            "WHERE charge_id=?",
            (INITIAL_CHARGE_ID,),
        )
        connection.commit()

    assert _record_update(update_id=1400, state="active") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1400, user_id=USER_ID,
    ) == "needs_review"

    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 1
    assert _one(
        update_db,
        "SELECT auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )[0] == "enabled"
    assert _one(
        update_db,
        "SELECT status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1400),
    )[0] == "needs_review"

def test_late_active_update_cannot_reenable_review_required_chain(update_db: Path):
    with closing(_connect(update_db)) as connection:
        connection.execute(
            "UPDATE telegram_subscription_chains "
            "SET state='review_required',auto_renew='disabled' "
            "WHERE initial_charge_id=?",
            (INITIAL_CHARGE_ID,),
        )
        connection.execute(
            "UPDATE subscriptions SET auto_renew=0 WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    assert _record_update(update_id=1000, state="active") == "inserted"

    result = update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1000, user_id=USER_ID,
    )

    assert result == "needs_review"
    subscription = _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )
    chain = _one(
        update_db,
        "SELECT auto_renew,state FROM telegram_subscription_chains "
        "WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )
    receipt = _one(
        update_db,
        "SELECT status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1000),
    )
    assert subscription["auto_renew"] == 0
    assert chain["auto_renew"] == "disabled"
    assert chain["state"] == "review_required"
    assert receipt["status"] == "needs_review"


def test_late_canceled_update_disables_renewal_without_clearing_chain_review(update_db: Path):
    with closing(_connect(update_db)) as connection:
        connection.execute(
            "UPDATE telegram_subscription_chains "
            "SET state='review_required',auto_renew='enabled' "
            "WHERE initial_charge_id=?",
            (INITIAL_CHARGE_ID,),
        )
        connection.execute(
            "UPDATE subscriptions SET auto_renew=1 WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    assert _record_update(update_id=999, state="canceled") == "inserted"

    result = update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=999, user_id=USER_ID,
    )

    assert result == "processed"
    subscription = _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )
    chain = _one(
        update_db,
        "SELECT auto_renew,state FROM telegram_subscription_chains "
        "WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )
    assert subscription["auto_renew"] == 0
    assert chain["auto_renew"] == "disabled"
    assert chain["state"] == "review_required"


def test_canceled_update_disables_only_auto_renew_and_preserves_paid_entitlement(
    update_db: Path,
):
    assert _record_update(update_id=1001) == "inserted"

    result = update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1001, user_id=USER_ID,
    )

    assert result == "processed"
    subscription = _one(
        update_db,
        "SELECT auto_renew,expires_at,last_payment_charge_id FROM subscriptions WHERE user_id=?",
        (USER_ID,),
    )
    chain = _one(
        update_db,
        "SELECT auto_renew,expires_at,last_charge_id,state FROM telegram_subscription_chains "
        "WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )
    assert subscription["auto_renew"] == 0
    assert subscription["expires_at"] == EXPIRES_AT.isoformat()
    assert subscription["last_payment_charge_id"] == INITIAL_CHARGE_ID
    assert chain["auto_renew"] == "disabled"
    assert chain["expires_at"] == EXPIRES_AT.isoformat()
    assert chain["last_charge_id"] == INITIAL_CHARGE_ID
    assert chain["state"] == "active"
    assert _one(update_db, "SELECT COUNT(*) FROM payments")[0] == 1
    receipt = _one(
        update_db,
        "SELECT status,chain_initial_charge_id,sequence_epoch FROM "
        "telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1001),
    )
    assert tuple(receipt) == ("processed", INITIAL_CHARGE_ID, 1)
    assert _one(
        update_db,
        "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1001),
    )[0] == "pending"


def test_canceled_update_moves_ambiguous_api_operation_to_needs_review_not_succeeded(
    update_db: Path,
):
    _seed_cancellation_operation(update_db, running=True)
    _record_update(update_id=1002)

    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1002, user_id=USER_ID,
    ) == "processed"
    assert update_service.reconcile_canceled_subscription_operation(
        bot_identity=BOT_IDENTITY, update_id=1002, user_id=USER_ID,
    ) == "reconciled"
    assert update_service.reconcile_canceled_subscription_operation(
        bot_identity=BOT_IDENTITY, update_id=1002, user_id=USER_ID,
    ) == "already_reconciled"
    assert _one(
        update_db,
        "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1002),
    )[0] == "completed"

    operation = _one(
        update_db,
        "SELECT status,completed_at,lease_token FROM external_operations "
        "WHERE operation_type=?",
        (CANCEL_OPERATION_TYPE,),
    )
    assert tuple(operation) == ("needs_review", None, None)
    audit = _one(
        update_db,
        "SELECT action_code,prior_status,resulting_status FROM external_operation_audit_events "
        "WHERE operation_id=(SELECT operation_id FROM external_operations WHERE operation_type=?) "
        "AND action_code='operation_target_state_confirmed_cause_unverified'",
        (CANCEL_OPERATION_TYPE,),
    )
    assert tuple(audit) == (
        "operation_target_state_confirmed_cause_unverified", "running", "needs_review",
    )


def test_duplicate_delivery_is_idempotent(update_db: Path):
    assert _record_update(update_id=1003) == "inserted"
    assert _record_update(update_id=1003) == "duplicate"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1003, user_id=USER_ID,
    ) == "processed"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1003, user_id=USER_ID,
    ) == "already_processed"
    assert _one(update_db, "SELECT COUNT(*) FROM telegram_subscription_update_inbox")[0] == 1
    assert _one(update_db, "SELECT COUNT(*) FROM external_operation_audit_events")[0] == 0
    assert _one(
        update_db, "SELECT COUNT(*) FROM payments WHERE status='paid'"
    )[0] == 1


def test_conflicting_duplicate_update_id_is_quarantined_without_overwriting_receipt(
    update_db: Path,
):
    assert _record_update(update_id=1002, state="canceled") == "inserted"

    assert _record_update(
        update_id=1002,
        state="active",
        user_id=OTHER_USER_ID,
        invoice_payload="different-invoice-payload",
    ) == "conflict"

    receipt = _one(
        update_db,
        "SELECT user_id,state,status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1002),
    )
    assert tuple(receipt) == (USER_ID, "canceled", "needs_review")
    assert _one(
        update_db,
        "SELECT failure_reason FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1002),
    )[0] == "Conflicting Telegram subscription update reused this bot/update identity"
    assert _one(
        update_db,
        "SELECT COUNT(*) FROM telegram_subscription_update_conflicts "
        "WHERE bot_identity=? AND update_id=? AND user_id=?",
        (BOT_IDENTITY, 1002, OTHER_USER_ID),
    )[0] == 1


def test_conflicting_delivery_after_processed_update_does_not_rewrite_applied_receipt(
    update_db: Path,
):
    assert _record_update(update_id=1004, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1004, user_id=USER_ID,
    ) == "processed"

    assert _record_update(
        update_id=1004,
        state="active",
        user_id=OTHER_USER_ID,
        invoice_payload="different-invoice-payload",
    ) == "conflict"

    receipt = _one(
        update_db,
        "SELECT user_id,state,status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1004),
    )
    assert tuple(receipt) == (USER_ID, "canceled", "processed")
    assert _one(
        update_db,
        "SELECT COUNT(*) FROM telegram_subscription_update_conflicts "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1004),
    )[0] == 1


def test_blocked_authorization_fence_allows_only_canceled_local_update(update_db: Path):
    with closing(_connect(update_db)) as connection:
        connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=2,"
            "dispatch_blocked=1,reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        connection.commit()

    assert _record_update(update_id=1004, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1004, user_id=USER_ID,
    ) == "processed"
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 0

    assert _record_update(update_id=1005, state="active") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1005, user_id=USER_ID,
    ) == "needs_review"
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 0
    receipt = _one(
        update_db,
        "SELECT status FROM telegram_subscription_update_inbox WHERE update_id=?",
        (1005,),
    )
    assert receipt[0] == "needs_review"


def test_invoice_mismatch_and_wrong_user_fail_closed(update_db: Path):
    assert _record_update(
        update_id=1006, invoice_payload="not-the-paid-invoice",
    ) == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1006, user_id=USER_ID,
    ) == "needs_review"
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 1

    assert _record_update(update_id=1007) == "inserted"
    with pytest.raises(LookupError, match="durable subscription update receipt is unavailable"):
        update_service.apply_subscription_update(
            bot_identity=BOT_IDENTITY, update_id=1007, user_id=OTHER_USER_ID,
        )
    assert _one(
        update_db, "SELECT status FROM telegram_subscription_update_inbox WHERE update_id=?",
        (1007,),
    )[0] == "received"


def test_stale_update_id_is_retained_for_review(update_db: Path):
    assert _record_update(update_id=1010, state="active") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1010, user_id=USER_ID,
    ) == "processed"

    assert _record_update(update_id=1009, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1009, user_id=USER_ID,
    ) == "needs_review"
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 1
    assert _one(
        update_db, "SELECT status FROM telegram_subscription_update_inbox WHERE update_id=?",
        (1009,),
    )[0] == "needs_review"



def test_t2_failure_keeps_t1_receipt_and_retry_applies_once(update_db: Path):
    assert _record_update(update_id=1011, state="canceled") == "inserted"

    with closing(_connect(update_db)) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_subscription_auto_renew_disable
            BEFORE UPDATE OF auto_renew ON subscriptions
            WHEN NEW.auto_renew=0
            BEGIN
                SELECT RAISE(ABORT, 'forced T2 failure');
            END;
            """
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="forced T2 failure"):
        update_service.apply_subscription_update(
            bot_identity=BOT_IDENTITY, update_id=1011, user_id=USER_ID,
        )

    receipt_after_failure = _one(
        update_db,
        "SELECT status,chain_initial_charge_id,sequence_epoch "
        "FROM telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1011),
    )
    assert tuple(receipt_after_failure) == ("received", None, None)
    assert _one(
        update_db,
        "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1011),
    )[0] == "not_applicable"
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 1
    assert _one(
        update_db, "SELECT auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=?",
        (INITIAL_CHARGE_ID,),
    )[0] == "enabled"

    with closing(_connect(update_db)) as connection:
        connection.execute("DROP TRIGGER reject_subscription_auto_renew_disable")
        connection.commit()

    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1011, user_id=USER_ID,
    ) == "processed"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1011, user_id=USER_ID,
    ) == "already_processed"
    assert tuple(_one(
        update_db,
        "SELECT status,chain_initial_charge_id,sequence_epoch "
        "FROM telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1011),
    )) == ("processed", INITIAL_CHARGE_ID, 1)
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 0


def test_new_sequence_epoch_is_allowed_after_seven_day_gap(update_db: Path, monkeypatch):
    assert _record_update(update_id=1200, state="active") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1200, user_id=USER_ID,
    ) == "processed"

    after_gap = NOW + timedelta(days=8)
    monkeypatch.setattr(update_service, "_now", lambda: after_gap)
    # Telegram update_id values may be reset/randomized after a week without updates.
    assert _record_update(update_id=7, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=7, user_id=USER_ID,
    ) == "processed"

    receipt = _one(
        update_db,
        "SELECT status,sequence_epoch FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 7),
    )
    assert tuple(receipt) == ("processed", 2)
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 0


def test_new_sequence_epoch_is_blocked_while_earlier_receipt_is_pending(
    update_db: Path, monkeypatch,
):
    assert _record_update(update_id=1300, state="active") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1300, user_id=USER_ID,
    ) == "processed"

    after_gap = NOW + timedelta(days=8)
    monkeypatch.setattr(update_service, "_now", lambda: after_gap)
    assert _record_update(update_id=4, state="failed") == "inserted"
    assert _record_update(update_id=5, state="canceled") == "inserted"

    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=5, user_id=USER_ID,
    ) == "needs_review"
    pending = _one(
        update_db,
        "SELECT status,sequence_epoch FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 5),
    )
    assert tuple(pending) == ("needs_review", None)
    assert _one(
        update_db, "SELECT auto_renew FROM subscriptions WHERE user_id=?", (USER_ID,)
    )[0] == 1


def test_canceled_update_quarantines_prepared_cancellation_operation(
    update_db: Path,
):
    _seed_cancellation_operation(update_db, running=False)

    assert _record_update(update_id=1006, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1006, user_id=USER_ID,
    ) == "processed"

    assert update_service.reconcile_canceled_subscription_operation(
        bot_identity=BOT_IDENTITY, update_id=1006, user_id=USER_ID,
    ) == "reconciled"
    assert _one(
        update_db,
        "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1006),
    )[0] == "completed"

    operation = _one(
        update_db,
        "SELECT status,completed_at,lease_token FROM external_operations "
        "WHERE operation_type=?",
        (CANCEL_OPERATION_TYPE,),
    )
    assert tuple(operation) == ("needs_review", None, None)
    audit = _one(
        update_db,
        "SELECT action_code,prior_status,resulting_status FROM external_operation_audit_events "
        "WHERE operation_id=(SELECT operation_id FROM external_operations WHERE operation_type=?) "
        "AND action_code='operation_target_state_confirmed_cause_unverified' "
        "ORDER BY created_at DESC LIMIT 1",
        (CANCEL_OPERATION_TYPE,),
    )
    assert tuple(audit) == (
        "operation_target_state_confirmed_cause_unverified", "prepared", "needs_review",
    )


def test_duplicate_delivery_uses_pinned_hmac_key_after_rotation(
    update_db: Path, monkeypatch: pytest.MonkeyPatch,
):
    assert _record_update(update_id=1401, state="canceled") == "inserted"
    original = _one(
        update_db,
        "SELECT payload_digest,digest_key_version FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1401),
    )
    assert original["digest_key_version"] == "V1"

    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V2")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V2", "22" * 32)

    assert _record_update(update_id=1401, state="canceled") == "duplicate"
    replayed = _one(
        update_db,
        "SELECT payload_digest,digest_key_version,status "
        "FROM telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1401),
    )
    assert tuple(replayed) == (original["payload_digest"], "V1", "received")


def test_duplicate_delivery_fails_closed_when_pinned_hmac_key_is_not_retained(
    update_db: Path, monkeypatch: pytest.MonkeyPatch,
):
    assert _record_update(update_id=1402, state="canceled") == "inserted"
    original = _one(
        update_db,
        "SELECT payload_digest,digest_key_version,status "
        "FROM telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1402),
    )
    assert original["digest_key_version"] == "V1"

    monkeypatch.delenv("PAYMENT_HMAC_KEY_V1")
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V2")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V2", "22" * 32)

    with pytest.raises(
        RuntimeError,
        match="HMAC key version for the existing subscription receipt is unavailable",
    ):
        _record_update(update_id=1402, state="canceled")

    unchanged = _one(
        update_db,
        "SELECT payload_digest,digest_key_version,status "
        "FROM telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1402),
    )
    assert tuple(unchanged) == tuple(original)


def test_active_and_failed_updates_do_not_enter_cancellation_reconciliation_queue(update_db: Path):
    for update_id, state in ((1501, "active"), (1502, "failed")):
        assert _record_update(update_id=update_id, state=state) == "inserted"
        assert update_service.apply_subscription_update(
            bot_identity=BOT_IDENTITY, update_id=update_id, user_id=USER_ID,
        ) == "processed"
        assert _one(
            update_db,
            "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND update_id=?",
            (BOT_IDENTITY, update_id),
        )[0] == "not_applicable"


def test_processed_canceled_reconciliation_scan_uses_composite_keyset_without_sensitive_fields(
    update_db: Path,
):
    timestamp = NOW.isoformat(timespec="microseconds").replace("+00:00", "Z")
    with closing(_connect(update_db)) as connection:
        for user_id, update_id in ((USER_ID, 1601), (USER_ID, 1602), (OTHER_USER_ID, 1603)):
            connection.execute(
                "INSERT INTO telegram_subscription_update_inbox "
                "(bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
                "digest_key_version,state,received_at,status,chain_initial_charge_id,"
                "sequence_epoch,processed_at,cancellation_reconciliation_status) "
                "VALUES (?,?,?,?,?,?, 'canceled',?,'processed',?,1,?,'pending')",
                (BOT_IDENTITY, update_id, user_id, "a" * 64, "hmac-sha256-v1",
                 "V1", timestamp, INITIAL_CHARGE_ID, timestamp),
            )
        connection.commit()

    first_page = update_service.scan_pending_canceled_subscription_reconciliations(limit=2)
    second_page = update_service.scan_pending_canceled_subscription_reconciliations(
        after=first_page[-1], limit=2,
    )
    assert [(item.user_id, item.update_id) for item in first_page] == [
        (USER_ID, 1601), (USER_ID, 1602),
    ]
    assert [(item.user_id, item.update_id) for item in second_page] == [
        (OTHER_USER_ID, 1603),
    ]
    assert set(first_page[0].__dataclass_fields__) == {
        "user_id", "bot_identity", "update_id", "state", "received_at",
    }


def test_deterministic_reconciliation_gap_is_parked_and_removed_from_scan(update_db: Path):
    assert _record_update(update_id=1604, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1604, user_id=USER_ID,
    ) == "processed"

    assert update_service.reconcile_canceled_subscription_operation(
        bot_identity=BOT_IDENTITY, update_id=1604, user_id=USER_ID,
    ) == "no_matching_cancellation_operation"
    marker = _one(
        update_db,
        "SELECT cancellation_reconciliation_status,cancellation_reconciliation_reason "
        "FROM telegram_subscription_update_inbox WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1604),
    )
    assert tuple(marker) == ("needs_review", "no_matching_cancellation_operation")
    assert all(
        item.update_id != 1604
        for item in update_service.scan_pending_canceled_subscription_reconciliations()
    )


def test_reconciliation_marker_failure_rolls_back_external_operation_and_audit(update_db: Path):
    _seed_cancellation_operation(update_db, running=True)
    assert _record_update(update_id=1605, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1605, user_id=USER_ID,
    ) == "processed"
    before_audit = _one(update_db, "SELECT COUNT(*) FROM external_operation_audit_events")[0]

    with closing(_connect(update_db)) as connection:
        connection.execute(
            "CREATE TRIGGER reject_cancellation_reconciliation_marker "
            "BEFORE UPDATE OF cancellation_reconciliation_status "
            "ON telegram_subscription_update_inbox BEGIN "
            "SELECT RAISE(ABORT, 'forced marker failure'); END"
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="forced marker failure"):
        update_service.reconcile_canceled_subscription_operation(
            bot_identity=BOT_IDENTITY, update_id=1605, user_id=USER_ID,
        )

    assert _one(
        update_db,
        "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1605),
    )[0] == "pending"
    assert _one(
        update_db,
        "SELECT status FROM external_operations WHERE operation_type=?",
        (CANCEL_OPERATION_TYPE,),
    )[0] == "running"
    assert _one(update_db, "SELECT COUNT(*) FROM external_operation_audit_events")[0] == before_audit


def test_concurrent_reconciliation_workers_create_one_transition_and_one_audit(update_db: Path):
    _seed_cancellation_operation(update_db, running=True)
    assert _record_update(update_id=1606, state="canceled") == "inserted"
    assert update_service.apply_subscription_update(
        bot_identity=BOT_IDENTITY, update_id=1606, user_id=USER_ID,
    ) == "processed"
    barrier = Barrier(2)

    def reconcile():
        barrier.wait(timeout=5)
        return update_service.reconcile_canceled_subscription_operation(
            bot_identity=BOT_IDENTITY, update_id=1606, user_id=USER_ID,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reconcile) for _ in range(2)]
        outcomes = [future.result(timeout=10) for future in futures]

    assert set(outcomes) == {"reconciled", "already_reconciled"}
    assert _one(
        update_db,
        "SELECT cancellation_reconciliation_status FROM telegram_subscription_update_inbox "
        "WHERE bot_identity=? AND update_id=?",
        (BOT_IDENTITY, 1606),
    )[0] == "completed"
    assert _one(
        update_db,
        "SELECT COUNT(*) FROM external_operation_audit_events "
        "WHERE action_code='operation_target_state_confirmed_cause_unverified'",
    )[0] == 1
