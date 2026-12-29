"""Admin-only orchestration for promoting one durable Telegram payment event to review.

The durable state transition remains owned by payment_confirmation_service and
its fenced payment UoW. This module adds a Telegram-independent entry point,
typed outcomes, and bounded HMAC references for operator/request attribution.
"""
from __future__ import annotations

from enum import Enum

from commercial_storage import get_payment_by_charge_id, get_telegram_payment_event
from external_operation import build_external_reference_digest
from payment_confirmation_service import review_telegram_payment_event
from payment_hmac_keyring import load_payment_hmac_keyring


class PaymentEventReviewOutcome(str, Enum):
    REVIEW_RECORDED = "review_recorded"
    ALREADY_IN_REVIEW = "already_in_review"
    ALREADY_PROCESSED = "already_processed"
    ALREADY_REFUNDED = "already_refunded"
    NOT_FOUND = "not_found"
    NOT_REVIEWABLE = "not_reviewable"


def _validate_request(
    *,
    charge_id: str,
    actor_id: int,
    request_chat_id: int,
    request_message_id: int,
) -> None:
    if (
        not isinstance(charge_id, str)
        or not charge_id
        or charge_id != charge_id.strip()
        or len(charge_id) > 512
    ):
        raise ValueError("charge_id must be canonical, non-empty and bounded")
    if type(actor_id) is not int or actor_id <= 0:
        raise ValueError("actor_id must be a positive integer")
    if type(request_chat_id) is not int or request_chat_id == 0:
        raise ValueError("request_chat_id must be a non-zero integer")
    if type(request_message_id) is not int or request_message_id <= 0:
        raise ValueError("request_message_id must be a positive integer")


def _audit_reason(*, actor_id: int, chat_id: int, message_id: int) -> str:
    keyring = load_payment_hmac_keyring()
    common = {
        "key": keyring.active_key,
        "key_version": keyring.active_version,
        "provider": "telegram",
    }
    actor = build_external_reference_digest(
        **common,
        reference_kind="admin-actor",
        provider_reference=str(actor_id),
    )
    request = build_external_reference_digest(
        **common,
        reference_kind="admin-request",
        provider_reference=f"{chat_id}:{message_id}",
    )
    reason = (
        "Admin payment event review; "
        f"actor_ref={actor.algorithm_version}:{actor.key_version}:{actor.value}; "
        f"request_ref={request.algorithm_version}:{request.key_version}:{request.value}"
    )
    if len(reason) > 500:
        raise ValueError("admin payment review audit reason exceeds storage limit")
    return reason


def _classify_event_snapshot(
    *, event, charge_id: str, expected_user_id: int,
) -> PaymentEventReviewOutcome:
    if event is None:
        return PaymentEventReviewOutcome.NOT_FOUND
    if event["user_id"] != expected_user_id:
        return PaymentEventReviewOutcome.NOT_REVIEWABLE
    status = event["status"]
    if status == "processed":
        payment = get_payment_by_charge_id(charge_id)
        if payment is not None and payment["status"] == "refunded":
            return PaymentEventReviewOutcome.ALREADY_REFUNDED
        return PaymentEventReviewOutcome.ALREADY_PROCESSED
    if status == "needs_review":
        return PaymentEventReviewOutcome.ALREADY_IN_REVIEW
    return PaymentEventReviewOutcome.NOT_REVIEWABLE


def promote_payment_event_to_review(
    *,
    charge_id: str,
    actor_id: int,
    request_chat_id: int,
    request_message_id: int,
) -> PaymentEventReviewOutcome:
    """Promote one exact inbox event through the existing fenced review capability."""
    _validate_request(
        charge_id=charge_id,
        actor_id=actor_id,
        request_chat_id=request_chat_id,
        request_message_id=request_message_id,
    )
    event = get_telegram_payment_event(charge_id)
    if event is None:
        return PaymentEventReviewOutcome.NOT_FOUND
    user_id = event["user_id"]
    if type(user_id) is not int or user_id <= 0 or event["charge_id"] != charge_id:
        return PaymentEventReviewOutcome.NOT_REVIEWABLE

    status = event["status"]
    if status == "processed":
        return _classify_event_snapshot(event=event, charge_id=charge_id, expected_user_id=user_id)
    if status == "needs_review":
        return PaymentEventReviewOutcome.ALREADY_IN_REVIEW
    if status != "received":
        return PaymentEventReviewOutcome.NOT_REVIEWABLE

    reason = _audit_reason(
        actor_id=actor_id,
        chat_id=request_chat_id,
        message_id=request_message_id,
    )
    recorded = review_telegram_payment_event(
        charge_id=charge_id,
        user_id=user_id,
        reason=reason,
    )
    current_event = get_telegram_payment_event(charge_id)
    current = _classify_event_snapshot(
        event=current_event,
        charge_id=charge_id,
        expected_user_id=user_id,
    )
    if current is PaymentEventReviewOutcome.ALREADY_REFUNDED:
        return current
    if current is PaymentEventReviewOutcome.ALREADY_PROCESSED:
        return current
    if current is PaymentEventReviewOutcome.ALREADY_IN_REVIEW:
        return (
            PaymentEventReviewOutcome.REVIEW_RECORDED
            if recorded
            else PaymentEventReviewOutcome.ALREADY_IN_REVIEW
        )
    return current
