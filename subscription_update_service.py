"""Durable Telegram subscription-update receipt and fenced local application.

T1 persists only a versioned HMAC reference. T2 resolves that reference against
legacy chain payloads in memory, then applies a narrow auto-renew transition.
No Telegram API calls, DDL, migrations, or background work belong here.
"""
from __future__ import annotations

import os
import sqlite3
import hashlib
from datetime import datetime, timedelta, timezone

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationIdentityConflict,
    ExternalOperationStatus,
    PaymentFingerprintSchema,
    build_external_reference_digest,
    build_payment_operation_fingerprint,
)
from external_operation_coordinator import ExternalOperationCoordinator
from payment_hmac_keyring import load_payment_hmac_keyring
from sqlite_payment_capabilities import create_sqlite_transaction_manager
from transaction_uow import SubscriptionUpdateRecoveryCandidate
from storage import _backend


_PROVIDER = "telegram"
_REFERENCE_KIND = "telegram_subscription_invoice_payload"
_CANCEL_OPERATION_TYPE = "telegram_subscription_auto_renew_cancel"
_CANCEL_REFERENCE_KIND = "telegram_subscription_chain_cancel"
_CANCEL_FINGERPRINT_SCHEMA = PaymentFingerprintSchema(
    operation_type=_CANCEL_OPERATION_TYPE,
    version=1,
    allowed_fields=frozenset({"plan_code", "currency_code", "amount_units"}),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _connection_factory() -> sqlite3.Connection:
    if _backend() != "sqlite":
        raise RuntimeError("WP-B4.2 currently requires the approved SQLite adapter")
    path = os.getenv("SQLITE_DB_PATH", "users_data.db").strip() or "users_data.db"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _manager():
    return create_sqlite_transaction_manager(_connection_factory)


def _payload_digest(payload: str, *, key: bytes, version: str) -> str:
    return build_external_reference_digest(
        key=key,
        key_version=version,
        provider=_PROVIDER,
        reference_kind=_REFERENCE_KIND,
        provider_reference=payload,
    ).value


def record_subscription_update(
    *, bot_identity: str, update_id: int, user_id: int,
    invoice_payload: str, state: str,
) -> str:
    """T1: persist a receipt independent of AuthorizationFence and entitlements."""
    if not isinstance(invoice_payload, str) or not invoice_payload or len(invoice_payload) > 512:
        raise ValueError("Telegram invoice payload is invalid")
    keyring = load_payment_hmac_keyring()
    with _manager().subscription_update_inbox_unit_of_work() as uow:
        existing = uow.subscription_updates.get_update_receipt(
            bot_identity=bot_identity, update_id=update_id
        )
        version = existing.digest_key_version if existing is not None else keyring.active_version
        key = dict(keyring.keys).get(version)
        if key is None:
            raise RuntimeError("HMAC key version for the existing subscription receipt is unavailable")
        digest = _payload_digest(invoice_payload, key=key, version=version)
        return uow.subscription_updates.record_update(
            bot_identity=bot_identity,
            update_id=update_id,
            user_id=user_id,
            payload_digest=digest,
            digest_algorithm_version="hmac-sha256-v1",
            digest_key_version=version,
            state=state,
            received_at=_now(),
        )


def scan_pending_subscription_update_recovery_candidates(
    *, after_user_id: int | None = None, limit: int = 25,
) -> tuple[SubscriptionUpdateRecoveryCandidate, ...]:
    """Return one oldest pending receipt per user using a read-only bounded scan."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be an integer between 1 and 100")
    if after_user_id is not None and (type(after_user_id) is not int or after_user_id <= 0):
        raise ValueError("after_user_id must be a positive integer or None")
    with _manager().subscription_update_recovery_scan_unit_of_work() as uow:
        return uow.subscription_updates.list_oldest_received_per_user(
            after_user_id=after_user_id,
            limit=limit,
        )


def scan_pending_canceled_subscription_reconciliations(
    *, after: SubscriptionUpdateRecoveryCandidate | None = None, limit: int = 25,
) -> tuple[SubscriptionUpdateRecoveryCandidate, ...]:
    """Read-only composite-key scan of processed canceled receipts awaiting reconciliation."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be an integer between 1 and 100")
    if after is not None and not isinstance(after, SubscriptionUpdateRecoveryCandidate):
        raise ValueError("after must be a subscription update recovery candidate or None")
    with _manager().subscription_update_recovery_scan_unit_of_work() as uow:
        return uow.subscription_updates.list_pending_canceled_reconciliations(
            after=after, limit=limit,
        )


def apply_subscription_update(
    *, bot_identity: str, update_id: int, user_id: int,
) -> str:
    """T2: match one confirmed chain and atomically sync only its auto-renew flag."""
    keyring = load_payment_hmac_keyring()
    now = _now()
    with _manager().subscription_update_application_unit_of_work() as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        capability = uow.subscription_updates
        receipt = capability.get_update_receipt(
            bot_identity=bot_identity, update_id=update_id, user_id=user_id
        )
        if receipt is None or receipt.user_id != user_id:
            raise LookupError("durable subscription update receipt is unavailable")
        if receipt.status == "processed":
            return "already_processed"
        if receipt.status != "received":
            return "needs_review"

        key = dict(keyring.keys).get(receipt.digest_key_version)
        if key is None or receipt.digest_algorithm_version != "hmac-sha256-v1":
            capability.mark_update_review(
                bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                reason="The HMAC key version needed to resolve this receipt is unavailable",
                now=now,
            )
            return "needs_review"

        candidates = capability.list_chain_candidates(user_id=user_id)
        matched = []
        for candidate in candidates:
            candidate_digest = _payload_digest(
                candidate.invoice_payload,
                key=key,
                version=receipt.digest_key_version,
            )
            if candidate_digest == receipt.payload_digest:
                matched.append(candidate)

        if len(matched) != 1:
            capability.mark_update_review(
                bot_identity=bot_identity,
                update_id=update_id, user_id=user_id,
                reason=(
                    "No confirmed active subscription chain matches this invoice reference"
                    if not matched
                    else "Invoice reference ambiguously matches multiple subscription chains"
                ),
                now=now,
            )
            return "needs_review"

        chain = matched[0]
        # An older T1 receipt may have survived a failed T2 transaction without
        # a chain association. Resolve pending receipts against this same legacy
        # chain before advancing its per-chain sequence.
        for pending in capability.list_pending_updates(user_id=user_id):
            if (
                pending.bot_identity == bot_identity
                and pending.update_id == update_id
            ):
                continue
            pending_key = dict(keyring.keys).get(pending.digest_key_version)
            if pending_key is None:
                capability.mark_update_review(
                    bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                    reason="An earlier pending receipt cannot be resolved with retained HMAC keys",
                    chain_initial_charge_id=chain.initial_charge_id, now=now,
                )
                return "needs_review"
            pending_digest = _payload_digest(
                chain.invoice_payload, key=pending_key,
                version=pending.digest_key_version,
            )
            if (
                pending.payload_digest == pending_digest
                and pending.received_at <= receipt.received_at
            ):
                capability.mark_update_review(
                    bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                    reason="An earlier receipt for this subscription chain is still pending",
                    chain_initial_charge_id=chain.initial_charge_id, now=now,
                )
                return "needs_review"

        if fence.dispatch_blocked and receipt.state != "canceled":
            capability.mark_update_review(
                bot_identity=bot_identity,
                update_id=update_id, user_id=user_id,
                reason="Authorization fence blocks this subscription update state",
                chain_initial_charge_id=chain.initial_charge_id,
                now=now,
            )
            return "needs_review"

        return capability.apply_update(
            bot_identity=bot_identity,
            update_id=update_id,
            user_id=user_id,
            chain_initial_charge_id=chain.initial_charge_id,
            state=receipt.state,
            sequence_epoch=1,
            now=now,
            allow_blocked_cancellation=(
                fence.dispatch_blocked and receipt.state == "canceled"
            ),
        )


def reconcile_canceled_subscription_operation(
    *, bot_identity: str, update_id: int, user_id: int,
) -> str:
    """Verify one processed canceled receipt and reconcile only its exact operation.

    This path performs local reads and an ExternalOperation state transition only.
    It never calls Telegram and remains narrowly usable while the AuthorizationFence
    is blocked, because the incoming canceled event is already durably processed.
    """
    if not isinstance(bot_identity, str) or not bot_identity or len(bot_identity) > 80:
        raise ValueError("bot_identity is invalid")
    if type(update_id) is not int or update_id < 0:
        raise ValueError("update_id must be a non-negative integer")
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")

    keyring = load_payment_hmac_keyring()
    now = _now()
    with _manager().subscription_cancellation_unit_of_work() as uow:
        # Fence first, payment lock second. A blocked fence is permitted here
        # only because this function accepts a durable, already-processed
        # canceled receipt and performs no external side effect.
        uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        receipt = uow.subscription_updates.get_update_receipt(
            bot_identity=bot_identity, update_id=update_id, user_id=user_id
        )
        if receipt is None or receipt.user_id != user_id:
            return "receipt_mismatch"
        if receipt.state != "canceled" or receipt.status != "processed":
            return "receipt_not_processed_canceled"
        if receipt.cancellation_reconciliation_status == "completed":
            return "already_reconciled"
        if receipt.cancellation_reconciliation_status == "needs_review":
            return "needs_review"
        if receipt.cancellation_reconciliation_status != "pending":
            return "receipt_not_pending"

        def _finish(outcome: str, marker_status: str, reason_code: str | None = None) -> str:
            uow.subscription_updates.finish_cancellation_reconciliation(
                bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                status=marker_status, reason_code=reason_code,
            )
            return outcome

        if not receipt.chain_initial_charge_id or not receipt.sequence_epoch:
            return _finish("receipt_missing_chain_sequence", "needs_review", "receipt_missing_chain_sequence")

        receipt_key = dict(keyring.keys).get(receipt.digest_key_version)
        if receipt_key is None or receipt.digest_algorithm_version != "hmac-sha256-v1":
            return _finish("receipt_hmac_key_unavailable", "needs_review", "receipt_hmac_key_unavailable")

        candidates = uow.subscription_updates.list_chain_candidates(user_id=user_id)
        matched = []
        for candidate in candidates:
            if candidate.initial_charge_id != receipt.chain_initial_charge_id:
                continue
            digest = _payload_digest(
                candidate.invoice_payload,
                key=receipt_key,
                version=receipt.digest_key_version,
            )
            if digest == receipt.payload_digest:
                matched.append(candidate)
        if len(matched) != 1:
            return _finish("chain_mismatch", "needs_review", "chain_mismatch")

        chain = matched[0]
        # The existing T2 sequence policy must have accepted this receipt.
        # Also refuse reconciliation while an earlier matching receipt remains
        # pending for the same bot and chain.
        for pending in uow.subscription_updates.list_pending_updates(user_id=user_id):
            if pending.bot_identity != bot_identity or pending.update_id == update_id:
                continue
            pending_key = dict(keyring.keys).get(pending.digest_key_version)
            if pending_key is None:
                return _finish("earlier_receipt_key_unavailable", "needs_review", "earlier_receipt_key_unavailable")
            pending_digest = _payload_digest(
                chain.invoice_payload,
                key=pending_key,
                version=pending.digest_key_version,
            )
            if (
                pending.payload_digest == pending_digest
                and pending.received_at <= receipt.received_at
            ):
                return _finish("earlier_receipt_pending", "needs_review", "earlier_receipt_pending")

        snapshot = uow.subscription_cancellation.get_cancellation_snapshot(
            user_id=user_id,
            initial_charge_id=chain.initial_charge_id,
            allow_blocked_after_confirmed_effect=True,
        )
        if (
            snapshot is None
            or snapshot.subscription_auto_renew
            or snapshot.chain_auto_renew != "disabled"
            or snapshot.chain_state != "active"
        ):
            return _finish("local_cancellation_not_confirmed", "needs_review", "local_cancellation_not_confirmed")

        aliases = keyring.payment_identity_aliases(
            user_id=user_id,
            provider=_PROVIDER,
            operation_type=_CANCEL_OPERATION_TYPE,
            reference_kind=_CANCEL_REFERENCE_KIND,
            provider_reference=chain.initial_charge_id,
        )
        operation = None
        matched_alias = None
        for alias in aliases:
            candidate = uow.external_operations.get_operation_by_identity(alias)
            if candidate is None:
                continue
            if operation is not None and operation.envelope.operation_id != candidate.envelope.operation_id:
                return _finish("identity_alias_conflict", "needs_review", "identity_alias_conflict")
            operation = candidate
            matched_alias = alias
        if operation is None or matched_alias is None:
            return _finish("no_matching_cancellation_operation", "needs_review", "no_matching_cancellation_operation")
        expected_fingerprint = build_payment_operation_fingerprint(
            schema=_CANCEL_FINGERPRINT_SCHEMA,
            operation_type=_CANCEL_OPERATION_TYPE,
            user_id=user_id,
            provider=_PROVIDER,
            parameters={
                "plan_code": snapshot.plan,
                "currency_code": snapshot.currency,
                "amount_units": snapshot.amount,
            },
        )
        if (
            operation.envelope.domain is not ExternalOperationDomain.PAYMENT
            or operation.envelope.user_id != user_id
            or operation.envelope.provider != _PROVIDER
            or operation.envelope.operation_type != _CANCEL_OPERATION_TYPE
            or operation.envelope.fingerprint_schema_version != 1
            or operation.envelope.fingerprint != expected_fingerprint
            or operation.envelope.canonical_identity not in aliases
        ):
            return _finish("operation_identity_mismatch", "needs_review", "operation_identity_mismatch")
        if operation.status in {
            ExternalOperationStatus.SUCCEEDED,
            ExternalOperationStatus.NEEDS_REVIEW,
        }:
            _finish("already_reconciled", "completed")
            return "already_reconciled"
        if operation.status not in {
            ExternalOperationStatus.PREPARED,
            ExternalOperationStatus.RUNNING,
            ExternalOperationStatus.UNKNOWN,
            ExternalOperationStatus.NEEDS_REVIEW,
        }:
            return _finish("operation_not_reconcilable", "needs_review", "operation_not_reconcilable")

        # The receipt proves the target subscription state, not that our API
        # cancellation request caused it. Keep the operation out of SUCCEEDED.
        update_ref_hash = hashlib.sha256(
            (
                "telegram-canceled-update:v1|"
                f"{bot_identity}|{update_id}|{user_id}|"
                f"{receipt.payload_digest}|{receipt.digest_key_version}|"
                f"{receipt.sequence_epoch}|{chain.initial_charge_id}"
            ).encode("utf-8")
        ).hexdigest()
        coordinator = ExternalOperationCoordinator(
            uow.external_operations,
            clock=_now,
            lease_policy=lambda _domain, _operation_type: timedelta(minutes=5),
        )
        coordinator.mark_needs_review_in(
            uow.external_operations,
            operation.envelope.operation_id,
            actor_ref_hash=None,
            evidence_ref_hash=update_ref_hash,
        )
        _finish("reconciled", "completed")
        return "reconciled"
