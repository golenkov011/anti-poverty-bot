import pytest

from ai_request_identity import (
    AIRequestIdentityAlias,
    build_ai_request_identity_aliases,
)


def test_same_telegram_message_produces_same_versioned_hmac_alias():
    keys = (("k1", b"a" * 32), ("k2", b"b" * 32))

    first = build_ai_request_identity_aliases(
        keys=keys, user_id=7, chat_id=7, message_id=101
    )
    retry = build_ai_request_identity_aliases(
        keys=keys, user_id=7, chat_id=7, message_id=101
    )

    assert first == retry
    assert tuple(alias.key_version for alias in first) == ("k1", "k2")
    assert all(isinstance(alias, AIRequestIdentityAlias) for alias in first)
    assert all(len(alias.digest) == 64 for alias in first)


def test_different_telegram_message_id_produces_different_alias():
    keys = (("k1", b"a" * 32),)

    first = build_ai_request_identity_aliases(
        keys=keys, user_id=7, chat_id=7, message_id=101
    )
    second = build_ai_request_identity_aliases(
        keys=keys, user_id=7, chat_id=7, message_id=102
    )

    assert first[0].digest != second[0].digest


def test_identity_is_scoped_to_user_and_chat():
    keys = (("k1", b"a" * 32),)

    original = build_ai_request_identity_aliases(
        keys=keys, user_id=7, chat_id=7, message_id=101
    )
    other_user = build_ai_request_identity_aliases(
        keys=keys, user_id=8, chat_id=7, message_id=101
    )
    other_chat = build_ai_request_identity_aliases(
        keys=keys, user_id=7, chat_id=-100123, message_id=101
    )

    assert original[0].digest != other_user[0].digest
    assert original[0].digest != other_chat[0].digest


@pytest.mark.parametrize(
    "kwargs",
    [
        {"user_id": 0, "chat_id": 7, "message_id": 101},
        {"user_id": 7, "chat_id": 0, "message_id": 101},
        {"user_id": 7, "chat_id": 7, "message_id": 0},
        {"user_id": True, "chat_id": 7, "message_id": 101},
    ],
)
def test_invalid_telegram_identity_is_rejected(kwargs):
    with pytest.raises((TypeError, ValueError)):
        build_ai_request_identity_aliases(
            keys=(("k1", b"a" * 32),), **kwargs
        )


def test_hmac_key_must_be_at_least_32_bytes():
    with pytest.raises(ValueError, match="32 bytes"):
        build_ai_request_identity_aliases(
            keys=(("k1", b"short"),), user_id=7, chat_id=7, message_id=101
        )


def test_key_versions_must_be_unique_and_canonical():
    with pytest.raises(ValueError, match="unique"):
        build_ai_request_identity_aliases(
            keys=(("k1", b"a" * 32), ("k1", b"b" * 32)),
            user_id=7, chat_id=7, message_id=101,
        )
    with pytest.raises(ValueError, match="version"):
        build_ai_request_identity_aliases(
            keys=(("bad version", b"a" * 32),),
            user_id=7, chat_id=7, message_id=101,
        )


def test_identity_alias_does_not_expose_raw_telegram_identifiers():
    alias = build_ai_request_identity_aliases(
        keys=(("k1", b"a" * 32),), user_id=7, chat_id=7, message_id=101
    )[0]

    assert set(alias.__dataclass_fields__) == {"digest", "key_version", "algorithm_version"}
    assert alias.algorithm_version == "hmac-sha256-v1"
