"""Pure validator for the provisional table ownership manifest."""
from __future__ import annotations

from collections import defaultdict


_ALLOWED_OWNER_CLASSES = {
    "PRODUCT", "CONSENT_EVIDENCE", "PAYMENT", "OPERATIONAL", "MIXED_QUARANTINE"
}
_ALLOWED_APPROVAL = {"confirmed", "review", "blocked", "new"}


def validate_table_ownership_coverage(
    function_manifest: dict,
    ownership_manifest: dict,
) -> dict:
    """Compare function/table references with one proposed owner per logical table."""
    if not isinstance(function_manifest, dict) or not isinstance(ownership_manifest, dict):
        raise TypeError("both manifests must be dictionaries")
    modules = function_manifest.get("modules")
    entries = ownership_manifest.get("tables")
    if not isinstance(modules, dict) or not isinstance(entries, list):
        raise ValueError("manifest structure is invalid")

    function_refs: dict[str, int] = defaultdict(int)
    function_classes: dict[str, set[str]] = defaultdict(set)
    for module_name, module in modules.items():
        functions = module.get("functions") if isinstance(module, dict) else None
        if not isinstance(functions, dict):
            raise ValueError(f"invalid function list in module {module_name}")
        for function_name, metadata in functions.items():
            if not isinstance(metadata, dict):
                raise ValueError(f"invalid metadata for {module_name}:{function_name}")
            tables = metadata.get("tables", [])
            classification = metadata.get("classification")
            if not isinstance(tables, list):
                raise ValueError(f"invalid tables list for {module_name}:{function_name}")
            if not isinstance(classification, str) or not classification:
                raise ValueError(f"missing function classification for {module_name}:{function_name}")
            for table in set(tables):
                if not isinstance(table, str) or not table:
                    raise ValueError(f"invalid table name in {module_name}:{function_name}")
                function_refs[table] += 1
                function_classes[table].add(classification)

    ownership_by_name = {}
    errors = []
    warnings = []
    for item in entries:
        if not isinstance(item, dict):
            errors.append({"code": "invalid_table_entry"})
            continue
        name = item.get("table_name")
        if not isinstance(name, str) or not name:
            errors.append({"code": "invalid_table_name"})
            continue
        if name in ownership_by_name:
            errors.append({"code": "duplicate_ownership_entry", "table": name})
            continue
        ownership_by_name[name] = item
        owner_class = item.get("proposed_owner_class")
        if owner_class not in _ALLOWED_OWNER_CLASSES:
            errors.append({"code": "invalid_owner_class", "table": name})
        approval = item.get("approval_status")
        if approval not in _ALLOWED_APPROVAL:
            errors.append({"code": "invalid_approval_status", "table": name})
        if type(item.get("source_manifest_function_count")) is not int:
            errors.append({"code": "invalid_source_function_count", "table": name})

    missing = sorted(set(function_refs) - set(ownership_by_name))
    extra = sorted(set(ownership_by_name) - set(function_refs))
    for name in missing:
        errors.append({"code": "missing_ownership_entry", "table": name})
    for name in extra:
        item = ownership_by_name[name]
        if item.get("approval_status") != "new" or item.get("source_manifest_function_count") != 0:
            errors.append({"code": "unexpected_unreferenced_table", "table": name})

    for name, count in function_refs.items():
        item = ownership_by_name.get(name)
        if item is None:
            continue
        declared = item.get("source_manifest_function_count")
        if declared != count:
            errors.append({
                "code": "source_function_count_mismatch",
                "table": name, "declared": declared, "actual": count,
            })
        labels = sorted(function_classes[name])
        if len(labels) > 1:
            warnings.append({
                "code": "function_class_overlap_requires_table_review",
                "table": name, "function_classes": labels,
                "proposed_owner_class": item.get("proposed_owner_class"),
            })
        if item.get("proposed_owner_class") == "MIXED_QUARANTINE" and item.get("migration_action") != "quarantine_until_split":
            errors.append({"code": "mixed_table_not_quarantined", "table": name})
        if item.get("proposed_owner_class") == "PAYMENT" and item.get("migration_action") != "keep_separate":
            errors.append({"code": "payment_table_not_separate", "table": name})

    return {
        "valid": not errors,
        "function_table_count": len(function_refs),
        "ownership_table_count": len(ownership_by_name),
        "errors": errors,
        "warnings": warnings,
        "function_reference_counts": dict(sorted(function_refs.items())),
    }
