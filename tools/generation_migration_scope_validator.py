"""Pure cross-manifest guard for generation migration batches."""
from __future__ import annotations

from legacy_generation_migration import LegacyTableClass
from legacy_migration_batch_planner import LegacyTableBatchInput


_OWNER_TO_TABLE_CLASS = {
    "PRODUCT": LegacyTableClass.PRODUCT,
    "CONSENT_EVIDENCE": LegacyTableClass.CONSENT_EVIDENCE,
    "PAYMENT": LegacyTableClass.PAYMENT,
    "OPERATIONAL": LegacyTableClass.OPERATIONAL,
    "MIXED_QUARANTINE": LegacyTableClass.MIXED,
}


def validate_generation_migration_scope(
    ownership_manifest: dict,
    batch_inputs: tuple[LegacyTableBatchInput, ...],
    *,
    generation_parent_table: str = "user_data_generations",
) -> dict:
    """Reject cross-domain backfill and require generation parent dependency."""
    if not isinstance(ownership_manifest, dict):
        raise TypeError("ownership_manifest must be a dictionary")
    if not isinstance(batch_inputs, tuple):
        raise TypeError("batch_inputs must be a tuple")
    entries = ownership_manifest.get("tables")
    if not isinstance(entries, list):
        raise ValueError("ownership manifest tables are missing")
    ownership = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("table_name"), str):
            raise ValueError("invalid ownership table entry")
        name = entry["table_name"]
        if name in ownership:
            raise ValueError(f"duplicate ownership entry: {name}")
        ownership[name] = entry

    errors = []
    checked = []
    input_names = set()
    has_product_rows = any(
        isinstance(item, LegacyTableBatchInput)
        and item.table_class is LegacyTableClass.PRODUCT
        and item.row_count > 0
        for item in batch_inputs
    )
    parent_entry = ownership.get(generation_parent_table)
    if has_product_rows and (
        parent_entry is None or parent_entry.get("proposed_owner_class") != "OPERATIONAL"
    ):
        errors.append({
            "code": "generation_parent_manifest_missing_or_wrong_owner",
            "table": generation_parent_table,
        })
    for item in batch_inputs:
        if not isinstance(item, LegacyTableBatchInput):
            raise TypeError("batch_inputs must contain LegacyTableBatchInput")
        name = item.table_name
        if name in input_names:
            errors.append({"code": "duplicate_batch_table", "table": name})
            continue
        input_names.add(name)
        entry = ownership.get(name)
        if entry is None:
            errors.append({"code": "table_missing_from_ownership_manifest", "table": name})
            continue
        owner_class = entry.get("proposed_owner_class")
        expected_class = _OWNER_TO_TABLE_CLASS.get(owner_class)
        if expected_class is None:
            errors.append({"code": "unknown_owner_class", "table": name})
            continue
        if item.table_class is not expected_class:
            errors.append({
                "code": "table_class_mismatch", "table": name,
                "manifest_owner": owner_class, "batch_class": item.table_class.value,
            })
            continue

        approval = entry.get("approval_status")
        if owner_class == "PRODUCT":
            if approval != "confirmed" and (item.mapped_count or item.approved_for_backfill):
                errors.append({"code": "unapproved_product_table_mapped", "table": name})
            if item.mapped_count and not item.approved_for_backfill:
                errors.append({"code": "product_table_not_allowlisted", "table": name})
            if item.separate_count:
                errors.append({"code": "product_table_marked_separate", "table": name})
            if item.row_count and generation_parent_table not in item.parent_tables:
                errors.append({
                    "code": "generation_parent_dependency_missing",
                    "table": name, "required_parent": generation_parent_table,
                })
        elif owner_class == "MIXED_QUARANTINE":
            if item.mapped_count or item.separate_count or item.quarantined_count != item.row_count:
                errors.append({"code": "mixed_table_not_fully_quarantined", "table": name})
        else:
            if item.mapped_count or item.quarantined_count or item.separate_count != item.row_count:
                errors.append({"code": "non_product_table_entered_product_backfill", "table": name})

        if entry.get("approval_status") == "new" and item.row_count:
            errors.append({"code": "new_foundation_table_has_legacy_rows", "table": name})
        checked.append(name)

    return {
        "valid": not errors,
        "checked_tables": tuple(sorted(checked)),
        "errors": errors,
    }
