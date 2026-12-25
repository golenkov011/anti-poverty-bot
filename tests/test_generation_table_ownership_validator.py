import pytest

from tools.generation_table_ownership_validator import validate_table_ownership_coverage


def _function_manifest():
    return {
        "modules": {
            "storage.py": {
                "functions": {
                    "get_user": {"classification": "PRODUCT", "tables": ["user_answers"]},
                    "save_user": {"classification": "PRODUCT", "tables": ["user_answers"]},
                }
            },
            "commercial_storage.py": {
                "functions": {
                    "get_reminders": {"classification": "PRODUCT", "tables": ["user_reminders"]},
                    "init_db": {"classification": "PAYMENT", "tables": ["user_reminders"]},
                }
            },
        }
    }


def _ownership_manifest():
    return {
        "tables": [
            {
                "table_name": "user_answers", "proposed_owner_class": "PRODUCT",
                "approval_status": "confirmed", "source_manifest_function_count": 2,
                "migration_action": "backfill_after_D07",
            },
            {
                "table_name": "user_reminders", "proposed_owner_class": "PRODUCT",
                "approval_status": "confirmed", "source_manifest_function_count": 2,
                "migration_action": "backfill_after_D07",
            },
            {
                "table_name": "generation_operations", "proposed_owner_class": "OPERATIONAL",
                "approval_status": "new", "source_manifest_function_count": 0,
                "migration_action": "new_schema",
            },
        ]
    }


def test_ownership_manifest_covers_all_function_referenced_tables():
    report = validate_table_ownership_coverage(_function_manifest(), _ownership_manifest())
    assert report["valid"] is True
    assert report["function_table_count"] == 2
    assert report["ownership_table_count"] == 3


def test_overlapping_function_labels_are_reported_as_warning():
    report = validate_table_ownership_coverage(_function_manifest(), _ownership_manifest())
    warning = next(item for item in report["warnings"] if item["table"] == "user_reminders")
    assert warning["function_classes"] == ["PAYMENT", "PRODUCT"]


def test_missing_ownership_entry_fails_closed():
    manifest = _ownership_manifest()
    manifest["tables"] = [item for item in manifest["tables"] if item["table_name"] != "user_answers"]
    report = validate_table_ownership_coverage(_function_manifest(), manifest)
    assert report["valid"] is False
    assert any(item["code"] == "missing_ownership_entry" for item in report["errors"])


def test_function_reference_count_mismatch_fails():
    manifest = _ownership_manifest()
    manifest["tables"][0]["source_manifest_function_count"] = 99
    report = validate_table_ownership_coverage(_function_manifest(), manifest)
    assert report["valid"] is False
    assert any(item["code"] == "source_function_count_mismatch" for item in report["errors"])


def test_unexpected_old_table_fails_but_new_foundation_table_is_allowed():
    manifest = _ownership_manifest()
    manifest["tables"].append({
        "table_name": "forgotten_old_table", "proposed_owner_class": "PRODUCT",
        "approval_status": "review", "source_manifest_function_count": 0,
        "migration_action": "backfill_after_D07",
    })
    report = validate_table_ownership_coverage(_function_manifest(), manifest)
    assert any(item["code"] == "unexpected_unreferenced_table" for item in report["errors"])


def test_duplicate_ownership_entry_fails():
    manifest = _ownership_manifest()
    manifest["tables"].append(dict(manifest["tables"][0]))
    report = validate_table_ownership_coverage(_function_manifest(), manifest)
    assert any(item["code"] == "duplicate_ownership_entry" for item in report["errors"])


def test_mixed_table_must_remain_quarantined():
    function_manifest = {"modules": {"m.py": {"functions": {
        "f": {"classification": "MIXED", "tables": ["ai_requests"]}
    }}}}
    ownership = {"tables": [{
        "table_name": "ai_requests", "proposed_owner_class": "MIXED_QUARANTINE",
        "approval_status": "blocked", "source_manifest_function_count": 1,
        "migration_action": "backfill_after_D07",
    }]}
    report = validate_table_ownership_coverage(function_manifest, ownership)
    assert any(item["code"] == "mixed_table_not_quarantined" for item in report["errors"])


def test_payment_table_must_remain_separate():
    function_manifest = {"modules": {"m.py": {"functions": {
        "f": {"classification": "PAYMENT", "tables": ["payments"]}
    }}}}
    ownership = {"tables": [{
        "table_name": "payments", "proposed_owner_class": "PAYMENT",
        "approval_status": "confirmed", "source_manifest_function_count": 1,
        "migration_action": "backfill_after_D07",
    }]}
    report = validate_table_ownership_coverage(function_manifest, ownership)
    assert any(item["code"] == "payment_table_not_separate" for item in report["errors"])


def test_malformed_manifest_raises_clear_error():
    with pytest.raises(ValueError, match="structure"):
        validate_table_ownership_coverage({}, {})
