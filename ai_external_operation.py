"""Pure preparation contract for AI requests owned by ExternalOperation.

This module creates only opaque identities and non-sensitive operation metadata.
It performs no database access, provider calls, quota reservation or settlement.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from ai_request_identity import AIRequestHMACKeyring
from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationIdentity,
    ExternalOperationRecord,
    ExternalOperationStatus,
)
from generation_models import GenerationOperationFingerprint


AI_EXTERNAL_OPERATION_TYPE = "ai_message_response"
AI_EXTERNAL_OPERATION_PROVIDER = "telegram"
AI_EXTERNAL_OPERATION_FINGERPRINT_VERSION = 1
_SAFE_ROUTE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}\\Z")


@dataclass(frozen=True, slots=True)
class PreparedAIExternalOperation:
    """Candidate operation plus every retained-key alias for atomic persistence."""

    record: ExternalOperationRecord
    aliases: tuple[ExternalOperationIdentity, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.record, ExternalOperationRecord):
            raise TypeError("record must be an ExternalOperationRecord")
        if not isinstance(self.aliases, tuple) or not self.aliases:
            raise ValueError("AI operation requires at least one identity alias")
        envelope = self.record.envelope
        if envelope.domain is not ExternalOperationDomain.AI:
            raise ValueError("prepared operation must use the AI domain")
        if envelope.operation_type != AI_EXTERNAL_OPERATION_TYPE:
            raise ValueError("prepared operation has an unsupported AI operation type")
        if self.record.status is not ExternalOperationStatus.PREPARED:
            raise ValueError("new AI operation must start PREPARED")
        if self.record.attempt_count != 0 or self.record.fencing_version != 0:
            raise ValueError("new AI operation must start without attempts or fencing")
        for alias in self.aliases:
            if (
                not isinstance(alias, ExternalOperationIdentity)
                or alias.domain is not ExternalOperationDomain.AI
                or alias.user_id != envelope.user_id
                or alias.provider != AI_EXTERNAL_OPERATION_PROVIDER
                or alias.operation_type != AI_EXTERNAL_OPERATION_TYPE
            ):
                raise ValueError("AI identity alias does not match the prepared operation")


def _safe_route(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _SAFE_ROUTE_RE.fullmatch(value):
        raise ValueError(
            f"{field_name} must be a canonical safe identifier of at most 80 characters"
        )
    return value


def prepare_ai_external_operation(
    *,
    keyring: AIRequestHMACKeyring,
    user_id: int,
    chat_id: int,
    message_id: int,
    ai_provider: str,
    model_route: str,
    now: datetime,
    operation_id: UUID | None = None,
) -> PreparedAIExternalOperation:
    """Build a non-sensitive PREPARED operation candidate for one Telegram message.

    Prompt text, financial context, provider response, raw Telegram IDs and key
    material are deliberately excluded from the persisted envelope and fingerprint.
    The Telegram message identity is represented only by retained-key HMAC aliases.
    """
    if not isinstance(keyring, AIRequestHMACKeyring):
        raise TypeError("keyring must be an AIRequestHMACKeyring")
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if type(chat_id) is not int or chat_id == 0:
        raise ValueError("chat_id must be a non-zero integer")
    if type(message_id) is not int or message_id <= 0:
        raise ValueError("message_id must be a positive integer")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    if operation_id is None:
        operation_id = uuid4()
    if not isinstance(operation_id, UUID):
        raise TypeError("operation_id must be a UUID")
    selected_provider = _safe_route(ai_provider, "ai_provider")
    selected_route = _safe_route(model_route, "model_route")

    request_aliases = keyring.request_aliases(
        user_id=user_id,
        chat_id=chat_id,
        message_id=message_id,
    )
    aliases = tuple(
        ExternalOperationIdentity(
            domain=ExternalOperationDomain.AI,
            user_id=user_id,
            provider=AI_EXTERNAL_OPERATION_PROVIDER,
            operation_type=AI_EXTERNAL_OPERATION_TYPE,
            external_reference_hash=alias.digest,
            reference_algorithm_version=alias.algorithm_version,
            reference_key_version=alias.key_version,
        )
        for alias in request_aliases
    )
    fingerprint_payload = {
        "fingerprint_schema_version": AI_EXTERNAL_OPERATION_FINGERPRINT_VERSION,
        "domain": ExternalOperationDomain.AI.value,
        "operation_type": AI_EXTERNAL_OPERATION_TYPE,
        "identity_provider": AI_EXTERNAL_OPERATION_PROVIDER,
        "ai_provider": selected_provider,
        "model_route": selected_route,
    }
    encoded = json.dumps(
        fingerprint_payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    fingerprint = GenerationOperationFingerprint(
        hashlib.sha256(encoded).hexdigest()
    )
    envelope = ExternalOperationEnvelope(
        operation_id=operation_id,
        domain=ExternalOperationDomain.AI,
        operation_type=AI_EXTERNAL_OPERATION_TYPE,
        provider=AI_EXTERNAL_OPERATION_PROVIDER,
        fingerprint=fingerprint,
        created_at=now,
        user_id=user_id,
        generation_id=None,
        external_reference_hash=None,
        reference_algorithm_version=None,
        reference_key_version=None,
        fingerprint_schema_version=AI_EXTERNAL_OPERATION_FINGERPRINT_VERSION,
        workflow_id=None,
    )
    record = ExternalOperationRecord(
        envelope=envelope,
        status=ExternalOperationStatus.PREPARED,
        attempt_count=0,
        fencing_version=0,
        created_at=now,
        updated_at=now,
    )
    return PreparedAIExternalOperation(record=record, aliases=aliases)
