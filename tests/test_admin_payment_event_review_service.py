from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pytest

import admin_payment_event_review_service as review_service
import commercial_storage as cs
import storage
from payment_hmac_keyring import PaymentHMACKeyring
from user_authorization_fence import AuthorizationFenceConflict


def _keyring():
    return PaymentHMACKeyring(
        active_version="TEST-V1",
        keys=(("TEST-V1", b"k" * 32),),
    )


def _count(table):
    with storage.get_db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _event(status="received", user_id=777):
    return {
        "charge_id": "charge-sensitive-123",
        "user_id": user_id,
        "status": status,
    }


def _install_common(
    monkeypatch, *, events,
    review_result=review_service.PaymentEventReviewStatus.REVIEW_RECORDED,
):
    monkeypatch.setattr(review_service, "load_payment_hmac_keyring", _keyring)
    monkeypatch.setattr(
        review_service,
        "get_telegram_payment_event",
        lambda charge_id: events.pop(0) if events else None,
    )
    calls = []
    monkeypatch.setattr(
        review_service,
        "promote_telegram_payment_event_to_review",
        lambda **kwargs: calls.append(kwargs) or review_result,
    )
    return calls


def test_rejects_invalid_actor_or_request_identity_before_read_or_write(monkeypatch):
    reads = []
    monkeypatch.setattr(
        review_service,
        "get_telegram_payment_event",
        lambda charge_id: reads.append(charge_id),
    )

    with pytest.raises(ValueError):
        review_service.promote_payment_event_to_review(
            charge_id="charge-1",
            actor_id=0,
            request_chat_id=9001,
            request_message_id=17,
        )

    assert reads == []


def test_missing_event_is_not_created_or_reviewed(monkeypatch):
    calls = _install_common(monkeypatch, events=[])

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-1",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=17,
    )

    assert result is review_service.PaymentEventReviewStatus.NOT_FOUND
    assert calls == []


def test_already_processed_non_refunded_event_is_not_reopened(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="processed")],
        review_result=review_service.PaymentEventReviewStatus.ALREADY_PROCESSED,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=18,
    )

    assert result is review_service.PaymentEventReviewStatus.ALREADY_PROCESSED
    # The fenced UoW must be called to re-read refund/payment evidence under lock.
    assert len(calls) == 1
    assert calls[0]["charge_id"] == "charge-sensitive-123"
    assert calls[0]["user_id"] == 777


def test_already_refunded_processed_event_is_reported_as_refunded(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="processed")],
        review_result=review_service.PaymentEventReviewStatus.ALREADY_REFUNDED,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=19,
    )

    assert result is review_service.PaymentEventReviewStatus.ALREADY_REFUNDED
    # The fenced UoW distinguishes a refunded payment from an ordinary processed event.
    assert len(calls) == 1
    assert calls[0]["charge_id"] == "charge-sensitive-123"
    assert calls[0]["user_id"] == 777


def test_existing_review_is_idempotent_and_does_not_rewrite_reason(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="needs_review")],
        review_result=review_service.PaymentEventReviewStatus.ALREADY_IN_REVIEW,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=20,
    )

    assert result is review_service.PaymentEventReviewStatus.ALREADY_IN_REVIEW
    assert len(calls) == 1


def test_new_review_uses_fenced_service_and_persists_only_versioned_hmac_references(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received")],
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=21,
    )

    assert result is review_service.PaymentEventReviewStatus.REVIEW_RECORDED
    assert len(calls) == 1
    assert calls[0]["charge_id"] == "charge-sensitive-123"
    assert calls[0]["user_id"] == 777
    reason = calls[0]["reason"]
    assert "actor_ref=hmac-sha256-v1:TEST-V1:" in reason
    assert "request_ref=hmac-sha256-v1:TEST-V1:" in reason
    assert "9001" not in reason
    assert "9001:21" not in reason
    assert "charge-sensitive-123" not in reason
    assert len(reason) <= 500


def test_refunded_event_race_is_reported_as_refunded_not_reviewed(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received")],
        review_result=review_service.PaymentEventReviewStatus.ALREADY_REFUNDED,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=22,
    )

    assert result is review_service.PaymentEventReviewStatus.ALREADY_REFUNDED
    assert len(calls) == 1


def test_fenced_race_that_already_moved_event_to_review_is_reported_idempotently(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received")],
        review_result=review_service.PaymentEventReviewStatus.ALREADY_IN_REVIEW,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=23,
    )

    assert result is review_service.PaymentEventReviewStatus.ALREADY_IN_REVIEW
    assert len(calls) == 1


def test_fenced_refusal_without_terminal_state_does_not_claim_success(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received")],
        review_result=review_service.PaymentEventReviewStatus.NOT_REVIEWABLE,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=24,
    )

    assert result is review_service.PaymentEventReviewStatus.NOT_REVIEWABLE
    assert len(calls) == 1


def test_missing_hmac_keyring_fails_closed_before_mutation(monkeypatch):
    events = [_event(status="received")]
    calls = []
    monkeypatch.setattr(
        review_service,
        "load_payment_hmac_keyring",
        lambda: (_ for _ in ()).throw(ValueError("keyring unavailable")),
    )
    monkeypatch.setattr(
        review_service,
        "get_telegram_payment_event",
        lambda charge_id: events.pop(0) if events else None,
    )
    monkeypatch.setattr(
        review_service,
        "promote_telegram_payment_event_to_review",
        lambda **kwargs: calls.append(kwargs) or True,
    )

    with pytest.raises(ValueError):
        review_service.promote_payment_event_to_review(
            charge_id="charge-sensitive-123",
            actor_id=9001,
            request_chat_id=9001,
            request_message_id=25,
        )

    assert calls == []


@pytest.fixture
def payment_review_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "admin-payment-review.sqlite3")
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "TEST-V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_TEST-V1", "ab" * 32)
    with sqlite3.connect(db_path) as connection:
        schema = (
            Path(__file__).resolve().parents[1]
            / "migrations"
            / "sqlite_external_operation_schema_v1.sql"
        )
        connection.executescript(schema.read_text(encoding="utf-8"))
    storage.init_db()
    cs.init_commercial_db()
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,?,?,?,?)",
            (778, 1, 0, None, "2026-12-29T00:00:00.000000Z"),
        )
        conn.commit()


def test_real_fenced_review_persists_hmac_actor_and_request_refs_without_granting_access(
    payment_review_db,
):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id="charge-audit-integration",
        payload="unmatched-review-payload",
        user_id=778,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-audit-integration",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=31,
    )

    assert result is review_service.PaymentEventReviewStatus.REVIEW_RECORDED
    with storage.get_db() as conn:
        event = conn.execute(
            "SELECT status,failure_reason FROM telegram_payment_events WHERE charge_id=?",
            ("charge-audit-integration",),
        ).fetchone()
        review = conn.execute(
            "SELECT status,reason FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-audit-integration",),
        ).fetchone()
        subscription = conn.execute(
            "SELECT status FROM subscriptions WHERE user_id=?",
            (778,),
        ).fetchone()

    assert event["status"] == "needs_review"
    assert review["status"] == "needs_review"
    assert _count("payments") == 0
    assert _count("subscriptions") == 0
    assert _count("telegram_subscription_chains") == 0
    assert _count("payment_intents") == 0
    assert "actor_ref=hmac-sha256-v1:TEST-V1:" in review["reason"]
    assert "request_ref=hmac-sha256-v1:TEST-V1:" in review["reason"]
    assert event["failure_reason"] == review["reason"]
    assert "9001" not in review["reason"]
    assert "9001:31" not in review["reason"]
    assert "charge-audit-integration" not in review["reason"]
    assert subscription is None


def test_refunded_payment_is_not_promoted_or_modified(payment_review_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id="charge-already-refunded",
        payload="refunded-review-payload",
        user_id=778,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                "charge-already-refunded", "refunded-review-payload", 778,
                "helper", "XTR", 300, "refunded", "2026-12-29T00:00:00Z",
            ),
        )
        conn.commit()

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-already-refunded",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=32,
    )

    assert result is review_service.PaymentEventReviewStatus.ALREADY_REFUNDED
    with storage.get_db() as conn:
        event = conn.execute(
            "SELECT status,failure_reason FROM telegram_payment_events WHERE charge_id=?",
            ("charge-already-refunded",),
        ).fetchone()
        payment = conn.execute(
            "SELECT status FROM payments WHERE charge_id=?",
            ("charge-already-refunded",),
        ).fetchone()
        review_count = conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-already-refunded",),
        ).fetchone()[0]

    assert event["status"] == "received"
    assert event["failure_reason"] is None
    assert payment["status"] == "refunded"
    assert review_count == 0
    assert _count("subscriptions") == 0
    assert _count("telegram_subscription_chains") == 0


def test_duplicate_admin_review_keeps_original_audit_reference(payment_review_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id="charge-review-idempotent",
        payload="review-idempotent-payload",
        user_id=778,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    first = review_service.promote_payment_event_to_review(
        charge_id="charge-review-idempotent",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=41,
    )
    assert first is review_service.PaymentEventReviewStatus.REVIEW_RECORDED
    with storage.get_db() as conn:
        original_reason = conn.execute(
            "SELECT reason FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-review-idempotent",),
        ).fetchone()["reason"]

    second = review_service.promote_payment_event_to_review(
        charge_id="charge-review-idempotent",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=42,
    )
    assert second is review_service.PaymentEventReviewStatus.ALREADY_IN_REVIEW
    with storage.get_db() as conn:
        current_reason = conn.execute(
            "SELECT reason FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-review-idempotent",),
        ).fetchone()["reason"]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-review-idempotent",),
        ).fetchone()[0]

    assert current_reason == original_reason
    assert "request_ref=hmac-sha256-v1:TEST-V1:" in current_reason
    assert review_count == 1
    assert _count("payments") == 0
    assert _count("subscriptions") == 0


def test_review_write_rolls_back_when_inbox_transition_fails(payment_review_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id="charge-review-rollback",
        payload="review-rollback-payload",
        user_id=778,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "CREATE TRIGGER reject_admin_review_event_update "
            "BEFORE UPDATE OF status ON telegram_payment_events "
            "WHEN NEW.status='needs_review' "
            "BEGIN SELECT RAISE(ABORT,'review transition rejected'); END"
        )
        conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="review transition rejected"):
        review_service.promote_payment_event_to_review(
            charge_id="charge-review-rollback",
            actor_id=9001,
            request_chat_id=9001,
            request_message_id=51,
        )

    with storage.get_db() as conn:
        event_status = conn.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=?",
            ("charge-review-rollback",),
        ).fetchone()["status"]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-review-rollback",),
        ).fetchone()[0]

    assert event_status == "received"
    assert review_count == 0
    assert _count("payments") == 0


def test_missing_authorization_fence_blocks_admin_review_write(payment_review_db):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    assert cs.record_telegram_payment_event(
        charge_id="charge-review-no-fence",
        payload="review-no-fence-payload",
        user_id=778,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "DELETE FROM user_authorization_fences WHERE user_id=?",
            (778,),
        )
        conn.commit()

    with pytest.raises(AuthorizationFenceConflict, match="authorization fence is missing"):
        review_service.promote_payment_event_to_review(
            charge_id="charge-review-no-fence",
            actor_id=9001,
            request_chat_id=9001,
            request_message_id=52,
        )

    with storage.get_db() as conn:
        event_status = conn.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=?",
            ("charge-review-no-fence",),
        ).fetchone()["status"]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("charge-review-no-fence",),
        ).fetchone()[0]

    assert event_status == "received"
    assert review_count == 0
    assert _count("payments") == 0
