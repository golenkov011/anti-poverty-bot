from uuid import uuid4

import pytest

from legacy_generation_migration import (
    LegacyDisposition,
    LegacyGenerationMapping,
    LegacyMigrationDecision,
    LegacyRowIdentity,
    LegacyTableClass,
    classify_legacy_row,
    summarize_legacy_decisions,
)


def _row(table_class=LegacyTableClass.PRODUCT, table_name="user_answers"):
    return LegacyRowIdentity(
        table_name=table_name, table_class=table_class,
        row_key_hash="a" * 64, row_fingerprint="b" * 64,
        source_snapshot_id="synthetic-snapshot-1",
    )


def _mapping(user_id=42, verified=True):
    return LegacyGenerationMapping(
        legacy_user_id=user_id, generation_id=uuid4(), generation_no=1,
        consent_evidence_ref_hash="c" * 64,
        decision_ref="owner-decision-D07-001", verified=verified,
    )


def test_product_row_maps_only_with_explicit_verified_mapping():
    decision = classify_legacy_row(
        _row(), legacy_user_id=42, mapping=_mapping(),
        approved_product_tables=frozenset({"user_answers"}),
    )
    assert decision.disposition is LegacyDisposition.MAP_PRODUCT
    assert decision.generation_no == 1


def test_missing_mapping_defaults_to_quarantine_not_guess():
    decision = classify_legacy_row(
        _row(), legacy_user_id=42, mapping=None,
        approved_product_tables=frozenset({"user_answers"}),
    )
    assert decision.disposition is LegacyDisposition.QUARANTINE
    assert decision.reason_code == "explicit_generation_mapping_missing"


def test_unverified_mapping_is_quarantined():
    decision = classify_legacy_row(
        _row(), legacy_user_id=42, mapping=_mapping(verified=False),
        approved_product_tables=frozenset({"user_answers"}),
    )
    assert decision.disposition is LegacyDisposition.QUARANTINE


def test_owner_mismatch_is_quarantined():
    decision = classify_legacy_row(
        _row(), legacy_user_id=42, mapping=_mapping(user_id=99),
        approved_product_tables=frozenset({"user_answers"}),
    )
    assert decision.reason_code == "mapping_owner_mismatch"


def test_unapproved_product_table_is_quarantined():
    decision = classify_legacy_row(
        _row(table_name="unknown_product_table"), legacy_user_id=42,
        mapping=_mapping(), approved_product_tables=frozenset({"user_answers"}),
    )
    assert decision.reason_code == "table_not_approved_for_backfill"


@pytest.mark.parametrize(
    ("table_class", "expected"),
    [
        (LegacyTableClass.PAYMENT, LegacyDisposition.KEEP_SEPARATE),
        (LegacyTableClass.OPERATIONAL, LegacyDisposition.KEEP_SEPARATE),
        (LegacyTableClass.CONSENT_EVIDENCE, LegacyDisposition.KEEP_SEPARATE),
        (LegacyTableClass.MIXED, LegacyDisposition.QUARANTINE),
    ],
)
def test_non_product_classes_never_get_product_generation_assignment(table_class, expected):
    decision = classify_legacy_row(
        _row(table_class=table_class, table_name="other_table"),
        legacy_user_id=42, mapping=_mapping(),
        approved_product_tables=frozenset({"other_table"}),
    )
    assert decision.disposition is expected
    assert decision.generation_id is None


def test_report_contains_aggregate_counts_only():
    rows = (
        classify_legacy_row(
            _row(), legacy_user_id=42, mapping=_mapping(),
            approved_product_tables=frozenset({"user_answers"}),
        ),
        classify_legacy_row(
            _row(), legacy_user_id=42, mapping=None,
            approved_product_tables=frozenset({"user_answers"}),
        ),
    )
    report = summarize_legacy_decisions(rows)
    assert report == {"map_product": 1, "quarantine": 1, "keep_separate": 0, "total": 2}


def test_hash_fields_reject_raw_identifiers():
    with pytest.raises(ValueError, match="SHA-256"):
        LegacyRowIdentity(
            table_name="user_answers", table_class=LegacyTableClass.PRODUCT,
            row_key_hash="raw-user-id", row_fingerprint="b" * 64,
            source_snapshot_id="synthetic-snapshot",
        )


def test_quarantine_decision_cannot_carry_partial_generation_assignment():
    with pytest.raises(ValueError, match="only mapped"):
        LegacyMigrationDecision(
            row=_row(), disposition=LegacyDisposition.QUARANTINE,
            reason_code="ambiguous", generation_no=1,
        )
