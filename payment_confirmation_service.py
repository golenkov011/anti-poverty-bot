"""Durable Telegram payment receipt and atomic fenced settlement service."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

from sqlite_payment_capabilities import create_sqlite_transaction_manager
from commercial_storage import get_telegram_payment_event
from storage import _backend
from transaction_uow import (
    PaymentSettlementResult,
    PaymentSettlementStatus,
    PaymentEventReviewStatus,
    PaymentEventReconciliationStatus,
    TransactionPurpose,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_sqlite_payment_backend() -> None:
    if _backend() != "sqlite":
        raise RuntimeError("WP-B3 currently requires the approved SQLite payment adapter")


def _connection_factory() -> sqlite3.Connection:
    _require_sqlite_payment_backend()
    path = os.getenv("SQLITE_DB_PATH", "users_data.db").strip() or "users_data.db"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _manager():
    return create_sqlite_transaction_manager(_connection_factory)


def record_telegram_payment_event(
    *,
    charge_id: str,
    payload: str,
    user_id: int,
    currency: str,
    amount: int,
    is_recurring: bool,
    is_first_recurring: bool | None,
    expires_at: datetime | None,
) -> bool:
    """T1: persist/compare the Telegram receipt without consulting authorization."""
    with _manager().payment_inbox_unit_of_work() as uow:
        return uow.payment_events.record_event(
            charge_id=charge_id,
            payload=payload,
            user_id=user_id,
            currency=currency,
            amount=amount,
            is_recurring=is_recurring,
            is_first_recurring=is_first_recurring,
            expires_at=expires_at,
            received_at=_now(),
        )


def review_telegram_payment_event(
    *, charge_id: str, user_id: int, reason: str,
) -> bool:
    """Safely park an already-received charge for review under the payment fence."""
    now = _now()
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        if uow.settlement is None:
            raise RuntimeError("payment-settlement capability is unavailable")
        return uow.settlement.record_confirmed_payment_review(
            charge_id=charge_id, user_id=user_id, reason=reason, now=now,
        )


def promote_telegram_payment_event_to_review(
    *, charge_id: str, user_id: int, reason: str,
) -> PaymentEventReviewStatus:
    """Record a review-only inbox transition under the payment fence.

    Unlike the legacy settlement review helper, this capability never creates
    payment, intent, subscription or subscription-chain rows.
    """
    now = _now()
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        if uow.settlement is None:
            raise RuntimeError("payment-settlement capability is unavailable")
        return uow.settlement.record_admin_payment_event_review(
            charge_id=charge_id,
            user_id=user_id,
            reason=reason,
            now=now,
        )


def reconcile_telegram_payment_event_as_processed(
    *, charge_id: str,
) -> PaymentEventReconciliationStatus:
    """Reconcile one durable inbox event only when its exact paid access exists.

    The first read identifies which user's fence to acquire. The capability then
    re-reads all evidence inside the same caller-owned transaction.
    """
    if (
        not isinstance(charge_id, str)
        or not charge_id
        or charge_id != charge_id.strip()
        or len(charge_id) > 256
    ):
        raise ValueError("charge_id must be a bounded exact string")
    # Fail closed before even a read: this workflow has no PostgreSQL adapter.
    _require_sqlite_payment_backend()
    event = get_telegram_payment_event(charge_id)
    if event is None:
        return PaymentEventReconciliationStatus.NOT_FOUND
    user_id = event["user_id"]
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("durable payment event has an invalid owner identity")

    now = _now()
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        if fence.dispatch_blocked:
            return PaymentEventReconciliationStatus.FENCE_BLOCKED
        uow.payment.lock_payment_scope(user_id)
        if uow.settlement is None:
            raise RuntimeError("payment-settlement capability is unavailable")
        return uow.settlement.mark_payment_event_processed_from_existing_entitlement(
            charge_id=charge_id,
            user_id=user_id,
            now=now,
        )


def settle_telegram_payment_event(
    *, charge_id: str, user_id: int,
) -> PaymentSettlementResult:
    """T2: fenced, atomic ledger/intent/subscription/chain/inbox settlement."""
    now = _now()
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        if uow.settlement is None:
            raise RuntimeError("payment-settlement capability is unavailable")
        if fence.dispatch_blocked:
            recorded = uow.settlement.record_confirmed_payment_review(
                charge_id=charge_id,
                user_id=user_id,
                reason="Authorization fence blocks automatic entitlement activation",
                now=now,
            )
            return PaymentSettlementResult(
                PaymentSettlementStatus.REVIEW_REQUIRED
                if recorded else PaymentSettlementStatus.ALREADY_PROCESSED
            )
        return uow.settlement.settle_confirmed_payment(
            charge_id=charge_id,
            user_id=user_id,
            now=now,
        )


def create_premium_plan_for_payment(
    *, user_id: int, charge_id: str, privacy_version: str,
    task_titles: tuple[str, ...], due_days: tuple[int, ...],
) -> int:
    """Create the premium plan only under the exact paid-charge and consent proof."""
    now = _now()
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        if fence.dispatch_blocked:
            return 0
        if uow.settlement is None:
            raise RuntimeError("payment-settlement capability is unavailable")
        return uow.settlement.create_premium_plan(
            user_id=user_id,
            charge_id=charge_id,
            privacy_version=privacy_version,
            task_titles=task_titles,
            due_days=due_days,
            now=now,
        )
