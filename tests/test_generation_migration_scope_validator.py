import pytest

from legacy_generation_migration import LegacyTableClass
from legacy_migration_batch_planner import LegacyTableBatchInput
from tools.generation_migration_scope_validator import validate_generation_migration_scope


def _manifest(*entries):
    return {"tables": list(entries)}


def _entry(name, owner, approval="confirmed"):
    return {
        "table_name": name, "proposed_owner_class": owner,
        "approval_status": approval,
    }


def _batch(name, cls, *, rows=1, mapped=1, quarantine=0, separate=0, parents=(), approved=True):
    return LegacyTableBatchInput(
        table_name=name, table_class=cls, row_count=rows,
        mapped_count=mapped, quarantined_count=quarantine,
        separate_count=separate, parent_tables=parents,
        approved_for_backfill=approved,
    )


def test_product_backfill_requires_generation_parent():
    report = validate_generation_migration_scope(
        _manifest(
            _entry("user_answers", "PRODUCT"),
            _entry("user_data_generations", "OPERATIONAL", "new"),
        ),
        (_batch("user_answers", LegacyTableClass.PRODUCT),),
    )
    assert any(e["code"] == "generation_parent_dependency_missing" for e in report["errors"])


def test_product_backfill_with_parent_is_valid():
    report = validate_generation_migration_scope(
        _manifest(
            _entry("user_answers", "PRODUCT"),
            _entry("user_data_generations", "OPERATIONAL", "new"),
        ),
        (_batch(
            "user_answers", LegacyTableClass.PRODUCT,
            parents=("user_data_generations",),
        ),),
    )
    assert report["valid"] is True


def test_unapproved_product_table_cannot_map_rows():
    report = validate_generation_migration_scope(
        _manifest(
            _entry("user_answers_v2", "PRODUCT", "review"),
            _entry("user_data_generations", "OPERATIONAL", "new"),
        ),
        (_batch(
            "user_answers_v2", LegacyTableClass.PRODUCT,
            mapped=0, quarantine=1, approved=False,
            parents=("user_data_generations",),
        ),),
    )
    assert report["valid"] is True


def test_mixed_table_cannot_enter_product_backfill():
    report = validate_generation_migration_scope(
        _manifest(_entry("ai_requests", "MIXED_QUARANTINE", "blocked")),
        (_batch(
            "ai_requests", LegacyTableClass.MIXED,
            mapped=0, quarantine=1, approved=False,
        ),),
    )
    assert report["valid"] is True


def test_payment_rows_must_remain_separate():
    report = validate_generation_migration_scope(
        _manifest(_entry("payments", "PAYMENT")),
        (_batch(
            "payments", LegacyTableClass.PAYMENT,
            mapped=0, quarantine=0, separate=3, rows=3,
        ),),
    )
    assert report["valid"] is True


def test_payment_table_with_product_rows_is_rejected():
    report = validate_generation_migration_scope(
        _manifest(_entry("payments", "PAYMENT")),
        (_batch("payments", LegacyTableClass.PAYMENT),),
    )
    assert any(e["code"] == "non_product_table_entered_product_backfill" for e in report["errors"])


def test_batch_class_must_match_table_manifest_owner():
    report = validate_generation_migration_scope(
        _manifest(_entry("payments", "PAYMENT")),
        (_batch(
            "payments", LegacyTableClass.PRODUCT,
            parents=("user_data_generations",),
        ),),
    )
    assert any(e["code"] == "table_class_mismatch" for e in report["errors"])


def test_new_foundation_table_cannot_have_legacy_rows():
    report = validate_generation_migration_scope(
        _manifest(_entry("generation_operations", "OPERATIONAL", "new")),
        (_batch(
            "generation_operations", LegacyTableClass.OPERATIONAL,
            mapped=0, quarantine=0, separate=1, rows=1,
        ),),
    )
    assert any(e["code"] == "new_foundation_table_has_legacy_rows" for e in report["errors"])


def test_unknown_table_is_rejected():
    report = validate_generation_migration_scope(
        _manifest(),
        (_batch("surprise", LegacyTableClass.PRODUCT, parents=("user_data_generations",)),),
    )
    assert any(e["code"] == "table_missing_from_ownership_manifest" for e in report["errors"])


def test_duplicate_batch_table_is_rejected():
    item = _batch("user_answers", LegacyTableClass.PRODUCT, parents=("user_data_generations",))
    report = validate_generation_migration_scope(
        _manifest(_entry("user_answers", "PRODUCT")), (item, item)
    )
    assert any(e["code"] == "duplicate_batch_table" for e in report["errors"])


def test_non_product_scope_cannot_be_mapped_even_if_manifest_label_is_product():
    report = validate_generation_migration_scope(
        _manifest(_entry("privacy_acceptances", "CONSENT_EVIDENCE")),
        (_batch(
            "privacy_acceptances", LegacyTableClass.CONSENT_EVIDENCE,
            mapped=0, quarantine=0, separate=1,
        ),),
    )
    assert report["valid"] is True
