from __future__ import annotations

import pytest

import admin_payment_event_review_service as review_service
from payment_hmac_keyring import PaymentHMACKeyring


def _keyring():
    return PaymentHMACKeyring(
        active_version="test-v1",
        keys=(("test-v1", b"k" * 32),),
    )


def _event(status="received", user_id=777):
    return {
        "charge_id": "charge-sensitive-123",
        "user_id": user_id,
        "status": status,
    }


def _install_common(monkeypatch, *, events, payment=None, review_result=True):
    monkeypatch.setattr(review_service, "load_payment_hmac_keyring", _keyring)
    monkeypatch.setattr(
        review_service,
        "get_telegram_payment_event",
        lambda charge_id: events.pop(0) if events else None,
    )
    monkeypatch.setattr(
        review_service,
        "get_payment_by_charge_id",
        lambda charge_id: payment,
    )
    calls = []
    monkeypatch.setattr(
        review_service,
        "review_telegram_payment_event",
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

    assert result is review_service.PaymentEventReviewOutcome.NOT_FOUND
    assert calls == []


def test_already_processed_non_refunded_event_is_not_reopened(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="processed")],
        payment={"status": "paid"},
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=18,
    )

    assert result is review_service.PaymentEventReviewOutcome.ALREADY_PROCESSED
    assert calls == []


def test_already_refunded_processed_event_is_reported_as_refunded(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="processed")],
        payment={"status": "refunded"},
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=19,
    )

    assert result is review_service.PaymentEventReviewOutcome.ALREADY_REFUNDED
    assert calls == []


def test_existing_review_is_idempotent_and_does_not_rewrite_reason(monkeypatch):
    calls = _install_common(monkeypatch, events=[_event(status="needs_review")])

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=20,
    )

    assert result is review_service.PaymentEventReviewOutcome.ALREADY_IN_REVIEW
    assert calls == []


def test_new_review_uses_fenced_service_and_persists_only_versioned_hmac_references(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received"), _event(status="needs_review")],
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=21,
    )

    assert result is review_service.PaymentEventReviewOutcome.REVIEW_RECORDED
    assert len(calls) == 1
    assert calls[0]["charge_id"] == "charge-sensitive-123"
    assert calls[0]["user_id"] == 777
    reason = calls[0]["reason"]
    assert "actor_ref=hmac-sha256-v1:test-v1:" in reason
    assert "request_ref=hmac-sha256-v1:test-v1:" in reason
    assert "9001" not in reason
    assert "9001:21" not in reason
    assert "charge-sensitive-123" not in reason
    assert len(reason) <= 500


def test_refunded_event_consumed_by_fenced_review_is_not_reported_as_reviewed(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received"), _event(status="processed")],
        payment={"status": "refunded"},
        review_result=True,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=22,
    )

    assert result is review_service.PaymentEventReviewOutcome.ALREADY_REFUNDED
    assert len(calls) == 1


def test_fenced_race_that_already_moved_event_to_review_is_reported_idempotently(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received"), _event(status="needs_review")],
        review_result=False,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=23,
    )

    assert result is review_service.PaymentEventReviewOutcome.ALREADY_IN_REVIEW
    assert len(calls) == 1


def test_fenced_refusal_without_terminal_state_does_not_claim_success(monkeypatch):
    calls = _install_common(
        monkeypatch,
        events=[_event(status="received"), _event(status="received")],
        review_result=False,
    )

    result = review_service.promote_payment_event_to_review(
        charge_id="charge-sensitive-123",
        actor_id=9001,
        request_chat_id=9001,
        request_message_id=24,
    )

    assert result is review_service.PaymentEventReviewOutcome.NOT_REVIEWABLE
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
        "review_telegram_payment_event",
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
