"""PostgreSQL review-only transition for durable Telegram payment events.

This capability may operate after privacy dispatch has been blocked, but still
requires the exact user's Authorization Fence and dedicated payment lock.
It never creates payment, subscription, or entitlement records.
"""
from __future__ import annotations

from datetime import datetime, timezone

from psycopg.pq import TransactionStatus

from transaction_uow import PaymentEventReviewStatus


class PostgresPaymentEventReviewCapability:
    """Review-only T2 inbox transition; all writes stay in the caller's UoW."""

    def __init__(self, connection, order) -> None:
        self._connection = connection
        self._order = order

    def _require_payment_lock(self, user_id: int) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise RuntimeError("payment review requires its active owning transaction")
        if (
            self._order.fence_user_id != user_id
            or self._order.payment_user_id != user_id
        ):
            raise RuntimeError("Authorization Fence and payment lock must belong to the same user")

    @staticmethod
    def _timestamp(value: datetime) -> str:
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError("payment review timestamp must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _same_review_identity(existing, event) -> bool:
        return (
            existing["user_id"] == event["user_id"]
            and existing["payload"] == event["payload"]
            and existing["currency"] == event["currency"]
            and existing["amount"] == event["amount"]
            and existing["is_recurring"] == event["is_recurring"]
            and existing["is_first_recurring"] == event["is_first_recurring"]
            and existing["expires_at"] == event["expires_at"]
        )

    def record_admin_payment_event_review(
        self, *, charge_id: str, user_id: int, reason: str, now: datetime,
    ) -> PaymentEventReviewStatus:
        """Record an operator review without creating or changing entitlement evidence."""
        self._require_payment_lock(user_id)
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 256:
            raise ValueError("charge_id must be a bounded non-empty string")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("review reason is required")
        now_text = self._timestamp(now)
        event = self._connection.execute(
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,"
            "is_first_recurring,expires_at,status FROM telegram_payment_events "
            "WHERE charge_id=%s",
            (charge_id,),
        ).fetchone()
        if event is None:
            return PaymentEventReviewStatus.NOT_FOUND
        if event["user_id"] != user_id:
            return PaymentEventReviewStatus.NOT_REVIEWABLE

        payment = self._connection.execute(
            "SELECT user_id,status FROM payments WHERE charge_id=%s",
            (charge_id,),
        ).fetchone()
        if payment is not None:
            if payment["user_id"] != user_id:
                return PaymentEventReviewStatus.NOT_REVIEWABLE
            if payment["status"] == "refunded":
                return PaymentEventReviewStatus.ALREADY_REFUNDED

        existing = self._connection.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status,reason FROM confirmed_payment_reviews WHERE charge_id=%s",
            (charge_id,),
        ).fetchone()
        exact_review_identity = (
            existing is not None and self._same_review_identity(existing, event)
        )

        if event["status"] == "processed":
            return PaymentEventReviewStatus.ALREADY_PROCESSED
        if event["status"] == "needs_review":
            if exact_review_identity and existing["status"] == "needs_review":
                return PaymentEventReviewStatus.ALREADY_IN_REVIEW
            return PaymentEventReviewStatus.NOT_REVIEWABLE
        if event["status"] != "received":
            return PaymentEventReviewStatus.NOT_REVIEWABLE

        if existing is not None:
            if not exact_review_identity or existing["status"] != "needs_review":
                return PaymentEventReviewStatus.NOT_REVIEWABLE
            updated = self._connection.execute(
                "UPDATE telegram_payment_events SET status='needs_review',failure_reason=%s "
                "WHERE charge_id=%s AND user_id=%s AND status='received'",
                (existing["reason"][:500], charge_id, user_id),
            )
            if updated.rowcount != 1:
                raise RuntimeError("payment event review compare-and-swap failed")
            return PaymentEventReviewStatus.ALREADY_IN_REVIEW

        recurring = event["is_recurring"]
        first_recurring = event["is_first_recurring"]
        if type(recurring) is bool:
            recurring = int(recurring)
        if type(first_recurring) is bool:
            first_recurring = int(first_recurring)
        inserted = self._connection.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'needs_review',%s)",
            (
                charge_id, user_id, event["payload"], event["currency"], event["amount"],
                recurring, first_recurring, event["expires_at"], reason[:500], now_text,
            ),
        )
        if inserted.rowcount != 1:
            raise RuntimeError("payment review insert did not create exactly one row")

        updated = self._connection.execute(
            "UPDATE telegram_payment_events SET status='needs_review',failure_reason=%s "
            "WHERE charge_id=%s AND user_id=%s AND status='received'",
            (reason[:500], charge_id, user_id),
        )
        if updated.rowcount != 1:
            raise RuntimeError("payment event review compare-and-swap failed")
        return PaymentEventReviewStatus.REVIEW_RECORDED
