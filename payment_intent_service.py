"""Caller-owned transactional payment-intent and Telegram invoice orchestration."""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationIdentityConflict,
    ExternalOperationLeaseError,
    ExternalOperationStatus,
    PaymentFingerprintSchema,
    build_payment_operation_fingerprint,
)
from external_operation_coordinator import ExternalOperationCoordinator
from payment_hmac_keyring import load_payment_hmac_keyring
from sqlite_payment_capabilities import create_sqlite_transaction_manager
from storage import _backend
from transaction_uow import TransactionPurpose


_PAYMENT_PROVIDER = "telegram"
_PAYMENT_OPERATION_TYPE = "telegram_stars_invoice_link"
_PAYMENT_REFERENCE_KIND = "invoice_payload"
_PAYMENT_FINGERPRINT_SCHEMA = PaymentFingerprintSchema(
    operation_type=_PAYMENT_OPERATION_TYPE,
    version=2,
    allowed_fields=frozenset({
        "plan_code",
        "operation_variant",
        "subscription_period_days",
        "currency_code",
        "amount_units",
    }),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _connection_factory() -> sqlite3.Connection:
    if _backend() != "sqlite":
        raise RuntimeError("WP-B2 currently requires the approved SQLite payment adapter")
    path = os.getenv("SQLITE_DB_PATH", "users_data.db").strip() or "users_data.db"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _manager():
    return create_sqlite_transaction_manager(_connection_factory)


def _lock_payment_user(
    uow, user_id: int, *, require_dispatch_allowed: bool = True
) -> None:
    fence = uow.authorization_fence.lock_authorization_fence(user_id)
    if require_dispatch_allowed and fence.dispatch_blocked:
        raise RuntimeError("payment dispatch is blocked by the user authorization fence")
    uow.payment.lock_payment_scope(user_id)


def _coordinator(uow) -> ExternalOperationCoordinator:
    return ExternalOperationCoordinator(
        uow.external_operations,
        clock=_now,
        lease_policy=lambda _domain, _operation_type: timedelta(minutes=5),
    )


def _require_owned_payment_operation(uow, operation_id: UUID, user_id: int):
    """Fail closed unless this operation belongs to this exact Telegram payment scope."""
    operation = uow.external_operations.get_operation(operation_id)
    if (
        operation is None
        or operation.envelope.domain is not ExternalOperationDomain.PAYMENT
        or operation.envelope.user_id != user_id
        or operation.envelope.provider != _PAYMENT_PROVIDER
        or operation.envelope.operation_type != _PAYMENT_OPERATION_TYPE
        or operation.envelope.fingerprint_schema_version != 2
    ):
        raise ExternalOperationIdentityConflict(
            "payment operation does not belong to the requested user/payment scope"
        )
    return operation


def reserve_payment_invoice_operation(
    *, user_id: int, plan: str, amount: int, payload: str,
    subscription_period_days: int, recurring_consent_version: str,
    recurring_consent_text_hash: str, recurring_consent_accepted_at: datetime,
    recurring_consent_action_id: str,
) -> UUID | None:
    """Reserve the legacy intent and ExternalOperation PREPARED atomically."""
    if type(subscription_period_days) is not int or subscription_period_days <= 0:
        raise ValueError("subscription_period_days must be a positive integer")
    if (
        not isinstance(recurring_consent_version, str)
        or not recurring_consent_version.strip()
        or len(recurring_consent_version) > 64
        or not isinstance(recurring_consent_text_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", recurring_consent_text_hash) is None
        or not isinstance(recurring_consent_accepted_at, datetime)
        or recurring_consent_accepted_at.tzinfo is None
        or recurring_consent_accepted_at.utcoffset() is None
        or not isinstance(recurring_consent_action_id, str)
        or not recurring_consent_action_id.strip()
        or len(recurring_consent_action_id) > 256
    ):
        raise ValueError("recurring consent evidence is invalid")
    keyring = load_payment_hmac_keyring()
    aliases = keyring.payment_identity_aliases(
        user_id=user_id,
        provider=_PAYMENT_PROVIDER,
        operation_type=_PAYMENT_OPERATION_TYPE,
        reference_kind=_PAYMENT_REFERENCE_KIND,
        provider_reference=payload,
    )
    active_identity = keyring.active_payment_identity(
        user_id=user_id,
        provider=_PAYMENT_PROVIDER,
        operation_type=_PAYMENT_OPERATION_TYPE,
        reference_kind=_PAYMENT_REFERENCE_KIND,
        provider_reference=payload,
    )
    fingerprint = build_payment_operation_fingerprint(
        schema=_PAYMENT_FINGERPRINT_SCHEMA,
        operation_type=_PAYMENT_OPERATION_TYPE,
        user_id=user_id,
        provider=_PAYMENT_PROVIDER,
        parameters={
            "plan_code": plan,
            "operation_variant": "recurring_subscription",
            "subscription_period_days": subscription_period_days,
            "currency_code": "XTR",
            "amount_units": amount,
        },
    )
    now = _now()
    operation_id = uuid4()
    envelope = ExternalOperationEnvelope(
        operation_id=operation_id,
        domain=ExternalOperationDomain.PAYMENT,
        operation_type=_PAYMENT_OPERATION_TYPE,
        provider=_PAYMENT_PROVIDER,
        fingerprint=fingerprint,
        created_at=now,
        user_id=user_id,
        external_reference_hash=active_identity.external_reference_hash,
        reference_algorithm_version=active_identity.reference_algorithm_version,
        reference_key_version=active_identity.reference_key_version,
        fingerprint_schema_version=2,
    )
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.PREPARE) as uow:
        _lock_payment_user(uow, user_id)
        reserved = uow.payment_intents.reserve_payment_intent(
            user_id=user_id, plan=plan, amount=amount, payload=payload, now=now,
            recurring_consent_version=recurring_consent_version,
            recurring_consent_text_hash=recurring_consent_text_hash,
            recurring_consent_accepted_at=recurring_consent_accepted_at,
            recurring_consent_action_id=recurring_consent_action_id,
            recurring_consent_period_days=subscription_period_days,
        )
        if not reserved:
            return None
        prepared = _coordinator(uow).prepare_in(
            uow.external_operations,
            envelope,
            actor_ref_hash=None,
            identity_aliases=aliases,
        )
    return prepared.envelope.operation_id


def start_payment_invoice_operation(
    *, user_id: int, operation_id: UUID
) -> tuple[UUID, int]:
    """Claim and mark RUNNING before invoking Telegram, in one local transaction."""
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.CLAIM) as uow:
        _lock_payment_user(uow, user_id)
        operation = _require_owned_payment_operation(uow, operation_id, user_id)
        if operation.status is ExternalOperationStatus.PREPARED:
            operation_age = _now() - operation.envelope.created_at
            if operation_age < timedelta(0) or operation_age >= timedelta(minutes=30):
                raise ExternalOperationLeaseError("invoice operation is expired")
        coordinator = _coordinator(uow)
        _record, lease = coordinator.claim_in(
            uow.external_operations,
            operation_id,
            owner_id="telegram-invoice-link",
            actor_ref_hash=None,
        )
        coordinator.mark_running_in(
            uow.external_operations,
            operation_id,
            lease_token=lease.lease_token,
            fencing_version=lease.fencing_version,
            actor_ref_hash=None,
        )
    return lease.lease_token, lease.fencing_version


def finish_payment_invoice_operation(
    *, user_id: int, operation_id: UUID, lease_token: UUID,
    fencing_version: int, target: ExternalOperationStatus,
    payload: str | None = None,
) -> None:
    """Persist the provider outcome; never retries or invokes Telegram."""
    if target not in {
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.UNKNOWN,
    }:
        raise ValueError("unsupported invoice-link completion state")
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        _lock_payment_user(uow, user_id, require_dispatch_allowed=False)
        _require_owned_payment_operation(uow, operation_id, user_id)
        _coordinator(uow).finish_in(
            uow.external_operations,
            operation_id,
            target=target,
            lease_token=lease_token,
            fencing_version=fencing_version,
            actor_ref_hash=None,
        )
        if target is ExternalOperationStatus.RETRYABLE_FAILURE:
            if not payload:
                raise ValueError("payload is required for a definitive Telegram rejection")
            updated = uow.payment_intents.mark_payment_intent_failed(
                payload=payload, user_id=user_id,
            )
            if not updated:
                raise RuntimeError("payment intent was not pending during rejection finalization")


def claim_payment_intent_checkout(
    *, payload: str, user_id: int, currency: str, amount: int,
    query_id: str, allowed_plans: tuple[str, ...],
    subscription_period_days: int, expected_recurring_consent_version: str,
    expected_recurring_consent_text_hash: str,
    expected_recurring_consent_period_days: int,
) -> bool:
    """Verify the created invoice operation and claim checkout in one local UoW."""
    if (
        type(subscription_period_days) is not int
        or subscription_period_days <= 0
        or expected_recurring_consent_period_days != subscription_period_days
        or not isinstance(expected_recurring_consent_version, str)
        or not expected_recurring_consent_version.strip()
        or not isinstance(expected_recurring_consent_text_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_recurring_consent_text_hash) is None
    ):
        return False
    keyring = load_payment_hmac_keyring()
    aliases = keyring.payment_identity_aliases(
        user_id=user_id,
        provider=_PAYMENT_PROVIDER,
        operation_type=_PAYMENT_OPERATION_TYPE,
        reference_kind=_PAYMENT_REFERENCE_KIND,
        provider_reference=payload,
    )
    now = _now()
    with _manager().payment_unit_of_work(purpose=TransactionPurpose.CLAIM) as uow:
        _lock_payment_user(uow, user_id)
        operation = None
        for alias in aliases:
            candidate = uow.external_operations.get_operation_by_identity(alias)
            if candidate is None:
                continue
            if operation is not None and operation.envelope.operation_id != candidate.envelope.operation_id:
                raise ExternalOperationIdentityConflict(
                    "retained HMAC aliases resolve to different payment operations"
                )
            operation = candidate
        if operation is None or operation.status is not ExternalOperationStatus.SUCCEEDED:
            return False
        if (
            operation.envelope.user_id != user_id
            or operation.envelope.provider != _PAYMENT_PROVIDER
            or operation.envelope.operation_type != _PAYMENT_OPERATION_TYPE
            or operation.envelope.fingerprint_schema_version != 2
        ):
            return False
        expected_fingerprints = {
            build_payment_operation_fingerprint(
                schema=_PAYMENT_FINGERPRINT_SCHEMA,
                operation_type=_PAYMENT_OPERATION_TYPE,
                user_id=user_id,
                provider=_PAYMENT_PROVIDER,
                parameters={
                    "plan_code": plan,
                    "operation_variant": "recurring_subscription",
                    "subscription_period_days": subscription_period_days,
                    "currency_code": currency,
                    "amount_units": amount,
                },
            )
            for plan in allowed_plans
        }
        if operation.envelope.fingerprint not in expected_fingerprints:
            return False
        return uow.payment_intents.claim_payment_intent_for_checkout(
            payload=payload,
            user_id=user_id,
            currency=currency,
            amount=amount,
            query_id=query_id,
            allowed_plans=allowed_plans,
            now=now,
            expected_recurring_consent_version=expected_recurring_consent_version,
            expected_recurring_consent_text_hash=expected_recurring_consent_text_hash,
            expected_recurring_consent_period_days=subscription_period_days,
        )
