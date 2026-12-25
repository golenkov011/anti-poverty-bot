"""Versioned HMAC keyring for payment operation identities.

Only key material is read from the hosting environment. No secret is persisted,
logged, or included in an ExternalOperation record.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Mapping

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationIdentity,
    build_external_reference_digest,
)


_KEY_PREFIX = "PAYMENT_HMAC_KEY_"
_VERSION_RE = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,79}\Z")
_HEX_KEY_RE = re.compile(r"(?:[0-9a-fA-F]{2})+\\Z")


@dataclass(frozen=True, slots=True)
class PaymentHMACKeyring:
    active_version: str
    keys: tuple[tuple[str, bytes], ...] = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.active_version, str) or not _VERSION_RE.fullmatch(self.active_version):
            raise ValueError("active HMAC key version is invalid")
        if not isinstance(self.keys, tuple) or not 1 <= len(self.keys) <= 16:
            raise ValueError("HMAC keyring must contain between 1 and 16 retained versions")
        versions: set[str] = set()
        for version, key in self.keys:
            if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
                raise ValueError("HMAC key version is invalid")
            if version in versions:
                raise ValueError("HMAC key versions must be unique")
            if not isinstance(key, bytes) or len(key) < 32:
                raise ValueError("each HMAC key must contain at least 32 bytes")
            versions.add(version)
        if self.active_version not in versions:
            raise ValueError("active HMAC key version is not present in the keyring")

    @property
    def active_key(self) -> bytes:
        return dict(self.keys)[self.active_version]

    def payment_identity_aliases(
        self, *, user_id: int, provider: str, operation_type: str,
        reference_kind: str, provider_reference: str,
    ) -> tuple[ExternalOperationIdentity, ...]:
        aliases = []
        for version, key in self.keys:
            digest = build_external_reference_digest(
                key=key,
                key_version=version,
                provider=provider,
                reference_kind=reference_kind,
                provider_reference=provider_reference,
            )
            aliases.append(ExternalOperationIdentity(
                domain=ExternalOperationDomain.PAYMENT,
                user_id=user_id,
                provider=provider,
                operation_type=operation_type,
                external_reference_hash=digest.value,
                reference_algorithm_version=digest.algorithm_version,
                reference_key_version=digest.key_version,
            ))
        return tuple(aliases)

    def active_payment_identity(
        self, *, user_id: int, provider: str, operation_type: str,
        reference_kind: str, provider_reference: str,
    ) -> ExternalOperationIdentity:
        digest = build_external_reference_digest(
            key=self.active_key,
            key_version=self.active_version,
            provider=provider,
            reference_kind=reference_kind,
            provider_reference=provider_reference,
        )
        return ExternalOperationIdentity(
            domain=ExternalOperationDomain.PAYMENT,
            user_id=user_id,
            provider=provider,
            operation_type=operation_type,
            external_reference_hash=digest.value,
            reference_algorithm_version=digest.algorithm_version,
            reference_key_version=digest.key_version,
        )


def load_payment_hmac_keyring(
    environ: Mapping[str, str] | None = None,
) -> PaymentHMACKeyring:
    """Load hex-encoded keys from PAYMENT_HMAC_KEY_<VERSION> environment secrets."""
    source = os.environ if environ is None else environ
    active = source.get("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "").strip()
    retained: list[tuple[str, bytes]] = []
    for name, raw_value in source.items():
        if not name.startswith(_KEY_PREFIX):
            continue
        version = name[len(_KEY_PREFIX):]
        if not _VERSION_RE.fullmatch(version):
            raise ValueError("payment HMAC secret name contains an invalid key version")
        if not isinstance(raw_value, str) or not raw_value or raw_value != raw_value.strip():
            raise ValueError("payment HMAC secret is empty or not canonical")
        if not _HEX_KEY_RE.fullmatch(raw_value):
            raise ValueError("payment HMAC secrets must be even-length hexadecimal")
        key = bytes.fromhex(raw_value)
        retained.append((version, key))
    retained.sort(key=lambda item: item[0])
    if not retained:
        raise ValueError("payment HMAC keyring is not configured")
    return PaymentHMACKeyring(active_version=active, keys=tuple(retained))
