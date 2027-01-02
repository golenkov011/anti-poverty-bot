"""Opaque, versioned idempotency identities for inbound Telegram AI requests.

The alias contains only a keyed digest and key metadata. Raw Telegram identifiers
are used transiently to derive the digest and are never returned or persisted here.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from typing import Mapping


_ALGORITHM_VERSION = "hmac-sha256-v1"
_KEY_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")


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



@dataclass(frozen=True, slots=True)
class AIRequestHMACKeyring:
    """Active and retained AI identity keys; secrets never appear in repr."""

    active_version: str
    keys: tuple[tuple[str, bytes], ...] = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.active_version, str) or not _KEY_VERSION_RE.fullmatch(
            self.active_version
        ):
            raise ValueError("AI active HMAC key version is invalid")
        if not isinstance(self.keys, tuple) or not 1 <= len(self.keys) <= 16:
            raise ValueError("AI HMAC keyring must contain between 1 and 16 versions")
        versions: set[str] = set()
        for version, key in self.keys:
            if not isinstance(version, str) or not _KEY_VERSION_RE.fullmatch(version):
                raise ValueError("AI HMAC key version is invalid")
            if version in versions:
                raise ValueError("AI HMAC key versions must be unique")
            if not isinstance(key, bytes) or len(key) < 32:
                raise ValueError("each AI HMAC key must contain at least 32 bytes")
            versions.add(version)
        if self.active_version not in versions:
            raise ValueError("AI active HMAC key version is not retained")

    def request_aliases(
        self, *, user_id: int, chat_id: int, message_id: int
    ) -> tuple[AIRequestIdentityAlias, ...]:
        return build_ai_request_identity_aliases(
            keys=self.keys,
            user_id=user_id,
            chat_id=chat_id,
            message_id=message_id,
        )


def load_ai_request_hmac_keyring(
    environ: Mapping[str, str] | None = None,
) -> AIRequestHMACKeyring:
    """Load explicitly configured AI HMAC keys; never generate or fall back."""
    source = os.environ if environ is None else environ
    active_version = source.get("AI_REQUEST_HMAC_ACTIVE_VERSION", "").strip()
    if not active_version or not _KEY_VERSION_RE.fullmatch(active_version):
        raise ValueError("AI_REQUEST_HMAC_ACTIVE_VERSION must name a retained key version")

    prefix = "AI_REQUEST_HMAC_KEY_"
    keys: list[tuple[str, bytes]] = []
    for name, encoded in source.items():
        if not name.startswith(prefix):
            continue
        version = name[len(prefix):]
        if not _KEY_VERSION_RE.fullmatch(version):
            raise ValueError("AI HMAC key environment variable has an invalid version")
        if not isinstance(encoded, str) or not encoded or len(encoded) % 2:
            raise ValueError("AI HMAC keys must be non-empty even-length hexadecimal")
        try:
            key = bytes.fromhex(encoded)
        except ValueError:
            raise ValueError("AI HMAC keys must be hexadecimal") from None
        keys.append((version, key))

    keys.sort(key=lambda item: item[0])
    return AIRequestHMACKeyring(
        active_version=active_version,
        keys=tuple(keys),
    )
