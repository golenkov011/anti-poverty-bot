"""Fenced Telegram Stars refund workflow with one external dispatch per operation."""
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
    ExternalOperationEvidenceOutcome,
    ExternalOperationEnvelope,
    ExternalOperationIdentity,
    ExternalOperationIdentityConflict,
    ExternalOperationStatus,
    _issue_verified_external_operation_evidence,
    PaymentFingerprintSchema,
    build_payment_operation_fingerprint,
)
from external_operation_coordinator import ExternalOperationCoordinator
from payment_hmac_keyring import (
    PaymentHMACKeyring,
    load_payment_hmac_keyring,
    load_payment_workflow_key_version,
)
from refund_chain_resolver import (
    RefundChainResolutionStatus,
    resolve_refund_chain,
)
from sqlite_payment_capabilities import create_sqlite_transaction_manager
from storage import _backend
from transaction_uow import RefundPaymentSnapshot


_PROVIDER = "telegram"
_OPERATION_TYPE = "telegram_star_payment_refund"
_REFERENCE_KIND = "telegram_star_payment_refund"
_FINGERPRINT_SCHEMA = PaymentFingerprintSchema(
    operation_type=_OPERATION_TYPE,
    version=1,
    allowed_fields=frozenset({"plan_code", "currency_code", "amount_units"}),
)

_CANCEL_OPERATION_TYPE = "telegram_subscription_auto_renew_cancel"
_CANCEL_REFERENCE_KIND = "telegram_subscription_chain_cancel"
_CANCEL_FINGERPRINT_SCHEMA = PaymentFingerprintSchema(
    operation_type=_CANCEL_OPERATION_TYPE,
    version=1,
    allowed_fields=frozenset({"plan_code", "currency_code", "amount_units"}),
)


class RefundActorKind(StrEnum):
    ADMIN = "admin"


class RefundResultStatus(StrEnum):
    SUCCEEDED = "succeeded"
    UNKNOWN = "unknown"
    IN_PROGRESS = "in_progress"
    ALREADY_REFUNDED = "already_refunded"
    NOT_FOUND = "not_found"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True, slots=True)
class RefundRequest:
    user_id: int
    charge_id: str
    actor_id: int
    actor_kind: RefundActorKind = RefundActorKind.ADMIN

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if type(self.actor_id) is not int or self.actor_id <= 0:
            raise ValueError("actor_id must be a positive integer")
        if (
            not isinstance(self.charge_id, str)
            or not self.charge_id
            or self.charge_id != self.charge_id.strip()
            or len(self.charge_id) > 512
        ):
            raise ValueError("charge_id must be canonical and bounded")
        if not isinstance(self.actor_kind, RefundActorKind):
            raise TypeError("actor_kind must be a RefundActorKind")


@dataclass(frozen=True, slots=True)
class RefundResult:
    status: RefundResultStatus


@dataclass(frozen=True, slots=True)
class _Reservation:
    snapshot: RefundPaymentSnapshot
    operation_id: UUID
    lease_token: UUID
    fencing_version: int


TelegramRefundCall = Callable[[int, str], Awaitable[bool]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _connection_factory() -> sqlite3.Connection:
    if _backend() != "sqlite":
        raise RuntimeError("payment refund currently requires the approved SQLite adapter")
    path = os.getenv("SQLITE_DB_PATH", "users_data.db").strip() or "users_data.db"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _manager():
    return create_sqlite_transaction_manager(_connection_factory)


def _actor_ref_hash(request: RefundRequest, keyring: PaymentHMACKeyring) -> str:
    payload = (
        b"antibednost:payment-refund-actor:v1:"
        + request.actor_kind.value.encode("ascii") + b":"
        + str(request.actor_id).encode("ascii")
    )
    return hmac.new(keyring.active_key, payload, hashlib.sha256).hexdigest()


def _identity_aliases(
    keyring: PaymentHMACKeyring, request: RefundRequest
) -> tuple[ExternalOperationIdentity, ...]:
    return keyring.payment_identity_aliases(
        user_id=request.user_id,
        provider=_PROVIDER,
        operation_type=_OPERATION_TYPE,
        reference_kind=_REFERENCE_KIND,
        provider_reference=request.charge_id,
    )


def _fingerprint(snapshot: RefundPaymentSnapshot):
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
                "retained payment identity aliases resolve to multiple operations"
            )
        found = candidate
    return found


def _coordinator(uow) -> ExternalOperationCoordinator:
    return ExternalOperationCoordinator(
        uow.external_operations,
        clock=_now,
        lease_policy=lambda _domain, _operation_type: timedelta(minutes=5),
    )


def _lock_user(uow, user_id: int, *, require_dispatch_allowed: bool):
    fence = uow.authorization_fence.lock_authorization_fence(user_id)
    if require_dispatch_allowed and fence.dispatch_blocked:
        raise PermissionError("authorization fence blocks refund dispatch")
    uow.payment.lock_payment_scope(user_id)
    return fence


def _reserve(
    request: RefundRequest, keyring: PaymentHMACKeyring
) -> tuple[RefundResultStatus, _Reservation | None]:
    aliases = _identity_aliases(keyring, request)
    actor_hash = _actor_ref_hash(request, keyring)
    key_version = load_payment_workflow_key_version()

    with _manager().payment_refund_unit_of_work() as uow:
        fence = _lock_user(
            uow, request.user_id, require_dispatch_allowed=False
        )
        snapshot = uow.refund.get_payment_for_refund(
            user_id=request.user_id, charge_id=request.charge_id
        )
        if snapshot is None:
            return RefundResultStatus.NOT_FOUND, None

        if snapshot.status == "refunded":
            existing_refund = _find_existing(uow, aliases)
            if existing_refund is not None:
                chain_resolution = resolve_refund_chain(
                    snapshot=snapshot,
                    candidates=uow.refund.list_refund_chain_candidates(snapshot=snapshot),
                )
                if chain_resolution.status is RefundChainResolutionStatus.FOUND:
                    assert chain_resolution.candidate is not None
                    expected_workflow_id = keyring.workflow_id(
                        key_version=key_version,
                        purpose="subscription-chain",
                        user_id=request.user_id,
                        reference=chain_resolution.candidate.initial_charge_id,
                    )
                elif chain_resolution.status is RefundChainResolutionStatus.UNMATCHED:
                    expected_workflow_id = keyring.workflow_id(
                        key_version=key_version,
                        purpose="unmatched-refund",
                        user_id=request.user_id,
                        reference=request.charge_id,
                    )
                else:
                    return RefundResultStatus.NEEDS_REVIEW, None

                if (
                    existing_refund.envelope.domain is not ExternalOperationDomain.PAYMENT
                    or existing_refund.envelope.user_id != request.user_id
                    or existing_refund.envelope.provider != _PROVIDER
                    or existing_refund.envelope.operation_type != _OPERATION_TYPE
                    or existing_refund.envelope.fingerprint_schema_version != 1
                    or existing_refund.envelope.fingerprint != _fingerprint(snapshot)
                    or existing_refund.envelope.workflow_id != expected_workflow_id
                ):
                    return RefundResultStatus.NEEDS_REVIEW, None
                if existing_refund.status is ExternalOperationStatus.UNKNOWN:
                    if not uow.refund.reconcile_refunded_payment(snapshot=snapshot, now=_now()):
                        return RefundResultStatus.NEEDS_REVIEW, None
                    return RefundResultStatus.UNKNOWN, None
                if existing_refund.status in {
                    ExternalOperationStatus.RUNNING,
                    ExternalOperationStatus.CLAIMED,
                }:
                    return RefundResultStatus.IN_PROGRESS, None
                if existing_refund.status is ExternalOperationStatus.NEEDS_REVIEW:
                    if not uow.refund.reconcile_refunded_payment(snapshot=snapshot, now=_now()):
                        return RefundResultStatus.NEEDS_REVIEW, None
                    return RefundResultStatus.NEEDS_REVIEW, None
                if existing_refund.status is not ExternalOperationStatus.SUCCEEDED:
                    return RefundResultStatus.NEEDS_REVIEW, None
            if not uow.refund.reconcile_refunded_payment(snapshot=snapshot, now=_now()):
                return RefundResultStatus.NEEDS_REVIEW, None
            return RefundResultStatus.ALREADY_REFUNDED, None
        if fence.dispatch_blocked:
            raise PermissionError("authorization fence blocks refund dispatch")

        chain_resolution = resolve_refund_chain(
            snapshot=snapshot,
            candidates=uow.refund.list_refund_chain_candidates(snapshot=snapshot),
        )
        if chain_resolution.status in {
            RefundChainResolutionStatus.NOT_FOUND,
            RefundChainResolutionStatus.AMBIGUOUS,
            RefundChainResolutionStatus.CONFLICT,
        }:
            return RefundResultStatus.NEEDS_REVIEW, None

        if chain_resolution.status is RefundChainResolutionStatus.FOUND:
            assert chain_resolution.candidate is not None
            if (
                request.charge_id in {
                    chain_resolution.candidate.initial_charge_id,
                    chain_resolution.candidate.last_charge_id,
                }
                and chain_resolution.candidate.auto_renew != "disabled"
            ):
                # Refunding a charge that anchors or currently advances this chain
                # must not proceed while the provider-chain auto-renew state is
                # enabled or unknown, even if the subscription row says disabled.
                return RefundResultStatus.NEEDS_REVIEW, None
            workflow_id = keyring.workflow_id(
                key_version=key_version,
                purpose="subscription-chain",
                user_id=request.user_id,
                reference=chain_resolution.candidate.initial_charge_id,
            )
        else:
            workflow_id = keyring.workflow_id(
                key_version=key_version,
                purpose="unmatched-refund",
                user_id=request.user_id,
                reference=request.charge_id,
            )

        if chain_resolution.status is RefundChainResolutionStatus.FOUND:
            assert chain_resolution.candidate is not None
            cancellation_aliases = keyring.payment_identity_aliases(
                user_id=request.user_id,
                provider=_PROVIDER,
                operation_type=_CANCEL_OPERATION_TYPE,
                reference_kind=_CANCEL_REFERENCE_KIND,
                provider_reference=chain_resolution.candidate.initial_charge_id,
            )
            cancellation_by_identity = _find_existing(uow, cancellation_aliases)
            cancellation_by_workflow = uow.external_operations.get_operation_by_workflow(
                user_id=request.user_id,
                workflow_id=workflow_id,
                operation_type=_CANCEL_OPERATION_TYPE,
            )
            if (
                cancellation_by_identity is not None
                and cancellation_by_workflow is not None
                and cancellation_by_identity.envelope.operation_id
                != cancellation_by_workflow.envelope.operation_id
            ):
                raise ExternalOperationIdentityConflict(
                    "subscription cancellation identity and workflow resolve to different operations"
                )
            cancellation = cancellation_by_identity or cancellation_by_workflow
            expected_cancellation_fingerprint = build_payment_operation_fingerprint(
                schema=_CANCEL_FINGERPRINT_SCHEMA,
                operation_type=_CANCEL_OPERATION_TYPE,
                user_id=request.user_id,
                provider=_PROVIDER,
                parameters={
                    "plan_code": chain_resolution.candidate.plan,
                    "currency_code": chain_resolution.candidate.currency,
                    "amount_units": chain_resolution.candidate.amount,
                },
            )
            if cancellation is not None and (
                cancellation.envelope.domain is not ExternalOperationDomain.PAYMENT
                or cancellation.envelope.user_id != request.user_id
                or cancellation.envelope.provider != _PROVIDER
                or cancellation.envelope.operation_type != _CANCEL_OPERATION_TYPE
                or cancellation.envelope.fingerprint_schema_version != 1
                or cancellation.envelope.fingerprint != expected_cancellation_fingerprint
                or cancellation.envelope.workflow_id != workflow_id
                or cancellation.envelope.canonical_identity not in cancellation_aliases
                or cancellation.status is not ExternalOperationStatus.SUCCEEDED
            ):
                return RefundResultStatus.NEEDS_REVIEW, None

        existing = _find_existing(uow, aliases)
        expected_fingerprint = _fingerprint(snapshot)
        if existing is not None:
            if (
                existing.envelope.domain is not ExternalOperationDomain.PAYMENT
                or existing.envelope.user_id != request.user_id
                or existing.envelope.provider != _PROVIDER
                or existing.envelope.operation_type != _OPERATION_TYPE
                or existing.envelope.fingerprint_schema_version != 1
                or existing.envelope.fingerprint != expected_fingerprint
                or existing.envelope.workflow_id != workflow_id
            ):
                raise ExternalOperationIdentityConflict(
                    "existing refund operation does not match the exact payment and workflow"
                )
            if snapshot.status != "refund_pending":
                return RefundResultStatus.NEEDS_REVIEW, None
            if existing.status is ExternalOperationStatus.SUCCEEDED:
                return RefundResultStatus.NEEDS_REVIEW, None
            if existing.status is ExternalOperationStatus.NEEDS_REVIEW:
                return RefundResultStatus.NEEDS_REVIEW, None
            if existing.status is ExternalOperationStatus.UNKNOWN:
                return RefundResultStatus.UNKNOWN, None
            if existing.status in {
                ExternalOperationStatus.RUNNING,
                ExternalOperationStatus.CLAIMED,
            }:
                return RefundResultStatus.IN_PROGRESS, None
            if existing.status is ExternalOperationStatus.CANCELLED:
                return RefundResultStatus.NEEDS_REVIEW, None
            if existing.status is not ExternalOperationStatus.PREPARED:
                return RefundResultStatus.NEEDS_REVIEW, None
            record = existing
        else:
            if snapshot.status != "paid":
                # Legacy refund_pending rows have no trustworthy operation proof.
                return RefundResultStatus.NEEDS_REVIEW, None
            now = _now()
            identity = keyring.active_payment_identity(
                user_id=request.user_id,
                provider=_PROVIDER,
                operation_type=_OPERATION_TYPE,
                reference_kind=_REFERENCE_KIND,
                provider_reference=request.charge_id,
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
            if not uow.refund.mark_refund_pending(snapshot=snapshot, now=now):
                raise RuntimeError("payment refund reservation lost its paid-state compare-and-swap")
            snapshot = uow.refund.get_payment_for_refund(
                user_id=request.user_id, charge_id=request.charge_id
            )
            if snapshot is None or snapshot.status != "refund_pending":
                raise RuntimeError("refund reservation could not be re-read inside its UoW")

        coordinator = _coordinator(uow)
        _claimed, lease = coordinator.claim_in(
            uow.external_operations,
            record.envelope.operation_id,
            owner_id="telegram-star-payment-refund",
            actor_ref_hash=actor_hash,
        )
        coordinator.mark_running_in(
            uow.external_operations,
            record.envelope.operation_id,
            lease_token=lease.lease_token,
            fencing_version=lease.fencing_version,
            actor_ref_hash=actor_hash,
        )
        return RefundResultStatus.IN_PROGRESS, _Reservation(
            snapshot=snapshot,
            operation_id=record.envelope.operation_id,
            lease_token=lease.lease_token,
            fencing_version=lease.fencing_version,
        )


def _finish_unknown(
    request: RefundRequest,
    keyring: PaymentHMACKeyring,
    reservation: _Reservation,
) -> None:
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().payment_refund_unit_of_work() as uow:
        _lock_user(uow, request.user_id, require_dispatch_allowed=False)
        _coordinator(uow).finish_in(
            uow.external_operations,
            reservation.operation_id,
            target=ExternalOperationStatus.UNKNOWN,
            lease_token=reservation.lease_token,
            fencing_version=reservation.fencing_version,
            actor_ref_hash=actor_hash,
        )


def _finalize_success(
    request: RefundRequest,
    keyring: PaymentHMACKeyring,
    reservation: _Reservation,
) -> bool:
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().payment_refund_unit_of_work() as uow:
        _lock_user(uow, request.user_id, require_dispatch_allowed=False)
        current = uow.refund.get_payment_for_refund(
            user_id=request.user_id, charge_id=request.charge_id
        )
        if current is None or (
            current.payload != reservation.snapshot.payload
            or current.plan != reservation.snapshot.plan
            or current.currency != reservation.snapshot.currency
            or current.amount != reservation.snapshot.amount
        ):
            _coordinator(uow).mark_needs_review_in(
                uow.external_operations,
                reservation.operation_id,
                actor_ref_hash=actor_hash,
            )
            return False

        if current.status == "refund_pending":
            finalized = uow.refund.finalize_refund(snapshot=current, now=_now())
        elif current.status == "refunded":
            finalized = uow.refund.reconcile_refunded_payment(snapshot=current, now=_now())
        else:
            finalized = False

        if not finalized:
            _coordinator(uow).mark_needs_review_in(
                uow.external_operations,
                reservation.operation_id,
                actor_ref_hash=actor_hash,
            )
            return False

        _coordinator(uow).finish_in(
            uow.external_operations,
            reservation.operation_id,
            target=ExternalOperationStatus.SUCCEEDED,
            lease_token=reservation.lease_token,
            fencing_version=reservation.fencing_version,
            actor_ref_hash=actor_hash,
        )
        return True


def _mark_needs_review(
    request: RefundRequest,
    keyring: PaymentHMACKeyring,
    reservation: _Reservation,
) -> None:
    actor_hash = _actor_ref_hash(request, keyring)
    with _manager().payment_refund_unit_of_work() as uow:
        _lock_user(uow, request.user_id, require_dispatch_allowed=False)
        current = uow.external_operations.get_operation(reservation.operation_id)
        if current is None or current.status is not ExternalOperationStatus.RUNNING:
            return
        _coordinator(uow).mark_needs_review_in(
            uow.external_operations,
            reservation.operation_id,
            actor_ref_hash=actor_hash,
        )


async def execute_payment_refund(
    request: RefundRequest,
    *,
    telegram_call: TelegramRefundCall,
) -> RefundResult:
    """Reserve and mark RUNNING before one provider call; never blindly retry."""
    if not callable(telegram_call):
        raise TypeError("telegram_call must be callable")
    keyring = load_payment_hmac_keyring()
    status, reservation = _reserve(request, keyring)
    if reservation is None:
        return RefundResult(status)

    try:
        provider_result = await telegram_call(request.user_id, request.charge_id)
    except asyncio.CancelledError:
        _finish_unknown(request, keyring, reservation)
        raise
    except Exception:
        _finish_unknown(request, keyring, reservation)
        return RefundResult(RefundResultStatus.UNKNOWN)

    if provider_result is not True:
        _finish_unknown(request, keyring, reservation)
        return RefundResult(RefundResultStatus.UNKNOWN)

    try:
        finalized = _finalize_success(request, keyring, reservation)
    except Exception:
        try:
            _mark_needs_review(request, keyring, reservation)
        except Exception:
            pass
        return RefundResult(RefundResultStatus.NEEDS_REVIEW)
    return RefundResult(
        RefundResultStatus.SUCCEEDED if finalized else RefundResultStatus.NEEDS_REVIEW
    )


def reconcile_confirmed_payment_refund(
    request: RefundRequest,
    *,
    transaction_id: str,
    receiver_user_id: int,
    pages_fetched: int,
    query_complete: bool,
) -> RefundResult:
    """Reconcile a nonterminal refund only from exact positive Telegram evidence."""
    if transaction_id != request.charge_id or receiver_user_id != request.user_id:
        return RefundResult(RefundResultStatus.NEEDS_REVIEW)
    if type(pages_fetched) is not int or pages_fetched < 1 or query_complete is not True:
        return RefundResult(RefundResultStatus.NEEDS_REVIEW)

    keyring = load_payment_hmac_keyring()
    actor_hash = _actor_ref_hash(request, keyring)
    aliases = _identity_aliases(keyring, request)
    key_version = load_payment_workflow_key_version()

    with _manager().payment_refund_unit_of_work() as uow:
        _lock_user(uow, request.user_id, require_dispatch_allowed=False)
        snapshot = uow.refund.get_payment_for_refund(
            user_id=request.user_id, charge_id=request.charge_id
        )
        if snapshot is None:
            return RefundResult(RefundResultStatus.NOT_FOUND)

        chain_resolution = resolve_refund_chain(
            snapshot=snapshot,
            candidates=uow.refund.list_refund_chain_candidates(snapshot=snapshot),
        )
        if chain_resolution.status is RefundChainResolutionStatus.FOUND:
            assert chain_resolution.candidate is not None
            workflow_id = keyring.workflow_id(
                key_version=key_version,
                purpose="subscription-chain",
                user_id=request.user_id,
                reference=chain_resolution.candidate.initial_charge_id,
            )
        elif chain_resolution.status is RefundChainResolutionStatus.UNMATCHED:
            workflow_id = keyring.workflow_id(
                key_version=key_version,
                purpose="unmatched-refund",
                user_id=request.user_id,
                reference=request.charge_id,
            )
        else:
            return RefundResult(RefundResultStatus.NEEDS_REVIEW)

        operation = _find_existing(uow, aliases)
        if operation is None or (
            operation.envelope.domain is not ExternalOperationDomain.PAYMENT
            or operation.envelope.user_id != request.user_id
            or operation.envelope.provider != _PROVIDER
            or operation.envelope.operation_type != _OPERATION_TYPE
            or operation.envelope.fingerprint_schema_version != 1
            or operation.envelope.fingerprint != _fingerprint(snapshot)
            or operation.envelope.workflow_id != workflow_id
        ):
            return RefundResult(RefundResultStatus.NEEDS_REVIEW)
        if operation.status is ExternalOperationStatus.RUNNING:
            if operation.lease_expires_at is None or operation.lease_expires_at > _now():
                return RefundResult(RefundResultStatus.IN_PROGRESS)
            # A stale RUNNING lease is UNKNOWN, never safe to retry. Exact positive
            # Telegram history below can then reconcile the already-issued refund.
            operation = _coordinator(uow).expire_running_in(
                uow.external_operations,
                operation.envelope.operation_id,
                actor_ref_hash=actor_hash,
            )

        if operation.status not in {
            ExternalOperationStatus.UNKNOWN,
            ExternalOperationStatus.NEEDS_REVIEW,
        }:
            if operation.status is ExternalOperationStatus.CLAIMED:
                return RefundResult(RefundResultStatus.IN_PROGRESS)
            if operation.status is ExternalOperationStatus.SUCCEEDED and snapshot.status == "refunded":
                if not uow.refund.reconcile_refunded_payment(snapshot=snapshot, now=_now()):
                    return RefundResult(RefundResultStatus.NEEDS_REVIEW)
                return RefundResult(RefundResultStatus.ALREADY_REFUNDED)
            return RefundResult(RefundResultStatus.NEEDS_REVIEW)

        if snapshot.status == "refund_pending":
            finalized = uow.refund.finalize_refund(snapshot=snapshot, now=_now())
        elif snapshot.status == "refunded":
            finalized = uow.refund.reconcile_refunded_payment(snapshot=snapshot, now=_now())
        else:
            finalized = False
        if not finalized:
            _coordinator(uow).mark_needs_review_in(
                uow.external_operations,
                operation.envelope.operation_id,
                actor_ref_hash=actor_hash,
            )
            return RefundResult(RefundResultStatus.NEEDS_REVIEW)

        evidence_ref_hash = hmac.new(
            keyring.active_key,
            b"antibednost:telegram-refund-evidence:v1:"
            + transaction_id.encode("utf-8")
            + b":"
            + str(receiver_user_id).encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        query_scope_hash = hmac.new(
            keyring.active_key,
            b"antibednost:telegram-refund-query:v1:"
            + str(request.user_id).encode("ascii")
            + b":"
            + request.charge_id.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        evidence = _issue_verified_external_operation_evidence(
            operation_id=operation.envelope.operation_id,
            provider=_PROVIDER,
            external_reference_hash=operation.envelope.external_reference_hash,
            outcome=ExternalOperationEvidenceOutcome.EFFECT_CONFIRMED,
            evidence_ref_hash=evidence_ref_hash,
            query_scope_hash=query_scope_hash,
            pages_fetched=pages_fetched,
            observed_at=_now(),
            query_complete=True,
        )
        _coordinator(uow).reconcile_in(
            uow.external_operations,
            operation.envelope.operation_id,
            evidence=evidence,
            actor_ref_hash=actor_hash,
        )
        return RefundResult(RefundResultStatus.SUCCEEDED)
