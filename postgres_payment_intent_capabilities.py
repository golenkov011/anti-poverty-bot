"""PostgreSQL payment-intent reservation and checkout-claim adapter.

This is a narrow source-only capability slice. It does not create premium
plans, settle payments, own ExternalOperation records, or manage transactions.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from psycopg.pq import TransactionStatus


class PostgresPaymentIntentReservationCapability:
    """Caller-transaction-bound payment_intents reservation and checkout state."""

    def __init__(self, connection, order) -> None:
        self._connection = connection
        self._order = order

    def _require_payment_lock(self, user_id: int) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise RuntimeError("payment intent capability requires its active owning transaction")
        if (
            self._order.payment_user_id != user_id
            or self._order.fence_user_id != user_id
        ):
            raise RuntimeError("payment lock and Authorization Fence must belong to this user")

    @staticmethod
    def _timestamp(value: datetime) -> str:
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError("payment timestamp must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _parse_timestamp(value: str, *, naive_is_utc: bool = False) -> datetime:
        if not isinstance(value, str) or not value:
            raise ValueError("persisted payment timestamp is invalid")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            if not naive_is_utc:
                raise ValueError("persisted payment timestamp must be timezone-aware")
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def reserve_payment_intent(
        self, *, user_id: int, plan: str, amount: int, payload: str, now: datetime,
        recurring_consent_version: str, recurring_consent_text_hash: str,
        recurring_consent_accepted_at: datetime, recurring_consent_action_id: str,
        recurring_consent_period_days: int,
    ) -> bool:
        self._require_payment_lock(user_id)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(plan, str) or not plan or len(plan) > 40:
            raise ValueError("plan must be a bounded non-empty string")
        if type(amount) is not int or not 1 <= amount <= 1_000_000:
            raise ValueError("amount must be a positive bounded integer")
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if (
            not isinstance(recurring_consent_version, str)
            or not recurring_consent_version.strip()
            or len(recurring_consent_version) > 64
            or not isinstance(recurring_consent_text_hash, str)
            or len(recurring_consent_text_hash) != 64
            or any(character not in "0123456789abcdef" for character in recurring_consent_text_hash)
            or not isinstance(recurring_consent_action_id, str)
            or not recurring_consent_action_id.strip()
            or len(recurring_consent_action_id) > 256
            or type(recurring_consent_period_days) is not int
            or recurring_consent_period_days <= 0
            or not isinstance(recurring_consent_accepted_at, datetime)
            or recurring_consent_accepted_at.tzinfo is None
            or recurring_consent_accepted_at.utcoffset() is None
        ):
            raise ValueError("recurring consent evidence is invalid")
        now_text = self._timestamp(now)
        now_utc = now.astimezone(timezone.utc)
        accepted_at_utc = recurring_consent_accepted_at.astimezone(timezone.utc)
        if accepted_at_utc > now_utc:
            raise ValueError("recurring consent evidence is invalid")

        cutoff = self._timestamp(now - timedelta(minutes=30))
        checkout_cutoff = self._timestamp(now - timedelta(minutes=10))
        self._connection.execute(
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=%s AND status='pending' AND created_at<=%s",
            (user_id, cutoff),
        )
        self._connection.execute(
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=%s AND status='checkout' AND checkout_claimed_at<=%s",
            (user_id, checkout_cutoff),
        )
        pending = self._connection.execute(
            "SELECT payload FROM payment_intents "
            "WHERE user_id=%s AND status IN ('pending','checkout') LIMIT 1",
            (user_id,),
        ).fetchone()
        if pending is not None:
            return False

        cursor = self._connection.execute(
            "INSERT INTO payment_intents "
            "(payload,user_id,plan,currency,amount,status,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days) "
            "VALUES (%s,%s,%s,%s,%s,'pending',%s,%s,%s,%s,%s,%s)",
            (
                payload, user_id, plan, "XTR", amount, now_text,
                recurring_consent_version, recurring_consent_text_hash,
                self._timestamp(recurring_consent_accepted_at),
                recurring_consent_action_id, recurring_consent_period_days,
            ),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("payment intent reservation did not insert exactly one row")
        return True

    def claim_payment_intent_for_checkout(
        self, *, payload: str, user_id: int, currency: str, amount: int,
        query_id: str, allowed_plans: tuple[str, ...], now: datetime,
        expected_recurring_consent_version: str,
        expected_recurring_consent_text_hash: str,
        expected_recurring_consent_period_days: int,
    ) -> bool:
        self._require_payment_lock(user_id)
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(currency, str) or len(currency) != 3:
            raise ValueError("currency must be a three-character code")
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if not isinstance(query_id, str) or not query_id or len(query_id) > 256:
            raise ValueError("query_id must be a bounded non-empty string")
        if (
            not isinstance(allowed_plans, tuple)
            or not allowed_plans
            or any(not isinstance(plan, str) or not plan for plan in allowed_plans)
        ):
            raise ValueError("allowed_plans must be a non-empty tuple of plan codes")
        if (
            not isinstance(expected_recurring_consent_version, str)
            or not expected_recurring_consent_version.strip()
            or not isinstance(expected_recurring_consent_text_hash, str)
            or len(expected_recurring_consent_text_hash) != 64
            or any(character not in "0123456789abcdef" for character in expected_recurring_consent_text_hash)
            or type(expected_recurring_consent_period_days) is not int
            or expected_recurring_consent_period_days <= 0
        ):
            raise ValueError("expected recurring-consent evidence is invalid")

        now_text = self._timestamp(now)
        now_utc = now.astimezone(timezone.utc)
        checkout_cutoff = self._timestamp(now - timedelta(minutes=10))
        self._connection.execute(
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=%s AND status='checkout' AND checkout_claimed_at<=%s",
            (user_id, checkout_cutoff),
        )
        intent = self._connection.execute(
            "SELECT status,created_at,checkout_claimed_at,checkout_query_id,plan,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days "
            "FROM payment_intents WHERE payload=%s AND user_id=%s AND currency=%s AND amount=%s",
            (payload, user_id, currency, amount),
        ).fetchone()
        if intent is None or intent["plan"] not in allowed_plans:
            return False

        consent_at_value = intent["recurring_consent_accepted_at"]
        if not (
            intent["recurring_consent_version"] == expected_recurring_consent_version
            and intent["recurring_consent_text_hash"] == expected_recurring_consent_text_hash
            and intent["recurring_consent_period_days"] == expected_recurring_consent_period_days
            and isinstance(intent["recurring_consent_action_id"], str)
            and bool(intent["recurring_consent_action_id"].strip())
            and isinstance(consent_at_value, str)
        ):
            return False
        consent_at = self._parse_timestamp(consent_at_value)
        created_at = self._parse_timestamp(intent["created_at"], naive_is_utc=True)
        invoice_age = now_utc - created_at
        if (
            not timedelta(0) <= invoice_age <= timedelta(minutes=30)
            or consent_at > created_at
            or consent_at > now_utc
        ):
            return False

        if intent["status"] == "checkout" and intent["checkout_query_id"] == query_id:
            return True
        reusable_expired_claim = (
            intent["status"] == "expired"
            and intent["checkout_claimed_at"] is not None
            and intent["checkout_claimed_at"] <= checkout_cutoff
        )
        if intent["status"] != "pending" and not reusable_expired_claim:
            return False

        other_live_intent = self._connection.execute(
            "SELECT payload FROM payment_intents WHERE user_id=%s "
            "AND payload<>%s AND status IN ('pending','checkout') LIMIT 1",
            (user_id, payload),
        ).fetchone()
        if other_live_intent is not None:
            return False
        current_subscription = self._connection.execute(
            "SELECT user_id FROM subscriptions WHERE user_id=%s AND status='active' "
            "AND (auto_renew=1 OR expires_at>%s)",
            (user_id, now_text),
        ).fetchone()
        if current_subscription is not None:
            return False

        updated = self._connection.execute(
            "UPDATE payment_intents SET status='checkout',checkout_claimed_at=%s,"
            "checkout_query_id=%s WHERE payload=%s AND user_id=%s",
            (now_text, query_id, payload, user_id),
        )
        return updated.rowcount == 1

    def mark_payment_intent_failed(self, *, payload: str, user_id: int) -> bool:
        self._require_payment_lock(user_id)
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        updated = self._connection.execute(
            "UPDATE payment_intents SET status='failed' "
            "WHERE payload=%s AND user_id=%s AND status='pending'",
            (payload, user_id),
        )
        return updated.rowcount == 1
