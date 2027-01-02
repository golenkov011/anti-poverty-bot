"""Provider-evidence precedence and fail-closed matching for payment recovery."""
from external_operation import build_external_reference_digest
from payment_recovery_provider_evidence import resolve_payment_recovery_provider_evidence


USER_ID = 731
BOT_IDENTITY = "test-bot"
PAYLOAD = "ab:premium:731:wp-b43-test"
KEY_VERSION = "V1"
KEY = bytes.fromhex("11" * 32)


def _receipt(*, state="active", status="received", bot=BOT_IDENTITY, user=USER_ID,
             update_id=41, algorithm="hmac-sha256-v1", key_version=KEY_VERSION,
             chain=None, payload=PAYLOAD, sequence_epoch="auto"):
    digest = build_external_reference_digest(
        key=KEY, key_version=KEY_VERSION, provider="telegram",
        reference_kind="telegram_subscription_invoice_payload",
        provider_reference=payload,
    ).value
    return {
        "bot_identity": bot, "update_id": update_id, "user_id": user,
        "payload_digest": digest, "digest_algorithm_version": algorithm,
        "digest_key_version": key_version, "state": state,
        "status": status, "chain_initial_charge_id": chain,
        "sequence_epoch": (
            (1 if status == "processed" else None)
            if sequence_epoch == "auto" else sequence_epoch
        ),
    }


def _resolve(rows, **kwargs):
    return resolve_payment_recovery_provider_evidence(
        rows, user_id=USER_ID, bot_identity=BOT_IDENTITY,
        invoice_payload=PAYLOAD, keys=((KEY_VERSION, KEY),), **kwargs,
    )


def test_exact_active_receipt_takes_precedence_over_manual_disabled_value():
    result = _resolve([_receipt(state="active")])
    assert result.source == "provider_receipt"
    assert result.auto_renew is True
    assert result.update_id == 41


def test_exact_canceled_receipt_is_provider_disabled_not_operator_enabled():
    result = _resolve([_receipt(state="canceled")])
    assert result.source == "provider_receipt"
    assert result.auto_renew is False


def test_no_exact_receipt_allows_operator_attestation_fallback():
    result = _resolve([_receipt(payload="another-invoice")])
    assert result.source == "operator_attestation"
    assert result.ambiguous is False


def test_wrong_bot_receipt_is_not_used():
    result = _resolve([_receipt(bot="other-bot")])
    assert result.source == "operator_attestation"


def test_wrong_user_receipt_is_not_used():
    result = _resolve([_receipt(user=USER_ID + 1)])
    assert result.source == "operator_attestation"


def test_needs_review_receipt_blocks_manual_fallback():
    result = _resolve([_receipt(status="needs_review")])
    assert result.ambiguous is True


def test_conflicting_update_identity_blocks_manual_fallback():
    result = _resolve(
        [_receipt()], conflict_identities=frozenset({(BOT_IDENTITY, 41)})
    )
    assert result.ambiguous is True


def test_unsupported_digest_algorithm_blocks_manual_fallback():
    result = _resolve([_receipt(algorithm="hmac-sha512-v9")])
    assert result.ambiguous is True


def test_missing_hmac_key_version_blocks_manual_fallback():
    result = _resolve([_receipt(key_version="RETIRED")])
    assert result.ambiguous is True


def test_first_payment_receipt_can_match_without_existing_chain():
    result = _resolve([_receipt(chain=None)])
    assert result.source == "provider_receipt"


def test_renewal_receipt_with_exact_chain_identity_is_accepted():
    result = _resolve(
        [_receipt(chain="initial-charge")],
        chain_initial_charge_id="initial-charge",
    )
    assert result.source == "provider_receipt"


def test_renewal_receipt_with_conflicting_chain_identity_is_ambiguous():
    result = _resolve(
        [_receipt(chain="other-initial-charge")],
        chain_initial_charge_id="initial-charge",
    )
    assert result.ambiguous is True


def test_failed_provider_state_cannot_be_coerced_to_boolean():
    result = _resolve([_receipt(state="failed")])
    assert result.ambiguous is True


def test_multiple_exact_receipts_require_manual_review():
    result = _resolve([_receipt(update_id=41), _receipt(update_id=42)])
    assert result.ambiguous is True


def test_empty_receipt_set_allows_attestation_without_configured_keys():
    result = resolve_payment_recovery_provider_evidence(
        [], user_id=USER_ID, bot_identity=BOT_IDENTITY,
        invoice_payload=PAYLOAD, keys=(),
    )
    assert result.source == "operator_attestation"
    assert result.ambiguous is False


def test_processed_receipt_history_uses_latest_t2_ordering():
    older = _receipt(state="canceled", status="processed", update_id=40, chain="initial-charge")
    newer = _receipt(state="active", status="processed", update_id=41, chain="initial-charge")
    older["received_at"] = "2026-12-30T10:00:00+00:00"
    newer["received_at"] = "2026-12-30T10:01:00+00:00"
    result = _resolve(
        [older, newer], chain_initial_charge_id="initial-charge"
    )
    assert result.source == "provider_receipt"
    assert result.auto_renew is True
    assert result.update_id == 41


def test_pending_receipt_must_follow_processed_update_sequence():
    previous = _receipt(state="active", status="processed", update_id=50, chain="initial-charge")
    pending = _receipt(state="canceled", status="received", update_id=49, chain="initial-charge")
    previous["received_at"] = "2026-12-30T10:00:00+00:00"
    pending["received_at"] = "2026-12-30T10:01:00+00:00"
    result = _resolve(
        [previous, pending], chain_initial_charge_id="initial-charge"
    )
    assert result.ambiguous is True


def test_receipt_scan_truncation_blocks_manual_fallback():
    result = resolve_payment_recovery_provider_evidence(
        [], user_id=USER_ID, bot_identity=BOT_IDENTITY,
        invoice_payload=PAYLOAD, keys=(), truncated=True,
    )
    assert result.ambiguous is True

def test_pending_renewal_receipt_without_exact_chain_identity_is_ambiguous():
    result = _resolve(
        [_receipt(state="active", status="received", chain=None)],
        chain_initial_charge_id="initial-charge",
        require_chain_identity=True,
    )
    assert result.ambiguous is True
    assert result.source == "ambiguous"


def test_pending_renewal_receipt_with_exact_chain_identity_is_accepted():
    result = _resolve(
        [_receipt(state="active", status="received", chain="initial-charge")],
        chain_initial_charge_id="initial-charge",
        require_chain_identity=True,
    )
    assert result.source == "provider_receipt"
    assert result.auto_renew is True


def test_processed_renewal_receipt_with_other_chain_identity_is_ambiguous():
    result = _resolve(
        [_receipt(state="active", status="processed", chain="other-chain")],
        chain_initial_charge_id="initial-charge",
        require_chain_identity=True,
    )
    assert result.ambiguous is True


def test_first_payment_pending_receipt_does_not_require_preexisting_chain_identity():
    result = _resolve(
        [_receipt(state="active", status="received", chain=None)],
        chain_initial_charge_id="first-charge",
        require_chain_identity=False,
    )
    assert result.source == "provider_receipt"


def test_new_epoch_pending_receipt_is_ambiguous_when_another_chain_receipt_is_pending():
    previous = _receipt(state="canceled", status="processed", update_id=50,
                        chain="initial-charge", payload="previous-invoice")
    pending_exact = _receipt(state="active", status="received", update_id=70,
                             chain="initial-charge", payload=PAYLOAD)
    pending_other = _receipt(state="canceled", status="received", update_id=71,
                             chain="initial-charge", payload="another-renewal-invoice")
    previous["received_at"] = "2026-12-01T10:00:00+00:00"
    pending_exact["received_at"] = "2026-12-10T10:00:00+00:00"
    pending_other["received_at"] = "2026-12-10T10:01:00+00:00"

    result = _resolve([previous, pending_exact, pending_other],
                      chain_initial_charge_id="initial-charge",
                      require_chain_identity=True)

    assert result.ambiguous is True
    assert result.source == "ambiguous"


def test_recovery_rejects_exact_processed_receipt_older_than_latest_chain_receipt():
    exact_old = _receipt(state="active", status="processed", update_id=50,
                         chain="initial-charge", payload=PAYLOAD)
    latest_other = _receipt(state="canceled", status="processed", update_id=51,
                            chain="initial-charge", payload="another-renewal-invoice")
    exact_old["received_at"] = "2026-12-30T10:00:00+00:00"
    latest_other["received_at"] = "2026-12-30T10:01:00+00:00"

    result = _resolve([exact_old, latest_other],
                      chain_initial_charge_id="initial-charge",
                      require_chain_identity=True)

    assert result.ambiguous is True
    assert result.source == "ambiguous"



def test_processed_chain_receipts_must_have_valid_sequence_epochs():
    previous = _receipt(state="canceled", status="processed", update_id=50,
                        chain="initial-charge", sequence_epoch=1)
    latest = _receipt(state="active", status="processed", update_id=70,
                      chain="initial-charge", sequence_epoch=None)
    previous["received_at"] = "2026-12-01T10:00:00+00:00"
    latest["received_at"] = "2026-12-10T10:00:00+00:00"

    result = _resolve([previous, latest],
                      chain_initial_charge_id="initial-charge",
                      require_chain_identity=True)

    assert result.ambiguous is True
    assert result.source == "ambiguous"


def test_processed_chain_epoch_advances_after_seven_day_gap():
    previous = _receipt(state="canceled", status="processed", update_id=50,
                        chain="initial-charge", sequence_epoch=1)
    latest = _receipt(state="active", status="processed", update_id=70,
                      chain="initial-charge", sequence_epoch=2)
    previous["received_at"] = "2026-12-01T10:00:00+00:00"
    latest["received_at"] = "2026-12-10T10:00:00+00:00"

    result = _resolve([previous, latest],
                      chain_initial_charge_id="initial-charge",
                      require_chain_identity=True)

    assert result.source == "provider_receipt"
    assert result.update_id == 70


def test_processed_chain_epoch_cannot_advance_without_seven_day_gap():
    previous = _receipt(state="canceled", status="processed", update_id=50,
                        chain="initial-charge", sequence_epoch=1)
    latest = _receipt(state="active", status="processed", update_id=70,
                      chain="initial-charge", sequence_epoch=2)
    previous["received_at"] = "2026-12-10T10:00:00+00:00"
    latest["received_at"] = "2026-12-10T10:01:00+00:00"

    result = _resolve([previous, latest],
                      chain_initial_charge_id="initial-charge",
                      require_chain_identity=True)

    assert result.ambiguous is True
    assert result.source == "ambiguous"



def test_manual_attestation_is_blocked_by_unresolved_receipt_in_same_chain():
    pending_other = _receipt(state="canceled", status="received", update_id=71,
                             chain="initial-charge", payload="another-renewal-invoice")
    pending_other["received_at"] = "2026-12-30T10:01:00+00:00"

    result = _resolve([pending_other],
                      chain_initial_charge_id="initial-charge",
                      require_chain_identity=True)

    assert result.ambiguous is True
    assert result.source == "ambiguous"
