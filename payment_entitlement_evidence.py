"""Exact proof that a durable Telegram payment event already has paid access.

The caller supplies an execute function bound to its current connection. This
keeps the proof reusable without opening, committing, or owning a transaction.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Callable


class PaymentEntitlementEvidenceStatus(StrEnum):
    VERIFIED = "VERIFIED"
    NOT_VERIFIED = "NOT_VERIFIED"
    CONFLICT = "CONFLICT"


def verify_existing_paid_entitlement(
    execute: Callable[[str, tuple[Any, ...]], Any],
    *,
    charge_id: str,
    event,
    required_review_status: str | None = None,
) -> PaymentEntitlementEvidenceStatus:
    """Verify the exact payment, intent, active subscription and chain snapshot.

    A missing proof is NOT_VERIFIED. Contradictory immutable identities or
    multiple chain candidates are CONFLICT. No rows are created or modified.
    """
    if (
        event is None
        or event["status"] not in {"received", "needs_review"}
        or event["currency"] != "XTR"
        or event["is_recurring"] != 1
        or event["is_first_recurring"] not in (0, 1)
        or event["expires_at"] is None
    ):
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED

    payment = execute(
        "SELECT user_id,payload,plan,currency,amount,status,created_at "
        "FROM payments WHERE charge_id=?",
        (charge_id,),
    ).fetchone()
    if payment is None:
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
    if (
        payment["user_id"] != event["user_id"]
        or payment["payload"] != event["payload"]
        or payment["currency"] != event["currency"]
        or payment["amount"] != event["amount"]
    ):
        return PaymentEntitlementEvidenceStatus.CONFLICT
    if payment["status"] != "paid":
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED

    intent = execute(
        "SELECT user_id,plan,currency,amount,status "
        "FROM payment_intents WHERE payload=?",
        (event["payload"],),
    ).fetchone()
    if intent is None:
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
    if (
        intent["user_id"] != event["user_id"]
        or intent["plan"] != payment["plan"]
        or intent["currency"] != event["currency"]
        or intent["amount"] != event["amount"]
    ):
        return PaymentEntitlementEvidenceStatus.CONFLICT
    if intent["status"] != "paid":
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED

    review = execute(
        "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
        "expires_at,status FROM confirmed_payment_reviews WHERE charge_id=?",
        (charge_id,),
    ).fetchone()
    if review is not None:
        if (
            review["user_id"] != event["user_id"]
            or review["payload"] != event["payload"]
            or review["currency"] != event["currency"]
            or review["amount"] != event["amount"]
            or review["is_recurring"] != event["is_recurring"]
            or review["is_first_recurring"] != event["is_first_recurring"]
            or review["expires_at"] != event["expires_at"]
        ):
            return PaymentEntitlementEvidenceStatus.CONFLICT
        if (
            required_review_status is not None
            and review["status"] != required_review_status
        ):
            return PaymentEntitlementEvidenceStatus.CONFLICT

    subscription = execute(
        "SELECT user_id,plan,status,telegram_charge_id,last_payment_charge_id,expires_at "
        "FROM subscriptions WHERE user_id=?",
        (event["user_id"],),
    ).fetchone()
    if subscription is None or subscription["status"] != "active":
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
    if subscription["plan"] != payment["plan"]:
        return PaymentEntitlementEvidenceStatus.CONFLICT
    if not subscription["last_payment_charge_id"]:
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED

    chains = execute(
        "SELECT initial_charge_id,last_charge_id,plan,currency,amount,expires_at,state "
        "FROM telegram_subscription_chains WHERE user_id=? AND invoice_payload=?",
        (event["user_id"], event["payload"]),
    ).fetchall()
    if not chains:
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
    if len(chains) != 1:
        return PaymentEntitlementEvidenceStatus.CONFLICT
    chain = chains[0]
    if chain["state"] != "active":
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
    if (
        chain["initial_charge_id"] != subscription["telegram_charge_id"]
        or chain["last_charge_id"] != subscription["last_payment_charge_id"]
        or chain["plan"] != payment["plan"]
        or chain["currency"] != payment["currency"]
        or chain["amount"] != payment["amount"]
        or chain["expires_at"] is None
        or chain["expires_at"] != subscription["expires_at"]
    ):
        return PaymentEntitlementEvidenceStatus.CONFLICT

    try:
        event_expiry = datetime.fromisoformat(event["expires_at"])
        chain_expiry = datetime.fromisoformat(chain["expires_at"])
    except (TypeError, ValueError):
        return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
    if event_expiry.tzinfo is None:
        event_expiry = event_expiry.replace(tzinfo=timezone.utc)
    if chain_expiry.tzinfo is None:
        chain_expiry = chain_expiry.replace(tzinfo=timezone.utc)
    if event_expiry > chain_expiry:
        return PaymentEntitlementEvidenceStatus.CONFLICT

    if event["is_first_recurring"] == 1:
        if chain["initial_charge_id"] != charge_id:
            return PaymentEntitlementEvidenceStatus.CONFLICT
    elif chain["initial_charge_id"] == charge_id:
        return PaymentEntitlementEvidenceStatus.CONFLICT

    if chain["last_charge_id"] == charge_id:
        if chain["expires_at"] != event["expires_at"]:
            return PaymentEntitlementEvidenceStatus.CONFLICT
    else:
        latest_payment = execute(
            "SELECT user_id,payload,plan,currency,amount,status,created_at "
            "FROM payments WHERE charge_id=?",
            (chain["last_charge_id"],),
        ).fetchone()
        if latest_payment is None:
            return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
        if (
            latest_payment["user_id"] != event["user_id"]
            or latest_payment["payload"] != event["payload"]
            or latest_payment["plan"] != payment["plan"]
            or latest_payment["currency"] != payment["currency"]
            or latest_payment["amount"] != payment["amount"]
        ):
            return PaymentEntitlementEvidenceStatus.CONFLICT
        if latest_payment["status"] != "paid":
            return PaymentEntitlementEvidenceStatus.NOT_VERIFIED
        if latest_payment["created_at"] < payment["created_at"]:
            return PaymentEntitlementEvidenceStatus.CONFLICT
        if chain_expiry <= event_expiry:
            return PaymentEntitlementEvidenceStatus.CONFLICT

    return PaymentEntitlementEvidenceStatus.VERIFIED
