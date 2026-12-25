"""Structured, backend-neutral schema and migration readiness contracts.

This module contains immutable DTOs and a Protocol only. It performs no
database access, migration execution, logging, or environment inspection.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID


class SchemaReadinessStatus(StrEnum):
    """Machine-readable readiness state for one schema context."""

    READY = "ready"
    NOT_READY = "not_ready"
    MIGRATION_REQUIRED = "migration_required"
    MIGRATION_IN_PROGRESS = "migration_in_progress"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class MigrationContextRef:
    """Non-secret identity of a bounded schema/migration context."""

    context_key: str
    schema_version: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.context_key, str) or not self.context_key.strip():
            raise ValueError("context_key must be a non-empty string")
        if self.schema_version is not None and (
            not isinstance(self.schema_version, str) or not self.schema_version.strip()
        ):
            raise ValueError("schema_version must be None or a non-empty string")


@dataclass(frozen=True, slots=True)
class MigrationReceiptRef:
    """Opaque reference to migration evidence; never stores SQL or credentials."""

    receipt_id: UUID
    migration_key: str
    applied_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.receipt_id, UUID):
            raise TypeError("receipt_id must be a UUID")
        if not isinstance(self.migration_key, str) or not self.migration_key.strip():
            raise ValueError("migration_key must be a non-empty string")
        if self.applied_at is not None:
            _require_aware(self.applied_at, "applied_at")


@dataclass(frozen=True, slots=True)
class SchemaReadinessReport:
    """Safe readiness snapshot for a single bounded context."""

    context: MigrationContextRef
    status: SchemaReadinessStatus
    checked_at: datetime
    expected_schema_version: str | None = None
    observed_schema_version: str | None = None
    pending_migration_keys: tuple[str, ...] = ()
    receipts: tuple[MigrationReceiptRef, ...] = ()
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.context, MigrationContextRef):
            raise TypeError("context must be a MigrationContextRef")
        if not isinstance(self.status, SchemaReadinessStatus):
            raise TypeError("status must be a SchemaReadinessStatus")
        _require_aware(self.checked_at, "checked_at")
        for field_name in ("expected_schema_version", "observed_schema_version"):
            value = getattr(self, field_name)
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise ValueError(f"{field_name} must be None or a non-empty string")
        if not isinstance(self.pending_migration_keys, tuple):
            raise TypeError("pending_migration_keys must be an immutable tuple")
        if len(self.pending_migration_keys) > 256:
            raise ValueError("pending_migration_keys exceeds the bounded limit")
        for key in self.pending_migration_keys:
            if not isinstance(key, str) or not key.strip():
                raise ValueError("migration keys must be non-empty strings")
        if len(set(self.pending_migration_keys)) != len(self.pending_migration_keys):
            raise ValueError("pending_migration_keys must not contain duplicates")
        if not isinstance(self.receipts, tuple):
            raise TypeError("receipts must be an immutable tuple")
        if len(self.receipts) > 256:
            raise ValueError("receipts exceeds the bounded limit")
        if any(not isinstance(item, MigrationReceiptRef) for item in self.receipts):
            raise TypeError("receipts must contain MigrationReceiptRef values")
        if self.reason_code is not None and (
            not isinstance(self.reason_code, str) or not self.reason_code.strip()
        ):
            raise ValueError("reason_code must be None or a non-empty string")


@runtime_checkable
class ReadinessRepository(Protocol):
    """Read-only readiness query; implementations must redact infrastructure data."""

    def get_readiness_report(
        self, context: MigrationContextRef
    ) -> SchemaReadinessReport:
        """Return readiness for exactly the requested context."""
        ...


@dataclass(frozen=True, slots=True)
class ExternalOperationSchemaReadiness:
    """Read-only structural readiness of the ExternalOperation schema."""

    context: MigrationContextRef
    status: SchemaReadinessStatus
    checked_at: datetime
    expected_schema_version: str
    observed_schema_version: str | None
    missing_components: tuple[str, ...] = ()
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.context, MigrationContextRef):
            raise TypeError("context must be a MigrationContextRef")
        if not isinstance(self.status, SchemaReadinessStatus):
            raise TypeError("status must be a SchemaReadinessStatus")
        _require_aware(self.checked_at, "checked_at")
        if (
            not isinstance(self.expected_schema_version, str)
            or not self.expected_schema_version.strip()
            or len(self.expected_schema_version) > 64
        ):
            raise ValueError("expected_schema_version must be non-empty and bounded")
        if self.observed_schema_version is not None and (
            not isinstance(self.observed_schema_version, str)
            or not self.observed_schema_version.strip()
            or len(self.observed_schema_version) > 64
        ):
            raise ValueError("observed_schema_version must be None or bounded")
        if not isinstance(self.missing_components, tuple) or len(self.missing_components) > 128:
            raise ValueError("missing_components must be a bounded immutable tuple")
        if any(
            not isinstance(item, str) or not item.strip() or len(item) > 100
            for item in self.missing_components
        ):
            raise ValueError("missing_components must contain bounded non-empty strings")
        if len(set(self.missing_components)) != len(self.missing_components):
            raise ValueError("missing_components must not contain duplicates")
        if self.status is SchemaReadinessStatus.READY and (
            self.observed_schema_version != self.expected_schema_version
            or self.missing_components
        ):
            raise ValueError("READY requires matching schema versions and no missing components")
        if self.reason_code is not None and (
            not isinstance(self.reason_code, str)
            or not self.reason_code.strip()
            or len(self.reason_code) > 80
        ):
            raise ValueError("reason_code must be None or a bounded non-empty string")


@runtime_checkable
class ExternalOperationReadinessRepository(Protocol):
    """Read-only query contract; implementations must not expose DDL/DML operations."""

    def get_external_operation_readiness(
        self, context: MigrationContextRef
    ) -> ExternalOperationSchemaReadiness:
        ...



def _require_aware(value: datetime, field_name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
