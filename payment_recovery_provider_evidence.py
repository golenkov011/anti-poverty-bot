"""Resolve exact Telegram subscription receipts for fenced payment recovery.

The caller supplies rows read inside the existing PAYMENT_RECOVERY UoW.
No payload is persisted or logged by this module.
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping

from external_operation import build_external_reference_digest


_PROVIDER = "telegram"
_REFERENCE_KIND = "telegram_subscription_invoice_payload"
_SUPPORTED_DIGEST = "hmac-sha256-v1"
_MAX_RECOVERY_RECEIPTS = 1000


def _field(row, name: str):
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return None


def _received_at(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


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
    require_chain_identity: bool = False,
    truncated: bool = False,
) -> PaymentRecoveryProviderEvidence:
    """Return one exact receipt, an explicit manual fallback, or ambiguity.

    The receipt ordering mirrors T2: one pending receipt may follow the latest
    processed receipt only when it is not stale/out of order. Multiple pending
    exact receipts remain ambiguous. Historical processed receipts are ordered
    by received_at/update_id, as in SQLiteSubscriptionUpdateApplicationCapability.
    """
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be positive")
    if not isinstance(bot_identity, str) or not bot_identity or len(bot_identity) > 80:
        raise ValueError("bot_identity must be a bounded non-empty string")
    if not isinstance(invoice_payload, str) or not invoice_payload:
        raise ValueError("invoice_payload must be non-empty")
    if truncated:
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="provider_receipt_scan_exceeded_safe_bound",
        )

    retained_keys = dict(keys)
    matches: list[Mapping[str, object]] = []
    chain_rows: list[Mapping[str, object]] = []
    for row in rows:
        row_bot = _field(row, "bot_identity")
        row_user = _field(row, "user_id")
        if row_bot != bot_identity or row_user != user_id:
            continue

        if (
            chain_initial_charge_id is not None
            and _field(row, "chain_initial_charge_id") == chain_initial_charge_id
        ):
            chain_rows.append(row)

        algorithm = _field(row, "digest_algorithm_version")
        key_version = _field(row, "digest_key_version")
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
        stored = _field(row, "payload_digest")
        if not isinstance(stored, str) or not hmac.compare_digest(stored, expected):
            continue

        update_id = _field(row, "update_id")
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
        status = _field(row, "status")
        if status not in {"received", "processed", "needs_review"}:
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="unsupported_provider_receipt_status",
            )
        receipt_chain = _field(row, "chain_initial_charge_id")
        if status == "processed" and (
            not isinstance(receipt_chain, str) or not receipt_chain
        ):
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="processed_receipt_missing_chain_identity",
            )
        if (
            require_chain_identity
            and (
                not isinstance(chain_initial_charge_id, str)
                or not chain_initial_charge_id
                or receipt_chain != chain_initial_charge_id
            )
        ):
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="provider_receipt_chain_identity_missing_or_conflicting",
            )
        if (
            chain_initial_charge_id is not None
            and receipt_chain is not None
            and receipt_chain != chain_initial_charge_id
        ):
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="provider_receipt_chain_identity_conflict",
            )
        if status == "processed" and chain_initial_charge_id is not None:
            if receipt_chain != chain_initial_charge_id:
                return PaymentRecoveryProviderEvidence(
                    source="ambiguous", ambiguous=True,
                    reason="processed_receipt_missing_chain_identity",
                )
        matches.append(row)

    if any(_field(row, "status") == "needs_review" for row in chain_rows):
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="subscription_chain_has_receipt_requiring_review",
        )

    if not matches:
        if any(_field(row, "status") == "received" for row in chain_rows):
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="subscription_chain_has_unresolved_pending_receipt",
            )
        return PaymentRecoveryProviderEvidence(source="operator_attestation")

    # T2 orders every receipt in a subscription chain, not only receipts whose
    # invoice payload matches the payment being recovered. Otherwise an older
    # exact receipt could override a later event for another renewal invoice.
    chain_processed = [
        row for row in chain_rows if _field(row, "status") == "processed"
    ]
    chain_pending = [
        row for row in chain_rows if _field(row, "status") == "received"
    ]
    latest_chain_processed = None
    if chain_processed:
        ordered_chain_processed = sorted(
            chain_processed,
            key=lambda row: (
                _field(row, "received_at") or "",
                _field(row, "update_id") if type(_field(row, "update_id")) is int else -1,
            ),
        )
        previous_at = None
        previous_epoch = None
        previous_id = None
        for processed_row in ordered_chain_processed:
            current_at = _received_at(_field(processed_row, "received_at"))
            current_epoch = _field(processed_row, "sequence_epoch")
            current_id = _field(processed_row, "update_id")
            if (
                current_at is None or type(current_epoch) is not int or current_epoch <= 0
                or type(current_id) is not int or current_id < 0
            ):
                return PaymentRecoveryProviderEvidence(
                    source="ambiguous", ambiguous=True,
                    reason="processed_chain_sequence_metadata_missing_or_invalid",
                )
            if previous_at is not None:
                elapsed = current_at - previous_at
                expected_epoch = previous_epoch if elapsed < timedelta(days=7) else previous_epoch + 1
                if current_epoch != expected_epoch or (
                    elapsed < timedelta(days=7) and current_id <= previous_id
                ):
                    return PaymentRecoveryProviderEvidence(
                        source="ambiguous", ambiguous=True,
                        reason="processed_chain_sequence_epoch_conflict",
                    )
            previous_at = current_at
            previous_epoch = current_epoch
            previous_id = current_id
        latest_chain_processed = ordered_chain_processed[-1]

    if any(_field(row, "status") == "needs_review" for row in matches):
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="provider_receipt_requires_review",
        )

    pending = [row for row in matches if _field(row, "status") == "received"]
    processed = [row for row in matches if _field(row, "status") == "processed"]
    if len(pending) > 1:
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="multiple_pending_exact_provider_receipts",
        )

    if pending:
        selected = pending[0]
        previous = latest_chain_processed
        if previous is not None:
            previous_at = _received_at(_field(previous, "received_at"))
            selected_at = _received_at(_field(selected, "received_at"))
            previous_id = _field(previous, "update_id")
            selected_id = _field(selected, "update_id")
            if (
                previous_at is None or selected_at is None
                or type(previous_id) is not int or type(selected_id) is not int
            ):
                return PaymentRecoveryProviderEvidence(
                    source="ambiguous", ambiguous=True,
                    reason="provider_receipt_sequence_metadata_missing",
                )
            if _field(selected, "sequence_epoch") is not None:
                return PaymentRecoveryProviderEvidence(
                    source="ambiguous", ambiguous=True,
                    reason="pending_receipt_has_premature_sequence_epoch",
                )
            if selected_at - previous_at < timedelta(days=7):
                if selected_id <= previous_id:
                    return PaymentRecoveryProviderEvidence(
                        source="ambiguous", ambiguous=True,
                        reason="stale_or_out_of_order_provider_receipt",
                    )
            elif any(
                _field(row, "update_id") != _field(selected, "update_id")
                for row in chain_pending
            ):
                return PaymentRecoveryProviderEvidence(
                    source="ambiguous", ambiguous=True,
                    reason="new_sequence_epoch_has_other_pending_chain_receipts",
                )
    else:
        selected = max(
            processed,
            key=lambda row: (
                _field(row, "received_at") or "",
                _field(row, "update_id") or -1,
            ),
        )
        if latest_chain_processed is not None and (
            _field(selected, "update_id") != _field(latest_chain_processed, "update_id")
        ):
            return PaymentRecoveryProviderEvidence(
                source="ambiguous", ambiguous=True,
                reason="exact_receipt_is_not_latest_processed_chain_event",
            )

    state = _field(selected, "state")
    update_id = _field(selected, "update_id")
    if state not in {"active", "canceled"}:
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="provider_state_does_not_map_to_auto_renew",
        )
    if type(update_id) is not int or update_id < 0:
        return PaymentRecoveryProviderEvidence(
            source="ambiguous", ambiguous=True,
            reason="invalid_provider_update_identity",
        )
    return PaymentRecoveryProviderEvidence(
        source="provider_receipt",
        auto_renew=(state == "active"),
        bot_identity=bot_identity,
        update_id=update_id,
    )
