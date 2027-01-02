from datetime import datetime, timezone
from uuid import UUID

import pytest

from ai_external_operation import (
    AI_EXTERNAL_OPERATION_PROVIDER,
    AI_EXTERNAL_OPERATION_TYPE,
    prepare_ai_external_operation,
)
from ai_request_identity import AIRequestHMACKeyring
from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationStatus,
)


NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
KEY_A = b"a" * 32
KEY_B = b"b" * 32


def _keyring():
    return AIRequestHMACKeyring(
        active_version="V2",
        keys=(("V1", KEY_A), ("V2", KEY_B)),
    )


def test_prepare_ai_operation_uses_one_alias_per_retained_key_version():
    prepared = prepare_ai_external_operation(
        keyring=_keyring(),
        user_id=101,
        chat_id=101,
        message_id=9001,
        ai_provider="yandexgpt",
        model_route="pro-5.1",
        now=NOW,
    )

    assert prepared.record.status is ExternalOperationStatus.PREPARED
    assert prepared.record.attempt_count == 0
    assert prepared.record.fencing_version == 0
    assert prepared.record.envelope.domain is ExternalOperationDomain.AI
    assert prepared.record.envelope.operation_type == AI_EXTERNAL_OPERATION_TYPE
    assert prepared.record.envelope.provider == AI_EXTERNAL_OPERATION_PROVIDER
    assert prepared.record.envelope.user_id == 101
    assert prepared.record.envelope.generation_id is None
    assert prepared.record.envelope.external_reference_hash is None
    assert len(prepared.aliases) == 2
    assert {alias.reference_key_version for alias in prepared.aliases} == {"V1", "V2"}
    assert all(alias.domain is ExternalOperationDomain.AI for alias in prepared.aliases)
    assert all(alias.provider == AI_EXTERNAL_OPERATION_PROVIDER for alias in prepared.aliases)


def test_same_message_produces_same_aliases_but_distinct_candidate_operation_ids():
    first = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=-200, message_id=9001,
        ai_provider="yandexgpt", model_route="pro-5.1", now=NOW,
    )
    second = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=-200, message_id=9001,
        ai_provider="yandexgpt", model_route="pro-5.1", now=NOW,
    )

    assert first.aliases == second.aliases
    assert first.record.envelope.operation_id != second.record.envelope.operation_id
    assert first.record.envelope.fingerprint == second.record.envelope.fingerprint


def test_new_message_id_produces_new_alias():
    first = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=101, message_id=9001,
        ai_provider="yandexgpt", model_route="pro-5.1", now=NOW,
    )
    second = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=101, message_id=9002,
        ai_provider="yandexgpt", model_route="pro-5.1", now=NOW,
    )

    assert first.aliases != second.aliases


def test_ai_route_change_changes_fingerprint_without_persisting_prompt_data():
    first = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=101, message_id=9001,
        ai_provider="yandexgpt", model_route="pro-5.1", now=NOW,
    )
    second = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=101, message_id=9001,
        ai_provider="yandexgpt", model_route="lite-5.1", now=NOW,
    )

    assert first.aliases == second.aliases
    assert first.record.envelope.fingerprint != second.record.envelope.fingerprint


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("user_id", 0),
        ("chat_id", 0),
        ("message_id", 0),
        ("ai_provider", "provider with spaces"),
        ("model_route", "../unsafe"),
    ],
)
def test_prepare_ai_operation_rejects_invalid_identity_or_route(field, value):
    values = {
        "keyring": _keyring(),
        "user_id": 101,
        "chat_id": 101,
        "message_id": 9001,
        "ai_provider": "yandexgpt",
        "model_route": "pro-5.1",
        "now": NOW,
    }
    values[field] = value

    with pytest.raises((TypeError, ValueError)):
        prepare_ai_external_operation(**values)


def test_ai_operation_envelope_can_be_anonymized_without_losing_operation_identity():
    prepared = prepare_ai_external_operation(
        keyring=_keyring(), user_id=101, chat_id=101, message_id=9001,
        ai_provider="yandexgpt", model_route="pro-5.1", now=NOW,
    )
    envelope = prepared.record.envelope
    anonymized = ExternalOperationEnvelope(
        operation_id=envelope.operation_id,
        domain=envelope.domain,
        operation_type=envelope.operation_type,
        provider=envelope.provider,
        fingerprint=envelope.fingerprint,
        created_at=envelope.created_at,
        user_id=None,
        generation_id=None,
        fingerprint_schema_version=envelope.fingerprint_schema_version,
    )

    assert anonymized.user_id is None
    assert anonymized.operation_id == envelope.operation_id
    assert anonymized.fingerprint == envelope.fingerprint
