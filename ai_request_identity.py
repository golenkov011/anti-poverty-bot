"""Opaque, versioned idempotency identities for inbound Telegram AI requests.

The alias contains only a keyed digest and key metadata. Raw Telegram identifiers
are used transiently to derive the digest and are never returned or persisted here.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass


_ALGORITHM_VERSION = "hmac-sha256-v1"
_KEY_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\\Z")


@dataclass(frozen=True, slots=True)
class AIRequestIdentityAlias:
    """One retained-key alias for an inbound AI request identity."""

    digest: str
    key_version: str
    algorithm_version: str = _ALGORITHM_VERSION

    def __post_init__(self) -> None:
        if (
            not isinstance(self.digest, str)
            or len(self.digest) != 64
            or any(char not in "0123456789abcdef" for char in self.digest)
        ):
            raise ValueError("AI request identity digest must be lowercase SHA-256 hex")
        if (
            not isinstance(self.key_version, str)
            or not _KEY_VERSION_RE.fullmatch(self.key_version)
        ):
            raise ValueError("AI request identity key version is invalid")
        if self.algorithm_version != _ALGORITHM_VERSION:
            raise ValueError("unsupported AI request identity algorithm version")


def build_ai_request_identity_aliases(
    *,
    keys: tuple[tuple[str, bytes], ...],
    user_id: int,
    chat_id: int,
    message_id: int,
) -> tuple[AIRequestIdentityAlias, ...]:
    """Build aliases for all retained key versions from one Telegram message.

    A new Telegram message is a new logical request even when its text matches.
    The tuple is deliberately limited to stable message metadata; prompt,
    financial context, answer and raw update payload are excluded.
    """
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if type(chat_id) is not int or chat_id == 0:
        raise ValueError("chat_id must be a non-zero integer")
    if type(message_id) is not int or message_id <= 0:
        raise ValueError("message_id must be a positive integer")
    if not isinstance(keys, tuple) or not 1 <= len(keys) <= 16:
        raise ValueError("AI HMAC keyring must contain between 1 and 16 versions")

    versions: set[str] = set()
    aliases: list[AIRequestIdentityAlias] = []
    for version, key in keys:
        if not isinstance(version, str) or not _KEY_VERSION_RE.fullmatch(version):
            raise ValueError("AI HMAC key version is invalid")
        if version in versions:
            raise ValueError("AI HMAC key versions must be unique")
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("each AI HMAC key must contain at least 32 bytes")
        versions.add(version)
        canonical = {
            "algorithm_version": _ALGORITHM_VERSION,
            "purpose": "telegram-ai-request",
            "key_version": version,
            "user_id": user_id,
            "chat_id": chat_id,
            "message_id": message_id,
        }
        encoded = json.dumps(
            canonical, sort_keys=True, separators=(",", ":")
        ).encode("ascii")
        digest = hmac.new(key, encoded, hashlib.sha256).hexdigest()
        aliases.append(AIRequestIdentityAlias(
            digest=digest,
            key_version=version,
        ))
    return tuple(aliases)
