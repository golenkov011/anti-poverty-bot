import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace

import pytest

import storage
import commercial_storage as cs
import payment_confirmation_service as payment_confirmation
import subscription_update_service as subscription_updates
from sqlite_migrations import apply_sqlite_migrations


@pytest.fixture
def payment_db(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "payment-events.sqlite3"))
    monkeypatch.setenv("SQLITE_DB_PATH", storage.DB_PATH)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    storage.init_db()
    cs.init_commercial_db()
    apply_sqlite_migrations(storage.DB_PATH, allow_unversioned_baseline=True)
    with storage.get_db() as conn:
        test_user_ids = (
            *range(7001, 7036), 7101, 7102, 7103, 7999, 9001,
        )
        conn.executemany(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,1,0,'authorized_restore',?)",
            [(user_id, datetime.now(timezone.utc).isoformat()) for user_id in test_user_ids],
        )
        conn.commit()


def _buy_after_explicit_consent(message, commercial):
    message.text = commercial._recurring_consent_disclosure("helper", 300)
    return asyncio.run(
        commercial._buy(
            message, "helper", recurring_consent_action_id="test-consent-action"
        )
    )


def _stub_invoice_operation(monkeypatch, commercial):
    """Stub the current payment-operation service boundary used by /buy."""
    calls = {"finish": []}

    def reserve(**kwargs):
        calls["reserve"] = kwargs
        return "operation-id"

    def start(**kwargs):
        calls["start"] = kwargs
        return "lease-token", 1

    def finish(**kwargs):
        calls["finish"].append(kwargs)

    monkeypatch.setattr(commercial, "reserve_payment_invoice_operation", reserve)
    monkeypatch.setattr(commercial, "start_payment_invoice_operation", start)
    monkeypatch.setattr(commercial, "finish_payment_invoice_operation", finish)
    return calls


def _seed_confirmed_first_payment(
    user_id=7001,
    charge_id="charge-exact-1",
    payload="payload-exact-1",
    *,
    event_user_id=None,
    event_payload=None,
):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.create_payment_intent(user_id, "helper", 300, payload)
    assert cs.record_telegram_payment_event(
        charge_id=charge_id,
        payload=event_payload or payload,
        user_id=user_id if event_user_id is None else event_user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert cs.activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
        is_first_recurring=True,
    )
    return expiry


def test_event_processed_only_after_exact_payment_and_entitlement_commit(payment_db):
    _seed_confirmed_first_payment()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is True
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "processed"


def test_processing_is_idempotent_for_already_processed_event(payment_db):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is True

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is True
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "processed"


def test_event_without_matching_paid_payment_stays_received(payment_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.create_payment_intent(7002, "helper", 300, "payload-no-payment")
    assert cs.record_telegram_payment_event(
        charge_id="charge-no-payment",
        payload="payload-no-payment",
        user_id=7002,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    assert cs.mark_telegram_payment_event_processed("charge-no-payment") is False
    assert cs.get_telegram_payment_event_status("charge-no-payment") == "received"


def test_event_is_not_processed_when_payment_intent_evidence_differs(payment_db):
    _seed_confirmed_first_payment()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET amount=301 WHERE payload=?",
            ("payload-exact-1",),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_event_is_not_processed_when_subscription_chain_no_longer_matches(payment_db):
    _seed_confirmed_first_payment()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscriptions SET last_payment_charge_id=? WHERE user_id=?",
            ("different-charge", 7001),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_event_is_not_processed_when_telegram_event_identity_conflicts(payment_db):
    _seed_confirmed_first_payment(
        user_id=7003,
        charge_id="charge-conflicting-event",
        payload="payload-real-payment",
        event_user_id=7999,
        event_payload="payload-other-user",
    )

    assert cs.mark_telegram_payment_event_processed("charge-conflicting-event") is False
    assert cs.get_telegram_payment_event_status("charge-conflicting-event") == "received"


def _seed_confirmed_renewal(
    *,
    user_id=7004,
    first_charge_id="charge-renewal-first",
    renewal_charge_id="charge-renewal-next",
    payload="payload-renewal",
):
    first_expiry = _seed_confirmed_first_payment(
        user_id=user_id,
        charge_id=first_charge_id,
        payload=payload,
    )
    renewal_expiry = first_expiry + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id=renewal_charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=renewal_expiry,
    )
    assert cs.activate_subscription(
        charge_id=renewal_charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=renewal_expiry,
        is_first_recurring=False,
    )
    return first_expiry, renewal_expiry


def test_exact_subsequent_recurring_payment_can_be_processed(payment_db):
    _seed_confirmed_renewal()

    assert cs.mark_telegram_payment_event_processed("charge-renewal-next") is True
    assert cs.get_telegram_payment_event_status("charge-renewal-next") == "processed"


def test_earlier_event_can_be_finalized_after_later_renewal_advances_chain(payment_db):
    _seed_confirmed_renewal(
        user_id=7005,
        first_charge_id="charge-earlier-first",
        renewal_charge_id="charge-later-renewal",
        payload="payload-earlier",
    )

    # The first event remains received while the same subscription chain
    # advances to the later paid renewal.
    assert cs.get_telegram_payment_event_status("charge-earlier-first") == "received"
    assert cs.mark_telegram_payment_event_processed("charge-earlier-first") is True
    assert cs.get_telegram_payment_event_status("charge-earlier-first") == "processed"


def test_refund_terminal_path_resolves_event_without_granting_entitlement(payment_db):
    _seed_confirmed_first_payment(
        user_id=7007,
        charge_id="charge-refund-terminal",
        payload="payload-refund-terminal",
    )

    assert cs.mark_payment_refund_pending("charge-refund-terminal") is True
    assert cs.mark_payment_refunded("charge-refund-terminal") is True

    assert cs.get_telegram_payment_event_status("charge-refund-terminal") == "processed"
    with storage.get_db() as conn:
        payment = conn.execute(
            "SELECT status FROM payments WHERE charge_id=?",
            ("charge-refund-terminal",),
        ).fetchone()
        subscription = conn.execute(
            "SELECT status,auto_renew FROM subscriptions WHERE user_id=?",
            (7007,),
        ).fetchone()
    assert payment["status"] == "refunded"
    assert subscription["status"] == "cancelled"
    assert subscription["auto_renew"] == 0


def test_refunding_older_charge_preserves_newer_active_entitlement(payment_db):
    _seed_confirmed_renewal(
        user_id=7008,
        first_charge_id="charge-old-refund",
        renewal_charge_id="charge-current-entitlement",
        payload="payload-old-refund",
    )

    assert cs.mark_payment_refund_pending("charge-old-refund") is True
    assert cs.mark_payment_refunded("charge-old-refund") is True

    with storage.get_db() as conn:
        subscription = conn.execute(
            "SELECT status,auto_renew,last_payment_charge_id FROM subscriptions WHERE user_id=?",
            (7008,),
        ).fetchone()
        current_payment = conn.execute(
            "SELECT status FROM payments WHERE charge_id=?",
            ("charge-current-entitlement",),
        ).fetchone()
    assert subscription["status"] == "active"
    assert subscription["auto_renew"] == 1
    assert subscription["last_payment_charge_id"] == "charge-current-entitlement"
    assert current_payment["status"] == "paid"


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("currency", "USD"),
        ("is_recurring", 0),
        ("is_first_recurring", None),
        ("expires_at", None),
    ],
)
def test_event_with_invalid_telegram_metadata_is_not_finalized(
    payment_db, column, value
):
    _seed_confirmed_first_payment()
    update_sql = {
        "currency": "UPDATE telegram_payment_events SET currency=? WHERE charge_id=?",
        "is_recurring": "UPDATE telegram_payment_events SET is_recurring=? WHERE charge_id=?",
        "is_first_recurring": (
            "UPDATE telegram_payment_events SET is_first_recurring=? WHERE charge_id=?"
        ),
        "expires_at": "UPDATE telegram_payment_events SET expires_at=? WHERE charge_id=?",
    }[column]
    with storage.get_db() as conn:
        conn.execute(update_sql, (value, "charge-exact-1"))
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_event_expiry_later_than_chain_is_not_finalized(payment_db):
    _seed_confirmed_first_payment()
    later_expiry = datetime.now(timezone.utc) + timedelta(days=90)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_payment_events SET expires_at=? WHERE charge_id=?",
            (later_expiry.isoformat(), "charge-exact-1"),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_missing_latest_paid_payment_prevents_finalization(payment_db):
    _seed_confirmed_renewal(
        user_id=7009,
        first_charge_id="charge-missing-latest-first",
        renewal_charge_id="charge-missing-latest-renewal",
        payload="payload-missing-latest",
    )
    with storage.get_db() as conn:
        conn.execute(
            "DELETE FROM payments WHERE charge_id=?",
            ("charge-missing-latest-renewal",),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed(
        "charge-missing-latest-renewal"
    ) is False
    assert (
        cs.get_telegram_payment_event_status("charge-missing-latest-renewal")
        == "received"
    )


def test_payment_plan_mismatch_prevents_finalization(payment_db):
    _seed_confirmed_first_payment()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payments SET plan='premium' WHERE charge_id=?",
            ("charge-exact-1",),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_duplicate_subscription_chain_prevents_finalization(payment_db):
    _seed_confirmed_first_payment(
        user_id=7010,
        charge_id="charge-duplicate-chain",
        payload="payload-duplicate-chain",
    )
    with storage.get_db() as conn:
        original = conn.execute(
            "SELECT user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,review_reason,created_at,updated_at "
            "FROM telegram_subscription_chains WHERE initial_charge_id=?",
            ("charge-duplicate-chain",),
        ).fetchone()
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,review_reason,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "charge-duplicate-chain-shadow",
                original["user_id"],
                original["invoice_payload"],
                original["plan"],
                original["currency"],
                original["amount"],
                original["last_charge_id"],
                original["starts_at"],
                original["expires_at"],
                original["auto_renew"],
                original["state"],
                original["review_reason"],
                original["created_at"],
                original["updated_at"],
            ),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-duplicate-chain") is False
    assert cs.get_telegram_payment_event_status("charge-duplicate-chain") == "received"


def test_finalization_database_failure_rolls_back_event_status(payment_db, monkeypatch):
    _seed_confirmed_first_payment()
    original_execute = cs._execute

    def fail_before_finalization_update(conn, query, params=()):
        if (
            "UPDATE telegram_payment_events SET status='processed'" in query
            and "WHERE charge_id=?" in query
        ):
            raise RuntimeError("injected finalization write failure")
        return original_execute(conn, query, params)

    monkeypatch.setattr(cs, "_execute", fail_before_finalization_update)
    with pytest.raises(RuntimeError, match="injected finalization write failure"):
        cs.mark_telegram_payment_event_processed("charge-exact-1")

    monkeypatch.setattr(cs, "_execute", original_execute)
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_concurrent_finalization_is_idempotent_across_connections(payment_db):
    _seed_confirmed_first_payment()
    start = Barrier(2)

    def finalize():
        start.wait(timeout=5)
        return cs.mark_telegram_payment_event_processed("charge-exact-1")

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(finalize) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert results == [True, True]
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "processed"


def test_inactive_subscription_chain_prevents_finalization(payment_db):
    _seed_confirmed_first_payment()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET state='review_required' "
            "WHERE initial_charge_id=?",
            ("charge-exact-1",),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"


def test_subscription_chain_expiry_mismatch_prevents_finalization(payment_db):
    _seed_confirmed_first_payment()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscriptions SET expires_at=? WHERE user_id=?",
            (
                (datetime.now(timezone.utc) + timedelta(days=60)).isoformat(),
                7001,
            ),
        )
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "received"

@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("user_id", 79999),
        ("payload", "different-latest-payload"),
        ("plan", "premium"),
        ("currency", "USD"),
        ("amount", 301),
        ("status", "refund_pending"),
    ],
)
def test_earlier_event_rejects_mismatched_latest_payment_evidence(
    payment_db, column, value
):
    _seed_confirmed_renewal(
        user_id=7011,
        first_charge_id="charge-earlier-valid",
        renewal_charge_id="charge-latest-corrupt",
        payload="payload-latest-corrupt",
    )
    update_sql = {
        "user_id": "UPDATE payments SET user_id=? WHERE charge_id=?",
        "payload": "UPDATE payments SET payload=? WHERE charge_id=?",
        "plan": "UPDATE payments SET plan=? WHERE charge_id=?",
        "currency": "UPDATE payments SET currency=? WHERE charge_id=?",
        "amount": "UPDATE payments SET amount=? WHERE charge_id=?",
        "status": "UPDATE payments SET status=? WHERE charge_id=?",
    }[column]
    with storage.get_db() as conn:
        conn.execute(update_sql, (value, "charge-latest-corrupt"))
        conn.commit()

    assert cs.mark_telegram_payment_event_processed("charge-earlier-valid") is False
    assert cs.get_telegram_payment_event_status("charge-earlier-valid") == "received"



def _insert_pending_payment_review(charge_id, user_id, payload):
    with storage.get_db() as conn:
        event = conn.execute(
            "SELECT currency,amount,is_recurring,is_first_recurring,expires_at "
            "FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        assert event is not None
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at,resolved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
            (
                charge_id,
                user_id,
                payload,
                event["currency"],
                event["amount"],
                event["is_recurring"],
                event["is_first_recurring"],
                event["expires_at"],
                "test review",
                "needs_review",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()


def test_existing_confirmed_review_identity_conflict_is_not_reported_as_recorded(payment_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id="review-identity-collision",
        payload="review-identity-collision-payload",
        user_id=7101,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    _insert_pending_payment_review(
        "review-identity-collision", 7999, "different-review-payload"
    )

    result = payment_confirmation.review_telegram_payment_event(
        charge_id="review-identity-collision",
        user_id=7101,
        reason="durable event requires review",
    )

    assert result is False
    assert cs.get_telegram_payment_event_status("review-identity-collision") == "needs_review"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT user_id,payload,status FROM confirmed_payment_reviews WHERE charge_id=?",
            ("review-identity-collision",),
        ).fetchone()
        event = conn.execute(
            "SELECT failure_reason FROM telegram_payment_events WHERE charge_id=?",
            ("review-identity-collision",),
        ).fetchone()
    assert tuple(review) == (7999, "different-review-payload", "needs_review")
    assert "identity conflicts" in event["failure_reason"].lower()


def test_repeated_exact_payment_review_is_idempotent(payment_db):
    _seed_confirmed_first_payment(
        user_id=7102,
        charge_id="review-idempotent-charge",
        payload="review-idempotent-payload",
    )

    assert payment_confirmation.review_telegram_payment_event(
        charge_id="review-idempotent-charge",
        user_id=7102,
        reason="manual review",
    ) is True
    assert payment_confirmation.review_telegram_payment_event(
        charge_id="review-idempotent-charge",
        user_id=7102,
        reason="manual review retry",
    ) is True

    with storage.get_db() as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("review-idempotent-charge",),
        ).fetchone()[0]
        review = conn.execute(
            "SELECT user_id,payload,status,reason FROM confirmed_payment_reviews WHERE charge_id=?",
            ("review-idempotent-charge",),
        ).fetchone()
    assert rows == 1
    assert tuple(review) == (
        7102, "review-idempotent-payload", "needs_review", "manual review retry"
    )
    assert cs.get_telegram_payment_event_status("review-idempotent-charge") == "needs_review"


def test_review_reopens_matching_resolved_row_when_event_still_needs_review(payment_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.create_payment_intent(
        7103, "helper", 300, "review-reopen-payload"
    )
    assert cs.record_telegram_payment_event(
        charge_id="review-reopen-charge",
        payload="review-reopen-payload",
        user_id=7103,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert cs.record_confirmed_payment_for_review(
        charge_id="review-reopen-charge",
        payload="review-reopen-payload",
        user_id=7103,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="initial review",
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=?",
            (datetime.now(timezone.utc).isoformat(), "review-reopen-charge"),
        )
        conn.commit()

    assert payment_confirmation.review_telegram_payment_event(
        charge_id="review-reopen-charge",
        user_id=7103,
        reason="event remains unresolved",
    ) is True

    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at,reason FROM confirmed_payment_reviews "
            "WHERE charge_id=?",
            ("review-reopen-charge",),
        ).fetchone()
    assert review["status"] == "needs_review"
    assert review["resolved_at"] is None
    assert review["reason"] == "event remains unresolved"


def test_admin_reconciliation_rejects_conflicting_review_row_identity(payment_db):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_review("charge-exact-1", "manual review")
    _insert_pending_payment_review(
        "charge-exact-1", 7999, "different-review-payload"
    )

    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "needs_review"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT user_id,payload,status FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()
    assert tuple(review) == (7999, "different-review-payload", "needs_review")


def test_admin_reconciliation_uses_exact_evidence_and_resolves_review(payment_db):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_review("charge-exact-1", "manual review")
    _insert_pending_payment_review("charge-exact-1", 7001, "payload-exact-1")

    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is True
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "processed"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()
    assert review["status"] == "resolved"
    assert review["resolved_at"] is not None


@pytest.mark.parametrize(
    ("mutation_sql", "value"),
    [
        ("UPDATE payment_intents SET user_id=? WHERE payload=?", 79999),
        ("UPDATE payment_intents SET plan=? WHERE payload=?", "premium"),
        ("UPDATE payment_intents SET currency=? WHERE payload=?", "USD"),
        ("UPDATE payment_intents SET amount=? WHERE payload=?", 301),
        ("UPDATE payment_intents SET status=? WHERE payload=?", "expired"),
    ],
)
def test_admin_reconciliation_rejects_mismatched_intent_and_preserves_review(
    payment_db, mutation_sql, value
):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_review("charge-exact-1", "manual review")
    _insert_pending_payment_review("charge-exact-1", 7001, "payload-exact-1")
    with storage.get_db() as conn:
        conn.execute(mutation_sql, (value, "payload-exact-1"))
        conn.commit()

    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "needs_review"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()
    assert review["status"] == "needs_review"
    assert review["resolved_at"] is None


def test_admin_reconciliation_rejects_missing_payment_intent(payment_db):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_review("charge-exact-1", "manual review")
    _insert_pending_payment_review("charge-exact-1", 7001, "payload-exact-1")
    with storage.get_db() as conn:
        conn.execute(
            "DELETE FROM payment_intents WHERE payload=?",
            ("payload-exact-1",),
        )
        conn.commit()

    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is False
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "needs_review"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()
    assert review["status"] == "needs_review"
    assert review["resolved_at"] is None


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("user_id", 79999),
        ("payload", "wrong-renewal-payload"),
        ("plan", "premium"),
        ("currency", "USD"),
        ("amount", 301),
        ("status", "refund_pending"),
    ],
)
def test_admin_reconciliation_rejects_mismatched_latest_renewal_evidence(
    payment_db, column, value
):
    _seed_confirmed_renewal(
        user_id=7012,
        first_charge_id="charge-admin-earlier",
        renewal_charge_id="charge-admin-latest",
        payload="payload-admin-renewal",
    )
    assert cs.mark_telegram_payment_event_review("charge-admin-earlier", "manual review")
    _insert_pending_payment_review(
        "charge-admin-earlier", 7012, "payload-admin-renewal"
    )
    update_sql = {
        "user_id": "UPDATE payments SET user_id=? WHERE charge_id=?",
        "payload": "UPDATE payments SET payload=? WHERE charge_id=?",
        "plan": "UPDATE payments SET plan=? WHERE charge_id=?",
        "currency": "UPDATE payments SET currency=? WHERE charge_id=?",
        "amount": "UPDATE payments SET amount=? WHERE charge_id=?",
        "status": "UPDATE payments SET status=? WHERE charge_id=?",
    }[column]
    with storage.get_db() as conn:
        conn.execute(update_sql, (value, "charge-admin-latest"))
        conn.commit()

    assert cs.reconcile_payment_event_as_processed("charge-admin-earlier") is False
    assert (
        cs.get_telegram_payment_event_status("charge-admin-earlier") == "needs_review"
    )
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-admin-earlier",),
        ).fetchone()
    assert review["status"] == "needs_review"
    assert review["resolved_at"] is None


def test_admin_reconciliation_succeeds_without_optional_review_row(payment_db):
    _seed_confirmed_first_payment()
    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is True
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "processed"


def test_admin_reconciliation_preserves_already_processed_return_behavior(payment_db):
    _seed_confirmed_first_payment()
    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is True
    with storage.get_db() as conn:
        before = conn.execute(
            "SELECT processed_at FROM telegram_payment_events WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()["processed_at"]

    assert cs.reconcile_payment_event_as_processed("charge-exact-1") is False
    with storage.get_db() as conn:
        after = conn.execute(
            "SELECT processed_at FROM telegram_payment_events WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()["processed_at"]
    assert after == before


def test_admin_reconciliation_rolls_back_review_when_event_update_fails(
    payment_db, monkeypatch
):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_review("charge-exact-1", "manual review")
    _insert_pending_payment_review("charge-exact-1", 7001, "payload-exact-1")
    original_execute = cs._execute

    def fail_event_transition(conn, query, params=()):
        if (
            "UPDATE telegram_payment_events SET status='processed'" in query
            and "WHERE charge_id=? AND status IN ('received','needs_review')" in query
        ):
            raise RuntimeError("injected reconciliation transition failure")
        return original_execute(conn, query, params)

    monkeypatch.setattr(cs, "_execute", fail_event_transition)
    with pytest.raises(RuntimeError, match="injected reconciliation transition failure"):
        cs.reconcile_payment_event_as_processed("charge-exact-1")
    monkeypatch.setattr(cs, "_execute", original_execute)

    assert cs.get_telegram_payment_event_status("charge-exact-1") == "needs_review"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()
    assert review["status"] == "needs_review"
    assert review["resolved_at"] is None


def test_concurrent_admin_reconciliation_has_one_transition(payment_db):
    _seed_confirmed_first_payment()
    assert cs.mark_telegram_payment_event_review("charge-exact-1", "manual review")
    _insert_pending_payment_review("charge-exact-1", 7001, "payload-exact-1")
    start = Barrier(2)

    def reconcile():
        start.wait(timeout=5)
        return cs.reconcile_payment_event_as_processed("charge-exact-1")

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(reconcile) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert sorted(results) == [False, True]
    assert cs.get_telegram_payment_event_status("charge-exact-1") == "processed"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status,resolved_at FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-exact-1",),
        ).fetchone()
    assert review["status"] == "resolved"
    assert review["resolved_at"] is not None


def _seed_failed_intent_with_exact_paid_review(charge_id="charge-failed-intent"):
    expiry = _seed_confirmed_first_payment(
        user_id=7020,
        charge_id=charge_id,
        payload=f"payload-{charge_id}",
    )
    payload = f"payload-{charge_id}"
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET status='failed' WHERE payload=?",
            (payload,),
        )
        event = conn.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at "
            "FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at,resolved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'needs_review',?,NULL)",
            (
                charge_id,
                event["user_id"],
                event["payload"],
                event["currency"],
                event["amount"],
                event["is_recurring"],
                event["is_first_recurring"],
                event["expires_at"],
                "invoice delivery uncertain",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    assert expiry is not None
    assert cs.mark_telegram_payment_event_review(charge_id, "invoice delivery uncertain")


def test_failed_intent_without_paid_payment_is_not_recoverable(payment_db):
    _seed_confirmed_first_payment(
        user_id=7021,
        charge_id="charge-no-paid-row",
        payload="payload-no-paid-row",
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET status='failed' WHERE payload=?",
            ("payload-no-paid-row",),
        )
        conn.execute(
            "DELETE FROM payments WHERE charge_id=?",
            ("charge-no-paid-row",),
        )
        event = conn.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at "
            "FROM telegram_payment_events WHERE charge_id=?",
            ("charge-no-paid-row",),
        ).fetchone()
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at,resolved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'needs_review',?,NULL)",
            (
                "charge-no-paid-row", event["user_id"], event["payload"],
                event["currency"], event["amount"], event["is_recurring"],
                event["is_first_recurring"], event["expires_at"], "test",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    assert cs.prepare_payment_recovery_confirmation("charge-no-paid-row", 9001) is None


def test_exact_paid_payment_with_failed_intent_is_recoverable_and_activated(payment_db):
    _seed_failed_intent_with_exact_paid_review()
    prepared = cs.prepare_payment_recovery_confirmation("charge-failed-intent", 9001)
    assert prepared is not None
    assert prepared["recovery_mode"] == "existing_payment_record_failed_intent"
    assert cs.claim_payment_recovery_confirmation(
        "charge-failed-intent", 9001, auto_renew=False, bot_identity="test-bot"
    ) is True

    assert cs.recover_confirmed_first_payment("charge-failed-intent", 9001, bot_identity="test-bot") is True
    with storage.get_db() as conn:
        intent = conn.execute(
            "SELECT status FROM payment_intents WHERE payload=?",
            ("payload-charge-failed-intent",),
        ).fetchone()
        payment_count = conn.execute(
            "SELECT COUNT(*) AS count FROM payments WHERE charge_id=?",
            ("charge-failed-intent",),
        ).fetchone()["count"]
        review = conn.execute(
            "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-failed-intent",),
        ).fetchone()
        subscription = conn.execute(
            "SELECT status,telegram_charge_id FROM subscriptions WHERE user_id=?",
            (7020,),
        ).fetchone()
    assert intent["status"] == "paid"
    assert payment_count == 1
    assert review["status"] == "resolved"
    assert subscription["status"] == "active"
    assert subscription["telegram_charge_id"] == "charge-failed-intent"
    assert cs.get_telegram_payment_event_status("charge-failed-intent") == "processed"
    with pytest.raises(ValueError, match="not confirmed"):
        cs.recover_confirmed_first_payment("charge-failed-intent", 9001, bot_identity="test-bot")
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS count FROM payments WHERE charge_id=?",
            ("charge-failed-intent",),
        ).fetchone()["count"] == 1


def test_failed_intent_recovery_rejects_mismatched_paid_payment(payment_db):
    _seed_failed_intent_with_exact_paid_review("charge-mismatch-failed-intent")
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payments SET amount=301 WHERE charge_id=?",
            ("charge-mismatch-failed-intent",),
        )
        conn.commit()
    assert cs.prepare_payment_recovery_confirmation(
        "charge-mismatch-failed-intent", 9001
    ) is None


def test_failed_intent_transition_rolls_back_with_recovery_failure(payment_db):
    _seed_failed_intent_with_exact_paid_review("charge-failed-rollback")
    with storage.get_db() as conn:
        conn.execute("DELETE FROM subscriptions WHERE user_id=?", (7020,))
        conn.execute(
            "DELETE FROM telegram_subscription_chains WHERE initial_charge_id=?",
            ("charge-failed-rollback",),
        )
        conn.commit()
    prepared = cs.prepare_payment_recovery_confirmation("charge-failed-rollback", 9001)
    assert prepared is not None
    assert cs.claim_payment_recovery_confirmation(
        "charge-failed-rollback", 9001, auto_renew=False, bot_identity="test-bot"
    ) is True
    with storage.get_db() as conn:
        conn.execute(
            """
            CREATE TRIGGER fail_recovery_chain_insert
            BEFORE INSERT ON telegram_subscription_chains
            BEGIN
                SELECT RAISE(ABORT, 'injected chain update failure');
            END
            """
        )
        conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="injected chain update failure"):
        cs.recover_confirmed_first_payment(
            "charge-failed-rollback", 9001, bot_identity="test-bot"
        )

    with storage.get_db() as conn:
        intent = conn.execute(
            "SELECT status FROM payment_intents WHERE payload=?",
            ("payload-charge-failed-rollback",),
        ).fetchone()
        subscription = conn.execute(
            "SELECT status,telegram_charge_id FROM subscriptions WHERE user_id=?",
            (7020,),
        ).fetchone()
        review = conn.execute(
            "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-failed-rollback",),
        ).fetchone()
        confirmation = conn.execute(
            "SELECT status FROM payment_recovery_confirmations WHERE charge_id=?",
            ("charge-failed-rollback",),
        ).fetchone()
    assert intent["status"] == "failed"
    assert subscription is None
    assert review["status"] == "needs_review"
    assert confirmation["status"] == "processing"
    assert cs.get_telegram_payment_event_status("charge-failed-rollback") == "needs_review"


def test_buy_invoice_creation_failure_marks_intent_failed(monkeypatch):
    import commercial

    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "support@example.test")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda user_id: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda user_id, version: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda user_id: False)
    async def no_orphan(bot, user_id):
        return False
    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", no_orphan)
    monkeypatch.setattr(commercial, "_plan_price", lambda plan: 300)
    operation_calls = _stub_invoice_operation(monkeypatch, commercial)

    async def fail_invoice(**kwargs):
        import commercial
        raise commercial.TelegramBadRequest(
            method=SimpleNamespace(),
            message="invoice link rejected",
        )
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=7022),
        bot=SimpleNamespace(create_invoice_link=fail_invoice),
        answer=lambda *args, **kwargs: asyncio.sleep(0),
    )
    _buy_after_explicit_consent(message, commercial)
    assert len(operation_calls["finish"]) == 1
    finished = operation_calls["finish"][0]
    assert finished["target"].name == "RETRYABLE_FAILURE"
    assert finished["payload"].startswith("ab:helper:7022:")


@pytest.mark.parametrize(
    "invoice_error",
    [
        asyncio.TimeoutError("invoice request timed out"),
        ConnectionError("connection reset during invoice request"),
        RuntimeError("unclassified invoice creation failure"),
    ],
)
def test_buy_uncertain_invoice_creation_keeps_intent_pending(
    monkeypatch, invoice_error
):
    import commercial

    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "support@example.test")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda user_id: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda user_id, version: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda user_id: False)

    async def no_orphan(bot, user_id):
        return False

    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", no_orphan)
    monkeypatch.setattr(commercial, "_plan_price", lambda plan: 300)
    operation_calls = _stub_invoice_operation(monkeypatch, commercial)
    calls = []

    async def fail_invoice(**kwargs):
        calls.append(kwargs["payload"])
        raise invoice_error

    answers = []

    async def answer(*args, **kwargs):
        answers.append((args, kwargs))

    message = SimpleNamespace(
        from_user=SimpleNamespace(id=7025),
        bot=SimpleNamespace(create_invoice_link=fail_invoice),
        answer=answer,
    )
    _buy_after_explicit_consent(message, commercial)

    assert len(calls) == 1
    assert len(operation_calls["finish"]) == 1
    assert operation_calls["finish"][0]["target"].name == "UNKNOWN"
    assert operation_calls["finish"][0]["payload"] is None
    assert len(answers) == 1
    assert "/paysupport" in answers[0][0][0]


def test_buy_message_delivery_failure_keeps_intent_pending(monkeypatch):
    import commercial

    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "support@example.test")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda user_id: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda user_id, version: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda user_id: False)
    async def no_orphan(bot, user_id):
        return False
    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", no_orphan)
    monkeypatch.setattr(commercial, "_plan_price", lambda plan: 300)
    operation_calls = _stub_invoice_operation(monkeypatch, commercial)
    created = []
    async def create_invoice(**kwargs):
        created.append(kwargs["payload"])
        return "https://t.me/$test-invoice"
    answers = 0
    async def fail_delivery(*args, **kwargs):
        nonlocal answers
        answers += 1
        raise RuntimeError("message delivery uncertain")
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=7023),
        bot=SimpleNamespace(create_invoice_link=create_invoice),
        answer=fail_delivery,
    )
    _buy_after_explicit_consent(message, commercial)
    assert len(created) == 1
    assert len(operation_calls["finish"]) == 1
    assert operation_calls["finish"][0]["target"].name == "SUCCEEDED"
    assert answers == 2


def test_buy_successful_delivery_keeps_intent_pending(monkeypatch):
    import commercial

    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "support@example.test")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda user_id: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda user_id, version: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda user_id: False)
    async def no_orphan(bot, user_id):
        return False
    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", no_orphan)
    monkeypatch.setattr(commercial, "_plan_price", lambda plan: 300)
    operation_calls = _stub_invoice_operation(monkeypatch, commercial)
    async def create_invoice(**kwargs):
        return "https://t.me/$test-invoice"
    answers = []
    async def answer(*args, **kwargs):
        answers.append((args, kwargs))
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=7024),
        bot=SimpleNamespace(create_invoice_link=create_invoice),
        answer=answer,
    )
    _buy_after_explicit_consent(message, commercial)
    assert len(operation_calls["finish"]) == 1
    assert operation_calls["finish"][0]["target"].name == "SUCCEEDED"
    assert len(answers) == 1


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("payments", "user_id", 79999),
        ("payments", "payload", "wrong-payload"),
        ("payments", "plan", "premium"),
        ("payments", "currency", "USD"),
        ("payments", "amount", 301),
        ("payments", "status", "refund_pending"),
        ("telegram_payment_events", "is_first_recurring", 0),
        ("telegram_payment_events", "expires_at", None),
    ],
)
def test_failed_intent_recovery_rejects_mismatched_payment_or_event_identity(
    payment_db, table, column, value
):
    charge_id = "charge-failed-identity"
    _seed_failed_intent_with_exact_paid_review(charge_id)
    with storage.get_db() as conn:
        conn.execute(
            f"UPDATE {table} SET {column}=? WHERE charge_id=?",
            (value, charge_id),
        )
        conn.commit()
    assert cs.prepare_payment_recovery_confirmation(charge_id, 9001) is None


def test_failed_intent_recovery_rejects_another_active_subscription(payment_db):
    charge_id = "charge-failed-other-subscription"
    _seed_failed_intent_with_exact_paid_review(charge_id)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscriptions SET telegram_charge_id=? WHERE user_id=?",
            ("different-active-charge", 7020),
        )
        conn.commit()
    assert cs.prepare_payment_recovery_confirmation(charge_id, 9001) is None


def test_failed_intent_recovery_rejects_expired_telegram_period(payment_db):
    charge_id = "charge-failed-expired"
    _seed_failed_intent_with_exact_paid_review(charge_id)
    expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_payment_events SET expires_at=? WHERE charge_id=?",
            (expired, charge_id),
        )
        conn.execute(
            "UPDATE confirmed_payment_reviews SET expires_at=? WHERE charge_id=?",
            (expired, charge_id),
        )
        conn.commit()
    assert cs.prepare_payment_recovery_confirmation(charge_id, 9001) is None




def _seed_recoverable_renewal(charge_suffix: str, user_id: int):
    first_charge_id = f"charge-recovery-{charge_suffix}-first"
    latest_charge_id = f"charge-recovery-{charge_suffix}-latest"
    candidate_charge_id = f"charge-recovery-{charge_suffix}-candidate"
    payload = f"payload-recovery-{charge_suffix}"
    _first_expiry, latest_expiry = _seed_confirmed_renewal(
        user_id=user_id,
        first_charge_id=first_charge_id,
        renewal_charge_id=latest_charge_id,
        payload=payload,
    )
    candidate_expiry = latest_expiry + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id=candidate_charge_id, payload=payload, user_id=user_id,
        currency="XTR", amount=300, is_recurring=True,
        is_first_recurring=False, expires_at=candidate_expiry,
    )
    assert cs.mark_telegram_payment_event_review(
        candidate_charge_id, "simulated interrupted renewal"
    )
    assert cs.record_confirmed_payment_for_review(
        charge_id=candidate_charge_id, payload=payload, user_id=user_id,
        currency="XTR", amount=300, is_recurring=True,
        is_first_recurring=False, expires_at=candidate_expiry,
        reason="Simulated interrupted renewal",
    )
    return first_charge_id, latest_charge_id, candidate_charge_id, candidate_expiry


def test_confirmed_renewal_recovery_updates_subscription_and_chain_atomically(payment_db):
    first_charge_id, latest_charge_id, candidate_charge_id, candidate_expiry = (
        _seed_recoverable_renewal("positive", 7030)
    )
    user_id = 7030

    prepared = cs.prepare_payment_renewal_recovery_confirmation(
        candidate_charge_id, 9001
    )
    assert prepared is not None
    assert cs.claim_payment_recovery_confirmation(
        candidate_charge_id, 9001, auto_renew=False, bot_identity="test-bot"
    ) is True

    assert cs.recover_confirmed_renewal_payment(
        candidate_charge_id, 9001, bot_identity="test-bot"
    ) is True

    subscription = cs.get_subscription(user_id)
    chain = cs.get_telegram_subscription_chain(first_charge_id)
    assert subscription["last_payment_charge_id"] == candidate_charge_id
    assert subscription["expires_at"] == candidate_expiry.isoformat()
    assert subscription["auto_renew"] == 0
    assert chain["last_charge_id"] == candidate_charge_id
    assert chain["expires_at"] == candidate_expiry.isoformat()
    assert chain["auto_renew"] == "disabled"
    assert chain["state"] == "active"
    assert cs.get_telegram_payment_event_status(candidate_charge_id) == "processed"

    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
            (candidate_charge_id,),
        ).fetchone()
        confirmation = conn.execute(
            "SELECT status FROM payment_recovery_confirmations WHERE charge_id=?",
            (candidate_charge_id,),
        ).fetchone()
    assert review["status"] == "resolved"
    assert confirmation is None



def test_renewal_recovery_uses_exact_processed_hmac_provider_receipt(payment_db, monkeypatch):
    first_charge_id, _latest_charge_id, charge_id, _expiry = (
        _seed_recoverable_renewal("provider-receipt", 7034)
    )
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", "11" * 32)

    assert subscription_updates.record_subscription_update(
        bot_identity="test-bot",
        update_id=731004,
        user_id=7034,
        invoice_payload="payload-recovery-provider-receipt",
        state="canceled",
    ) == "inserted"
    assert subscription_updates.apply_subscription_update(
        bot_identity="test-bot",
        update_id=731004,
        user_id=7034,
    ) == "processed"

    with storage.get_db() as conn:
        receipt = conn.execute(
            "SELECT status,chain_initial_charge_id,sequence_epoch "
            "FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND update_id=?",
            ("test-bot", 731004),
        ).fetchone()
    assert receipt["status"] == "processed"
    assert receipt["chain_initial_charge_id"] == first_charge_id
    assert receipt["sequence_epoch"] == 1

    assert cs.prepare_payment_renewal_recovery_confirmation(charge_id, 9001)
    assert cs.claim_payment_recovery_confirmation(
        charge_id, 9001, auto_renew=False, bot_identity="test-bot"
    ) is True
    assert cs.recover_confirmed_renewal_payment(
        charge_id, 9001, bot_identity="test-bot"
    ) is True

    subscription = cs.get_subscription(7034)
    chain = cs.get_telegram_subscription_chain(first_charge_id)
    assert subscription["auto_renew"] == 0
    assert chain["auto_renew"] == "disabled"
    assert chain["last_charge_id"] == charge_id


def test_renewal_recovery_fails_closed_when_provider_receipt_hmac_key_is_missing(
    payment_db, monkeypatch,
):
    _first, _latest, charge_id, _expiry = _seed_recoverable_renewal(
        "provider-key-missing", 7035
    )
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", "22" * 32)
    assert subscription_updates.record_subscription_update(
        bot_identity="test-bot",
        update_id=731005,
        user_id=7035,
        invoice_payload="payload-recovery-provider-key-missing",
        state="canceled",
    ) == "inserted"
    assert subscription_updates.apply_subscription_update(
        bot_identity="test-bot", update_id=731005, user_id=7035
    ) == "processed"

    assert cs.prepare_payment_renewal_recovery_confirmation(charge_id, 9001)
    monkeypatch.delenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION")
    monkeypatch.delenv("PAYMENT_HMAC_KEY_V1")
    assert cs.claim_payment_recovery_confirmation(
        charge_id, 9001, auto_renew=False, bot_identity="test-bot"
    ) is False
    with storage.get_db() as conn:
        confirmation = conn.execute(
            "SELECT status FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
    assert confirmation["status"] == "pending"

def test_renewal_recovery_claim_and_replay_are_one_shot(payment_db):
    first_charge_id, _latest_charge_id, charge_id, _expiry = (
        _seed_recoverable_renewal("one-shot", 7031)
    )
    assert cs.prepare_payment_renewal_recovery_confirmation(charge_id, 9001)
    assert cs.claim_payment_recovery_confirmation(
        charge_id, 9002, auto_renew=False, bot_identity="test-bot"
    ) is False
    assert cs.claim_payment_recovery_confirmation(
        charge_id, 9001, auto_renew=False, bot_identity="test-bot"
    ) is True
    assert cs.claim_payment_recovery_confirmation(
        charge_id, 9001, auto_renew=False, bot_identity="test-bot"
    ) is False

    assert cs.recover_confirmed_renewal_payment(
        charge_id, 9001, bot_identity="test-bot"
    ) is True
    with pytest.raises(ValueError, match="Renewal recovery was not confirmed by this administrator"):
        cs.recover_confirmed_renewal_payment(
            charge_id, 9001, bot_identity="test-bot"
        )
    assert cs.prepare_payment_renewal_recovery_confirmation(charge_id, 9001) is None
    subscription = cs.get_subscription(7031)
    chain = cs.get_telegram_subscription_chain(first_charge_id)
    assert subscription["last_payment_charge_id"] == charge_id
    assert chain["last_charge_id"] == charge_id


def test_renewal_recovery_fence_blocks_preparation_and_claim(payment_db):
    _first, _latest, charge_id, _expiry = _seed_recoverable_renewal(
        "fence", 7032
    )
    assert cs.prepare_payment_renewal_recovery_confirmation(charge_id, 9001)
    assert cs.begin_account_close(7032) is not None
    assert cs.claim_payment_recovery_confirmation(
        charge_id, 9001, auto_renew=False, bot_identity="test-bot"
    ) is False
    with storage.get_db() as conn:
        confirmation = conn.execute(
            "SELECT status FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
    # Beginning account closure blocks new recovery work but retains the
    # pending confirmation until verified terminal cancellation/finalization.
    assert confirmation is not None
    assert confirmation["status"] == "pending"

    _first2, _latest2, charge_id2, _expiry2 = _seed_recoverable_renewal(
        "fence-before-prepare", 7033
    )
    assert cs.begin_account_close(7033) is not None
    assert cs.prepare_payment_renewal_recovery_confirmation(
        charge_id2, 9001
    ) is None


def test_renewal_recovery_rejects_initial_charge_relabelled_as_renewal(payment_db):
    first_charge_id = "charge-recovery-original"
    renewal_charge_id = "charge-recovery-later"
    payload = "payload-recovery-chain"
    first_expiry, renewal_expiry = _seed_confirmed_renewal(
        user_id=7025,
        first_charge_id=first_charge_id,
        renewal_charge_id=renewal_charge_id,
        payload=payload,
    )
    forged_expiry = renewal_expiry + timedelta(days=30)

    # Simulate inconsistent legacy evidence: the original charge is now
    # labelled as a subsequent renewal, although the chain records it as
    # initial_charge_id and already has a later paid renewal.
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_payment_events SET is_first_recurring=0,expires_at=? "
            "WHERE charge_id=?",
            (forged_expiry.isoformat(), first_charge_id),
        )
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at) "
            "VALUES (?,?,?,?,?,?,0,?,?,?,?)",
            (
                first_charge_id, 7025, payload, "XTR", 300, 1,
                forged_expiry.isoformat(), "inconsistent renewal identity",
                "needs_review", datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()

    assert cs.prepare_payment_renewal_recovery_confirmation(
        first_charge_id, 9001
    ) is None


def test_renewal_recovery_rejects_mismatched_latest_payment_identity(payment_db):
    first_charge_id = "charge-recovery-identity-first"
    latest_charge_id = "charge-recovery-identity-latest"
    candidate_charge_id = "charge-recovery-identity-candidate"
    payload = "payload-recovery-identity"
    _first_expiry, latest_expiry = _seed_confirmed_renewal(
        user_id=7026,
        first_charge_id=first_charge_id,
        renewal_charge_id=latest_charge_id,
        payload=payload,
    )
    candidate_expiry = latest_expiry + timedelta(days=30)

    assert cs.record_telegram_payment_event(
        charge_id=candidate_charge_id,
        payload=payload,
        user_id=7026,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=candidate_expiry,
    )
    assert cs.mark_telegram_payment_event_review(
        candidate_charge_id, "simulated interrupted renewal"
    )
    assert cs.record_confirmed_payment_for_review(
        charge_id=candidate_charge_id,
        payload=payload,
        user_id=7026,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=candidate_expiry,
        reason="Simulated interrupted renewal",
    )

    # The current subscription points to this latest charge, so its immutable
    # payment identity must agree with the original invoice and active chain.
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payments SET plan='premium' WHERE charge_id=?",
            (latest_charge_id,),
        )
        conn.commit()

    assert cs.prepare_payment_renewal_recovery_confirmation(
        candidate_charge_id, 9001
    ) is None


def test_renewal_settlement_rejects_mismatched_latest_payment_identity(payment_db, monkeypatch):
    first_charge_id = "charge-settlement-identity-first"
    latest_charge_id = "charge-settlement-identity-latest"
    candidate_charge_id = "charge-settlement-identity-candidate"
    payload = "payload-settlement-identity"
    _first_expiry, latest_expiry = _seed_confirmed_renewal(
        user_id=7027,
        first_charge_id=first_charge_id,
        renewal_charge_id=latest_charge_id,
        payload=payload,
    )
    candidate_expiry = latest_expiry + timedelta(days=30)

    assert cs.record_telegram_payment_event(
        charge_id=candidate_charge_id,
        payload=payload,
        user_id=7027,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=candidate_expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payments SET plan='premium' WHERE charge_id=?",
            (latest_charge_id,),
        )
        conn.commit()

    # Exercise the fenced T1/T2 settlement service used by the bot handler,
    # not the legacy storage finalizer.
    monkeypatch.setenv("SQLITE_DB_PATH", storage.DB_PATH)
    result = payment_confirmation.settle_telegram_payment_event(
        charge_id=candidate_charge_id,
        user_id=7027,
    )
    assert result.status.value == "REVIEW_REQUIRED"
    assert cs.get_telegram_payment_event_status(candidate_charge_id) == "needs_review"
    subscription = cs.get_subscription(7027)
    assert subscription["last_payment_charge_id"] == latest_charge_id
    assert subscription["expires_at"] == latest_expiry.isoformat()
    chain = cs.get_telegram_subscription_chain(first_charge_id)
    assert chain["last_charge_id"] == latest_charge_id
    assert chain["expires_at"] == latest_expiry.isoformat()


def test_renewal_recovery_rejects_chain_expiry_different_from_subscription(payment_db):
    first_charge_id = "charge-recovery-expiry-first"
    latest_charge_id = "charge-recovery-expiry-latest"
    candidate_charge_id = "charge-recovery-expiry-candidate"
    payload = "payload-recovery-expiry"
    _first_expiry, latest_expiry = _seed_confirmed_renewal(
        user_id=7028,
        first_charge_id=first_charge_id,
        renewal_charge_id=latest_charge_id,
        payload=payload,
    )
    candidate_expiry = latest_expiry + timedelta(days=30)

    assert cs.record_telegram_payment_event(
        charge_id=candidate_charge_id,
        payload=payload,
        user_id=7028,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=candidate_expiry,
    )
    assert cs.mark_telegram_payment_event_review(
        candidate_charge_id, "simulated interrupted renewal"
    )
    assert cs.record_confirmed_payment_for_review(
        charge_id=candidate_charge_id,
        payload=payload,
        user_id=7028,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=candidate_expiry,
        reason="Simulated interrupted renewal",
    )

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET expires_at=? WHERE initial_charge_id=?",
            ((latest_expiry - timedelta(days=1)).isoformat(), first_charge_id),
        )
        conn.commit()

    assert cs.prepare_payment_renewal_recovery_confirmation(
        candidate_charge_id, 9001
    ) is None


def test_renewal_settlement_rejects_chain_expiry_different_from_subscription(
    payment_db, monkeypatch,
):
    first_charge_id = "charge-settlement-expiry-first"
    latest_charge_id = "charge-settlement-expiry-latest"
    candidate_charge_id = "charge-settlement-expiry-candidate"
    payload = "payload-settlement-expiry"
    _first_expiry, latest_expiry = _seed_confirmed_renewal(
        user_id=7029,
        first_charge_id=first_charge_id,
        renewal_charge_id=latest_charge_id,
        payload=payload,
    )
    candidate_expiry = latest_expiry + timedelta(days=30)

    assert cs.record_telegram_payment_event(
        charge_id=candidate_charge_id,
        payload=payload,
        user_id=7029,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=candidate_expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET expires_at=? WHERE initial_charge_id=?",
            ((latest_expiry - timedelta(days=1)).isoformat(), first_charge_id),
        )
        conn.commit()

    monkeypatch.setenv("SQLITE_DB_PATH", storage.DB_PATH)
    result = payment_confirmation.settle_telegram_payment_event(
        charge_id=candidate_charge_id,
        user_id=7029,
    )
    assert result.status.value == "REVIEW_REQUIRED"
    assert cs.get_telegram_payment_event_status(candidate_charge_id) == "needs_review"
    subscription = cs.get_subscription(7029)
    assert subscription["last_payment_charge_id"] == latest_charge_id
    assert subscription["expires_at"] == latest_expiry.isoformat()
