from datetime import datetime, timezone
from uuid import uuid4

import pytest

from readiness_contracts import (
    ExternalOperationSchemaReadiness, MigrationContextRef,
    SchemaReadinessStatus,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _context():
    return MigrationContextRef(context_key="external_operations", schema_version="v1")


def test_ready_requires_matching_expected_and_observed_schema_versions():
    result = ExternalOperationSchemaReadiness(
        context=_context(), status=SchemaReadinessStatus.READY,
        checked_at=NOW, expected_schema_version="v1",
        observed_schema_version="v1", missing_components=(),
    )
    assert result.status is SchemaReadinessStatus.READY


@pytest.mark.parametrize("observed,missing", [
    ("v0", ()),
    ("v1", ("operation_table",)),
    (None, ()),
])
def test_ready_rejects_mismatch_or_missing_components(observed, missing):
    with pytest.raises(ValueError, match="READY requires"):
        ExternalOperationSchemaReadiness(
            context=_context(), status=SchemaReadinessStatus.READY,
            checked_at=NOW, expected_schema_version="v1",
            observed_schema_version=observed, missing_components=missing,
        )


def test_not_ready_can_report_missing_components_and_reason():
    result = ExternalOperationSchemaReadiness(
        context=_context(), status=SchemaReadinessStatus.NOT_READY,
        checked_at=NOW, expected_schema_version="v1",
        observed_schema_version="v0",
        missing_components=("operation_table", "audit_table"),
        reason_code="schema_incomplete",
    )
    assert result.missing_components == ("operation_table", "audit_table")


def test_schema_versions_and_component_names_are_bounded():
    with pytest.raises(ValueError, match="expected_schema_version"):
        ExternalOperationSchemaReadiness(
            context=_context(), status=SchemaReadinessStatus.NOT_READY,
            checked_at=NOW, expected_schema_version="v" * 65,
            observed_schema_version=None,
        )
    with pytest.raises(ValueError, match="missing_components"):
        ExternalOperationSchemaReadiness(
            context=_context(), status=SchemaReadinessStatus.NOT_READY,
            checked_at=NOW, expected_schema_version="v1",
            observed_schema_version=None, missing_components=("x" * 101,),
        )


def test_missing_components_must_be_unique_and_immutable():
    with pytest.raises(ValueError, match="duplicates"):
        ExternalOperationSchemaReadiness(
            context=_context(), status=SchemaReadinessStatus.NOT_READY,
            checked_at=NOW, expected_schema_version="v1",
            observed_schema_version=None,
            missing_components=("operation_table", "operation_table"),
        )
    with pytest.raises(ValueError, match="immutable tuple"):
        ExternalOperationSchemaReadiness(
            context=_context(), status=SchemaReadinessStatus.NOT_READY,
            checked_at=NOW, expected_schema_version="v1",
            observed_schema_version=None, missing_components=["operation_table"],
        )


def test_context_and_checked_at_are_validated():
    with pytest.raises(ValueError, match="non-empty"):
        MigrationContextRef(context_key=" ")
    with pytest.raises(ValueError, match="timezone-aware"):
        ExternalOperationSchemaReadiness(
            context=_context(), status=SchemaReadinessStatus.UNKNOWN,
            checked_at=datetime(2026, 12, 23, 12, 0),
            expected_schema_version="v1", observed_schema_version=None,
        )
