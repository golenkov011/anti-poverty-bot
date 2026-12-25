"""Durable Telegram subscription-update receipt and fenced local application.

T1 persists only a versioned HMAC reference. T2 resolves that reference against
legacy chain payloads in memory, then applies a narrow auto-renew transition.
No Telegram API calls, DDL, migrations, or background work belong here.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

from external_operation import build_external_reference_digest
from payment_hmac_keyring import load_payment_hmac_keyring
from sqlite_payment_capabilities import create_sqlite_transaction_manager
from storage import _backend


_PROVIDER = "telegram"
_REFERENCE_KIND = "telegram_subscription_invoice_payload"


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
            bot_identity=bot_identity, update_id=update_id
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
                bot_identity=bot_identity, update_id=update_id,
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
                update_id=update_id,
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
                    bot_identity=bot_identity, update_id=update_id,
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
                    bot_identity=bot_identity, update_id=update_id,
                    reason="An earlier receipt for this subscription chain is still pending",
                    chain_initial_charge_id=chain.initial_charge_id, now=now,
                )
                return "needs_review"

        if fence.dispatch_blocked and receipt.state != "canceled":
            capability.mark_update_review(
                bot_identity=bot_identity,
                update_id=update_id,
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
