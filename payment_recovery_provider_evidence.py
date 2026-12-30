"""Resolve exact Telegram subscription receipts for fenced payment recovery.

The caller supplies rows read inside the existing PAYMENT_RECOVERY UoW.
No payload is persisted or logged by this module.
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Iterable, Mapping

from external_operation import build_external_reference_digest


_PROVIDER = "telegram"
_REFERENCE_KIND = "telegram_subscription_invoice_payload"
_SUPPORTED_DIGEST = "hmac-sha256-v1"


@dataclass(frozen=True, slots=True)
class PaymentRecoveryProviderEvidence:
    source: str
    auto_renew: bool | None = None
    bot_identity: str | None = None
    update_id: int | None = None
    ambiguous: bool = False
    reason: str | None = None


def resolve_payment_recovery_provider_evidence(
    rows: Iterable[Mapping[str, object]],
    *,
    user_id: int,
    bot_identity: str,
    invoice_payload: str,
    keys: tuple[tuple[str, bytes], ...],
    conflict_identities: frozenset[tuple[str, int]] = frozenset(),
    chain_initial_charge_id: str | None = None,
) -> PaymentRecoveryProviderEvidence:
    """Return one exact receipt, an explicit manual fallback, or ambiguity.

    Unsupported digest metadata for this user's bot receipts blocks fallback:
    without the pinned key, the service cannot prove that a receipt is unrelated.
    """
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be positive")
    if not isinstance(bot_identity, str) or not bot_identity or len(bot_identity) > 80:
        raise ValueError("bot_identity must be a bounded non-empty string")
    if not isinstance(invoice_payload, str) or not invoice_payload:
        raise ValueError("invoice_payload must be non-empty")

    retained_keys = dict(keys)
    matches: list[PaymentRecoveryProviderEvidence] = []
    for row in rows:
        row_bot = row.get("bot_identity")
        row_user = row.get("user_id")
        if row_bot != bot_identity or row_user != user_id:
            continue

        algorithm = row.get("digest_algorithm_version")
        key_version = row.get("digest_key_version")
        key = retained_keys.get(key_version) if isinstance(key_version, str) else None
        if algorithm != _SUPPORTED_DIGEST or key is None:
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="unsupported_or_unavailable_receipt_digest_key",
            )

        expected = build_external_reference_digest(
            key=key,
            key_version=key_version,
            provider=_PROVIDER,
            reference_kind=_REFERENCE_KIND,
            provider_reference=invoice_payload,
        ).value
        stored = row.get("payload_digest")
        if not isinstance(stored, str) or not hmac.compare_digest(stored, expected):
            continue

        update_id = row.get("update_id")
        if type(update_id) is not int or update_id < 0:
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="invalid_provider_update_identity",
            )
        if (bot_identity, update_id) in conflict_identities:
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="conflicting_provider_update_identity",
            )
        status = row.get("status")
        if status == "needs_review":
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="provider_receipt_requires_review",
            )
        if status not in {"received", "processed"}:
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="unsupported_provider_receipt_status",
            )
        state = row.get("state")
        if state not in {"active", "canceled"}:
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="provider_state_does_not_map_to_auto_renew",
            )
        receipt_chain = row.get("chain_initial_charge_id")
        if (
            chain_initial_charge_id is not None
            and receipt_chain is not None
            and receipt_chain != chain_initial_charge_id
        ):
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="provider_receipt_chain_identity_conflict",
            )
        matches.append(PaymentRecoveryProviderEvidence(
            source="provider_receipt",
            auto_renew=(state == "active"),
            bot_identity=bot_identity,
            update_id=update_id,
        ))

    if len(matches) > 1:
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="multiple_exact_provider_receipts",
        )
    if matches:
        return matches[0]
    return PaymentRecoveryProviderEvidence(source="operator_attestation")
