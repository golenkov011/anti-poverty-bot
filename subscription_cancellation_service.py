"""Unified Telegram Stars subscription auto-renew cancellation service.

All local state transitions use a purpose-bound caller-owned UoW. Telegram I/O
is performed only after the RUNNING transition has committed.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Awaitable, Callable
from uuid import UUID, uuid4

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationIdentity,
    ExternalOperationIdentityConflict,
    ExternalOperationStatus,
    PaymentFingerprintSchema,
    build_payment_operation_fingerprint,
)
from external_operation_coordinator import ExternalOperationCoordinator
from payment_hmac_keyring import (
    PaymentHMACKeyring, load_payment_hmac_keyring,
    load_payment_workflow_key_version,
)
from sqlite_payment_capabilities import create_sqlite_transaction_manager
from storage import _backend
from transaction_uow import SubscriptionCancellationSnapshot
from user_authorization_fence import AuthorizationFenceReason


_PROVIDER = "telegram"
_OPERATION_TYPE = "telegram_subscription_auto_renew_cancel"
_REFERENCE_KIND = "telegram_subscription_chain_cancel"
_FINGERPRINT_SCHEMA = PaymentFingerprintSchema(
    operation_type=_OPERATION_TYPE,
    version=1,
    allowed_fields=frozenset({"plan_code", "currency_code", "amount_units"}),
)


class CancellationActorKind(StrEnum):
    USER = "user"
    ADMIN = "admin"
    ACCOUNT_CLOSE = "account_close"


class CancellationResultStatus(StrEnum):
    SUCCEEDED = "succeeded"
    UNKNOWN = "unknown"
    IN_PROGRESS = "in_progress"
    ALREADY_DISABLED = "already_disabled"
    NOT_FOUND = "not_found"
    NEEDS_REVIEW = "needs_review"


class CancellationReviewAcknowledgementStatus(StrEnum):
    ACKNOWLEDGED = "acknowledged"
    ALREADY_ACKNOWLEDGED = "already_acknowledged"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    FENCE_BLOCKED = "fence_blocked"


@dataclass(frozen=True, slots=True)
class CancellationRequest:
    user_id: int
    initial_charge_id: str
    actor_id: int
    actor_kind: CancellationActorKind

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if type(self.actor_id) is not int or self.actor_id <= 0:
            raise ValueError("actor_id must be a positive integer")
        if (
            not isinstance(self.initial_charge_id, str)
            or not self.initial_charge_id
            or self.initial_charge_id != self.initial_charge_id.strip()
        ):
            raise ValueError("initial_charge_id must be canonical and non-empty")
        if len(self.initial_charge_id) > 512:
            raise ValueError("initial_charge_id is too long")
        if not isinstance(self.actor_kind, CancellationActorKind):
            raise TypeError("actor_kind must be a CancellationActorKind")
        if self.actor_kind in {
            CancellationActorKind.USER,
            CancellationActorKind.ACCOUNT_CLOSE,
        } and self.actor_id != self.user_id:
            raise ValueError("user/account-close cancellation actor must match the subscription owner")


@dataclass(frozen=True, slots=True)
class CancellationResult:
    status: CancellationResultStatus
    expires_at: datetime | None = None


TelegramCancellationCall = Callable[[int, str], Awaitable[bool]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _connection_factory() -> sqlite3.Connection:
    if _backend() != "sqlite":
        raise RuntimeError("subscription cancellation currently requires the approved SQLite adapter")
    path = os.getenv("SQLITE_DB_PATH", "users_data.db").strip() or "users_data.db"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _manager():
    return create_sqlite_transaction_manager(_connection_factory)


def _actor_ref_hash(request: CancellationRequest, keyring: PaymentHMACKeyring) -> str:
    payload = (
        b"antibednost:subscription-cancellation-actor:v1:"
        + request.actor_kind.value.encode("ascii") + b":"
        + str(request.actor_id).encode("ascii")
    )
    return hmac.new(keyring.active_key, payload, hashlib.sha256).hexdigest()


def _lock_user(
    uow, request: CancellationRequest, *, require_dispatch_allowed: bool
) -> None:
    fence = uow.authorization_fence.lock_authorization_fence(request.user_id)
    if request.actor_kind is CancellationActorKind.ACCOUNT_CLOSE:
        if (
            not fence.dispatch_blocked
            or fence.reason is not AuthorizationFenceReason.ACCOUNT_CLOSE
        ):
            raise PermissionError("account-close cancellation requires the ACCOUNT_CLOSE fence")
    elif require_dispatch_allowed and fence.dispatch_blocked:
        raise PermissionError("authorization fence blocks new cancellation dispatch")
    uow.payment.lock_payment_scope(request.user_id)


def _identity_aliases(keyring: PaymentHMACKeyring, request: CancellationRequest) -> tuple[ExternalOperationIdentity, ...]:
    return keyring.payment_identity_aliases(
        user_id=request.user_id,
        provider=_PROVIDER,
        operation_type=_OPERATION_TYPE,
        reference_kind=_REFERENCE_KIND,
        provider_reference=request.initial_charge_id,
    )


def _fingerprint(snapshot: SubscriptionCancellationSnapshot):
    return build_payment_operation_fingerprint(
        schema=_FINGERPRINT_SCHEMA,
        operation_type=_OPERATION_TYPE,
        user_id=snapshot.user_id,
        provider=_PROVIDER,
        parameters={
            "plan_code": snapshot.plan,
            "currency_code": snapshot.currency,
            "amount_units": snapshot.amount,
        },
    )


def _find_existing(uow, aliases: tuple[ExternalOperationIdentity, ...]):
    found = None
    for alias in aliases:
        candidate = uow.external_operations.get_operation_by_identity(alias)
        if candidate is None:
            continue
        if found is not None and found.envelope.operation_id != candidate.envelope.operation_id:
            raise ExternalOperationIdentityConflict(
                "retained cancellation identity aliases resolve to multiple operations"
            )
        found = candidate
    return found


def _coordinator(uow) -> ExternalOperationCoordinator:
    return ExternalOperationCoordinator(
        uow.external_operations,
        clock=_now,
        lease_policy=lambda _domain, _operation_type: timedelta(minutes=5),
    )


def acknowledge_chain_cancel_review(
    initial_charge_id: str, admin_id: int
) -> CancellationReviewAcknowledgementStatus:
    """Close one reviewed queue row while preserving its NEEDS_REVIEW operation."""
    if (
        not isinstance(initial_charge_id, str)
        or not initial_charge_id
        or initial_charge_id != initial_charge_id.strip()
        or len(initial_charge_id) > 512
        or type(admin_id) is not int
        or admin_id <= 0
    ):
        raise ValueError("invalid cancellation review acknowledgement identity")
    if _backend() != "sqlite":
        raise RuntimeError("cancellation review acknowledgement requires the approved SQLite adapter")

    # This locator read obtains only the owner ID needed to acquire the fence.
    # The row and owner are revalidated inside the fenced transaction below.
    connection = _connection_factory()
    try:
        owner = connection.execute(
            "SELECT user_id FROM subscription_cancel_confirmations "
            "WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()
    finally:
        connection.close()
    if owner is None:
        return CancellationReviewAcknowledgementStatus.NOT_FOUND
    user_id = owner["user_id"]
    if type(user_id) is not int or user_id <= 0:
        return CancellationReviewAcknowledgementStatus.CONFLICT

    keyring = load_payment_hmac_keyring()
    with _manager().subscription_cancellation_unit_of_work() as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        if fence.dispatch_blocked:
            return CancellationReviewAcknowledgementStatus.FENCE_BLOCKED
        uow.payment.lock_payment_scope(user_id)
        confirmation_status = uow.subscription_cancellation.get_chain_cancel_confirmation_status(
            initial_charge_id=initial_charge_id,
            user_id=user_id,
        )
        if confirmation_status == "acknowledged_unresolved":
            return CancellationReviewAcknowledgementStatus.ALREADY_ACKNOWLEDGED
        if confirmation_status is None:
            return CancellationReviewAcknowledgementStatus.NOT_FOUND
        if confirmation_status != "processing":
            return CancellationReviewAcknowledgementStatus.CONFLICT

        snapshot = uow.subscription_cancellation.get_cancellation_snapshot(
            user_id=user_id,
            initial_charge_id=initial_charge_id,
        )
        if snapshot is None:
            return CancellationReviewAcknowledgementStatus.CONFLICT

        aliases = keyring.payment_identity_aliases(
            user_id=user_id,
            provider=_PROVIDER,
            operation_type=_OPERATION_TYPE,
            reference_kind=_REFERENCE_KIND,
            provider_reference=initial_charge_id,
        )
        try:
            operation = _find_existing(uow, aliases)
        except ExternalOperationIdentityConflict:
            return CancellationReviewAcknowledgementStatus.CONFLICT
        expected_workflow_id = keyring.workflow_id(
            key_version=load_payment_workflow_key_version(),
            purpose="subscription-chain",
            user_id=user_id,
            reference=initial_charge_id,
        )
        if operation is None or expected_workflow_id is None:
            return CancellationReviewAcknowledgementStatus.CONFLICT
        if (
            operation.envelope.domain is not ExternalOperationDomain.PAYMENT
            or operation.envelope.user_id != user_id
            or operation.envelope.provider != _PROVIDER
            or operation.envelope.operation_type != _OPERATION_TYPE
            or operation.envelope.fingerprint_schema_version != 1
            or operation.envelope.fingerprint != _fingerprint(snapshot)
            or operation.envelope.workflow_id != expected_workflow_id
            or operation.envelope.canonical_identity not in aliases
            or operation.status is not ExternalOperationStatus.NEEDS_REVIEW
        ):
            return CancellationReviewAcknowledgementStatus.CONFLICT

        result = uow.subscription_cancellation.acknowledge_chain_cancel_confirmation(
            initial_charge_id=initial_charge_id,
            user_id=user_id,
            admin_id=admin_id,
            now=_now(),
        )
        return CancellationReviewAcknowledgementStatus(result)


def _reserve(request: CancellationRequest, keyring: PaymentHMACKeyring):
    aliases = _identity_aliases(keyring, request)
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().subscription_cancellation_unit_of_work() as uow:
        _lock_user(uow, request, require_dispatch_allowed=True)
        snapshot = uow.subscription_cancellation.get_cancellation_snapshot(
            user_id=request.user_id,
            initial_charge_id=request.initial_charge_id,
            allow_blocked_after_confirmed_effect=(
                request.actor_kind is CancellationActorKind.ACCOUNT_CLOSE
            ),
        )
        if snapshot is None:
            return None, None
        existing = _find_existing(uow, aliases)
        expected_fingerprint = _fingerprint(snapshot)
        if existing is not None:
            # Legacy cancellation rows without workflow correlation cannot be
            # rebound safely: a PREPARED row is not proof of our current chain.
            if existing.envelope.workflow_id is None:
                raise ExternalOperationIdentityConflict(
                    "legacy cancellation operation has no workflow correlation and requires manual review"
                )
            expected_workflow_id = keyring.workflow_id(
                key_version=load_payment_workflow_key_version(),
                purpose="subscription-chain",
                user_id=request.user_id,
                reference=request.initial_charge_id,
            )
            if (
                existing.envelope.domain is not ExternalOperationDomain.PAYMENT
                or existing.envelope.user_id != request.user_id
                or existing.envelope.provider != _PROVIDER
                or existing.envelope.operation_type != _OPERATION_TYPE
                or existing.envelope.fingerprint_schema_version != 1
                or existing.envelope.fingerprint != expected_fingerprint
                or (
                    expected_workflow_id is not None
                    and existing.envelope.workflow_id != expected_workflow_id
                )
            ):
                raise ExternalOperationIdentityConflict(
                    "existing cancellation operation does not match the exact subscription chain"
                )
            return existing, snapshot
        if not snapshot.subscription_auto_renew or snapshot.chain_auto_renew != "enabled":
            return None, snapshot

        now = _now()
        workflow_id = keyring.workflow_id(
            key_version=load_payment_workflow_key_version(),
            purpose="subscription-chain",
            user_id=request.user_id,
            reference=request.initial_charge_id,
        )
        identity = keyring.active_payment_identity(
            user_id=request.user_id,
            provider=_PROVIDER,
            operation_type=_OPERATION_TYPE,
            reference_kind=_REFERENCE_KIND,
            provider_reference=request.initial_charge_id,
        )
        envelope = ExternalOperationEnvelope(
            operation_id=uuid4(),
            domain=ExternalOperationDomain.PAYMENT,
            operation_type=_OPERATION_TYPE,
            provider=_PROVIDER,
            fingerprint=expected_fingerprint,
            created_at=now,
            user_id=request.user_id,
            external_reference_hash=identity.external_reference_hash,
            reference_algorithm_version=identity.reference_algorithm_version,
            reference_key_version=identity.reference_key_version,
            fingerprint_schema_version=1,
            workflow_id=workflow_id,
        )
        record = _coordinator(uow).prepare_in(
            uow.external_operations,
            envelope,
            actor_ref_hash=actor_hash,
            identity_aliases=aliases,
        )
        return record, snapshot


def _claim(
    request: CancellationRequest,
    keyring: PaymentHMACKeyring,
    operation_id: UUID,
    expected_snapshot: SubscriptionCancellationSnapshot,
):
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().subscription_cancellation_unit_of_work() as uow:
        _lock_user(uow, request, require_dispatch_allowed=True)
        coordinator = _coordinator(uow)
        current = uow.external_operations.get_operation(operation_id)
        if current is None or current.envelope.user_id != request.user_id:
            return None
        snapshot = uow.subscription_cancellation.get_cancellation_snapshot(
            user_id=request.user_id,
            initial_charge_id=request.initial_charge_id,
            allow_blocked_after_confirmed_effect=(
                request.actor_kind is CancellationActorKind.ACCOUNT_CLOSE
            ),
        )
        if snapshot is None:
            return None
        if not isinstance(expected_snapshot, SubscriptionCancellationSnapshot):
            raise TypeError("expected_snapshot must be a SubscriptionCancellationSnapshot")
        if snapshot != expected_snapshot:
            raise ExternalOperationIdentityConflict(
                "subscription chain changed between cancellation reservation and claim"
            )

        # T1 reservation and T2 claim are separate transactions. Revalidate the
        # exact immutable subscription-chain identity under the T2 lock so a
        # renewal or chain mutation between them cannot reuse a stale operation.
        expected_workflow_id = keyring.workflow_id(
            key_version=load_payment_workflow_key_version(),
            purpose="subscription-chain",
            user_id=request.user_id,
            reference=request.initial_charge_id,
        )
        envelope = current.envelope
        if (
            envelope.domain is not ExternalOperationDomain.PAYMENT
            or envelope.user_id != request.user_id
            or envelope.provider != _PROVIDER
            or envelope.operation_type != _OPERATION_TYPE
            or envelope.fingerprint_schema_version != 1
            or envelope.fingerprint != _fingerprint(snapshot)
            or envelope.workflow_id != expected_workflow_id
        ):
            raise ExternalOperationIdentityConflict(
                "subscription chain changed between cancellation reservation and claim"
            )

        refund = uow.external_operations.get_operation_by_workflow(
            user_id=request.user_id,
            workflow_id=expected_workflow_id,
            operation_type="telegram_star_payment_refund",
        )
        if refund is not None:
            return None

        if not snapshot.subscription_auto_renew and snapshot.chain_auto_renew == "disabled":
            return current, None
        if current.status in {
            ExternalOperationStatus.UNKNOWN,
            ExternalOperationStatus.NEEDS_REVIEW,
            ExternalOperationStatus.RUNNING,
            ExternalOperationStatus.CLAIMED,
            ExternalOperationStatus.SUCCEEDED,
            ExternalOperationStatus.CANCELLED,
        }:
            return current, None
        _claimed, lease = coordinator.claim_in(
            uow.external_operations,
            operation_id,
            owner_id="telegram-subscription-cancellation",
            actor_ref_hash=actor_hash,
        )
        coordinator.mark_running_in(
            uow.external_operations,
            operation_id,
            lease_token=lease.lease_token,
            fencing_version=lease.fencing_version,
            actor_ref_hash=actor_hash,
        )
        return current, lease


def _finalize(
    request: CancellationRequest,
    keyring: PaymentHMACKeyring,
    snapshot: SubscriptionCancellationSnapshot,
    operation_id: UUID,
    lease_token: UUID,
    fencing_version: int,
    *,
    confirmed_success: bool,
) -> None:
    actor_hash = _actor_ref_hash(request, keyring)
    target = (
        ExternalOperationStatus.SUCCEEDED
        if confirmed_success else ExternalOperationStatus.UNKNOWN
    )
    with _manager().subscription_cancellation_unit_of_work() as uow:
        _lock_user(uow, request, require_dispatch_allowed=False)
        if confirmed_success:
            updated = uow.subscription_cancellation.disable_auto_renew(
                snapshot=snapshot,
                now=_now(),
                allow_blocked_after_confirmed_effect=True,
            )
            if not updated:
                raise RuntimeError("exact subscription chain could not be finalized")
        _coordinator(uow).finish_in(
            uow.external_operations,
            operation_id,
            target=target,
            lease_token=lease_token,
            fencing_version=fencing_version,
            actor_ref_hash=actor_hash,
        )


def _mark_needs_review(
    request: CancellationRequest,
    keyring: PaymentHMACKeyring,
    operation_id: UUID,
) -> None:
    """Quarantine a confirmed provider effect when atomic local finalization fails."""
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().subscription_cancellation_unit_of_work() as uow:
        _lock_user(uow, request, require_dispatch_allowed=False)
        current = uow.external_operations.get_operation(operation_id)
        if current is None or current.status is not ExternalOperationStatus.RUNNING:
            return
        _coordinator(uow).mark_needs_review_in(
            uow.external_operations,
            operation_id,
            actor_ref_hash=actor_hash,
        )


def _expire_stale_running(
    request: CancellationRequest,
    keyring: PaymentHMACKeyring,
    operation_id: UUID,
):
    """Move an expired RUNNING cancellation to UNKNOWN without redispatch."""
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().subscription_cancellation_unit_of_work() as uow:
        _lock_user(uow, request, require_dispatch_allowed=False)
        current = uow.external_operations.get_operation(operation_id)
        if current is None or current.status is not ExternalOperationStatus.RUNNING:
            return current
        now = _now()
        if current.lease_expires_at is None or current.lease_token is None:
            _coordinator(uow).mark_needs_review_in(
                uow.external_operations,
                operation_id,
                actor_ref_hash=actor_hash,
            )
            return uow.external_operations.get_operation(operation_id)
        if current.lease_expires_at > now:
            return current
        return _coordinator(uow).expire_running_in(
            uow.external_operations,
            operation_id,
            actor_ref_hash=actor_hash,
        )


async def execute_subscription_cancellation(
    request: CancellationRequest,
    *,
    telegram_call: TelegramCancellationCall,
) -> CancellationResult:
    """Run T1, T2, one external call, and atomic T3 for user/admin/account-close callers."""
    if not callable(telegram_call):
        raise TypeError("telegram_call must be callable")
    keyring = load_payment_hmac_keyring()
    record, snapshot = _reserve(request, keyring)
    if record is None:
        return CancellationResult(CancellationResultStatus.NOT_FOUND)
    if record.status is ExternalOperationStatus.SUCCEEDED:
        if snapshot is not None and (
            not snapshot.subscription_auto_renew
            and snapshot.chain_auto_renew == "disabled"
        ):
            return CancellationResult(
                CancellationResultStatus.ALREADY_DISABLED,
                snapshot.expires_at,
            )
        return CancellationResult(
            CancellationResultStatus.NEEDS_REVIEW,
            snapshot.expires_at if snapshot else None,
        )
    if snapshot is None:
        return CancellationResult(CancellationResultStatus.NEEDS_REVIEW)
    if record.status is ExternalOperationStatus.NEEDS_REVIEW:
        return CancellationResult(CancellationResultStatus.NEEDS_REVIEW, snapshot.expires_at)
    if record.status is ExternalOperationStatus.UNKNOWN:
        return CancellationResult(CancellationResultStatus.UNKNOWN, snapshot.expires_at)
    if record.status is ExternalOperationStatus.RUNNING:
        if record.lease_expires_at is None or record.lease_expires_at <= _now():
            record = _expire_stale_running(
                request, keyring, record.envelope.operation_id,
            )
            if record is None:
                return CancellationResult(CancellationResultStatus.NEEDS_REVIEW, snapshot.expires_at)
            if record.status is ExternalOperationStatus.UNKNOWN:
                return CancellationResult(CancellationResultStatus.UNKNOWN, snapshot.expires_at)
            if record.status is ExternalOperationStatus.NEEDS_REVIEW:
                return CancellationResult(CancellationResultStatus.NEEDS_REVIEW, snapshot.expires_at)
        return CancellationResult(CancellationResultStatus.IN_PROGRESS, snapshot.expires_at)
    if record.status is ExternalOperationStatus.CLAIMED:
        return CancellationResult(CancellationResultStatus.IN_PROGRESS, snapshot.expires_at)

    claimed = _claim(request, keyring, record.envelope.operation_id, snapshot)
    if claimed is None:
        return CancellationResult(CancellationResultStatus.NEEDS_REVIEW, snapshot.expires_at)
    current, lease = claimed
    if lease is None:
        if (
            not snapshot.subscription_auto_renew
            and snapshot.chain_auto_renew == "disabled"
        ):
            return CancellationResult(CancellationResultStatus.ALREADY_DISABLED, snapshot.expires_at)
        if current.status is ExternalOperationStatus.SUCCEEDED:
            return CancellationResult(CancellationResultStatus.ALREADY_DISABLED, snapshot.expires_at)
        if current.status is ExternalOperationStatus.NEEDS_REVIEW:
            return CancellationResult(CancellationResultStatus.NEEDS_REVIEW, snapshot.expires_at)
        if current.status is ExternalOperationStatus.UNKNOWN:
            return CancellationResult(CancellationResultStatus.UNKNOWN, snapshot.expires_at)
        return CancellationResult(CancellationResultStatus.IN_PROGRESS, snapshot.expires_at)

    try:
        # The T2 UoW has committed before this external call begins.
        provider_result = await telegram_call(request.user_id, request.initial_charge_id)
    except asyncio.CancelledError:
        try:
            _finalize(
                request, keyring, snapshot, record.envelope.operation_id,
                lease.lease_token, lease.fencing_version, confirmed_success=False,
            )
        except Exception:
            pass
        raise
    except Exception:
        _finalize(
            request, keyring, snapshot, record.envelope.operation_id,
            lease.lease_token, lease.fencing_version, confirmed_success=False,
        )
        return CancellationResult(CancellationResultStatus.UNKNOWN, snapshot.expires_at)

    if provider_result is not True:
        _finalize(
            request, keyring, snapshot, record.envelope.operation_id,
            lease.lease_token, lease.fencing_version, confirmed_success=False,
        )
        return CancellationResult(CancellationResultStatus.UNKNOWN, snapshot.expires_at)

    try:
        _finalize(
            request, keyring, snapshot, record.envelope.operation_id,
            lease.lease_token, lease.fencing_version, confirmed_success=True,
        )
    except Exception:
        # Telegram confirmed the effect. Never dispatch the cancellation again:
        # preserve the failed local transaction and quarantine the operation.
        try:
            _mark_needs_review(
                request, keyring, record.envelope.operation_id,
            )
        except Exception:
            # If storage is unavailable, RUNNING remains a safe no-retry fence.
            pass
        raise
    return CancellationResult(CancellationResultStatus.SUCCEEDED, snapshot.expires_at)
