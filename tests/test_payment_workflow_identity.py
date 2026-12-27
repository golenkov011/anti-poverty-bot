import pytest

from payment_hmac_keyring import (
    PaymentHMACKeyring,
    load_payment_workflow_key_version,
)


def _keyring(active="v2"):
    return PaymentHMACKeyring(
        active_version=active,
        keys=(("v1", b"a" * 32), ("v2", b"b" * 32)),
    )


def test_subscription_workflow_identity_is_stable_across_active_key_rotation():
    first = _keyring(active="v1").workflow_id(
        key_version="v1", purpose="subscription-chain",
        user_id=42, reference="initial-charge",
    )
    rotated = _keyring(active="v2").workflow_id(
        key_version="v1", purpose="subscription-chain",
        user_id=42, reference="initial-charge",
    )
    assert first == rotated


def test_workflow_identity_is_domain_separated_by_purpose_and_user():
    keyring = _keyring()
    chain = keyring.workflow_id(
        key_version="v1", purpose="subscription-chain",
        user_id=42, reference="same-reference",
    )
    unmatched = keyring.workflow_id(
        key_version="v1", purpose="unmatched-refund",
        user_id=42, reference="same-reference",
    )
    other_user = keyring.workflow_id(
        key_version="v1", purpose="subscription-chain",
        user_id=43, reference="same-reference",
    )
    assert chain != unmatched
    assert chain != other_user


def test_workflow_identity_fails_closed_when_pinned_key_is_not_retained():
    with pytest.raises(ValueError, match="not retained"):
        _keyring().workflow_id(
            key_version="v0", purpose="subscription-chain",
            user_id=42, reference="initial-charge",
        )


def test_workflow_key_version_requires_explicit_configuration():
    with pytest.raises(ValueError, match="PAYMENT_WORKFLOW_KEY_VERSION"):
        load_payment_workflow_key_version({})
    assert load_payment_workflow_key_version(
        {"PAYMENT_WORKFLOW_KEY_VERSION": "v1"}
    ) == "v1"
