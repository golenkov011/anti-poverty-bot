"""Pure source-coverage validator for generation storage inventory.

Reads Python source and a JSON manifest only. It never imports application modules,
connects to databases, writes files, or changes runtime configuration.
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
from typing import Any

ALLOWED_CLASSIFICATIONS = frozenset({
    "PRODUCT", "CONSENT_EVIDENCE", "PAYMENT", "OPERATIONAL", "MIXED",
})


def module_level_functions(source_path: Path) -> set[str]:
    """Return top-level sync/async function names without importing the module."""
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def validate_manifest(root: Path, manifest: dict[str, Any]) -> list[str]:
    """Return deterministic coverage/schema errors; an empty list means structurally valid."""
    errors: list[str] = []
    modules = manifest.get("modules")
    if not isinstance(modules, dict) or not modules:
        return ["manifest.modules must be a non-empty object"]

    for relative_path, module_data in sorted(modules.items()):
        if not isinstance(relative_path, str) or not relative_path or Path(relative_path).is_absolute():
            errors.append(f"invalid module path: {relative_path!r}")
            continue
        source_path = root / relative_path
        if not source_path.is_file():
            errors.append(f"{relative_path}: source file is missing")
            continue
        if not isinstance(module_data, dict) or not isinstance(module_data.get("functions"), dict):
            errors.append(f"{relative_path}: functions must be an object")
            continue

        try:
            actual = module_level_functions(source_path)
        except (SyntaxError, UnicodeError, OSError) as exc:
            errors.append(f"{relative_path}: cannot parse source ({type(exc).__name__})")
            continue

        declared = module_data["functions"]
        for name in sorted(actual - set(declared)):
            errors.append(f"{relative_path}: unregistered function {name}")
        for name in sorted(set(declared) - actual):
            errors.append(f"{relative_path}: stale manifest function {name}")

        for name, entry in sorted(declared.items()):
            if not isinstance(entry, dict):
                errors.append(f"{relative_path}:{name}: entry must be an object")
                continue
            classification = entry.get("classification")
            if classification not in ALLOWED_CLASSIFICATIONS:
                errors.append(f"{relative_path}:{name}: invalid or missing classification")
            tables = entry.get("tables")
            if not isinstance(tables, list) or any(
                not isinstance(table, str) or not table.strip() for table in tables
            ):
                errors.append(f"{relative_path}:{name}: tables must be a list of non-empty strings")
            elif len(tables) != len(set(tables)):
                errors.append(f"{relative_path}:{name}: duplicate table names")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("docs/generation-function-table-manifest.json"),
    )
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"manifest load failed: {type(exc).__name__}")
        return 2
    errors = validate_manifest(args.root, manifest)
    if errors:
        print("GENERATION MANIFEST: INCOMPLETE")
        for error in errors:
            print(f"- {error}")
        return 1
    function_count = sum(
        len(module["functions"]) for module in manifest["modules"].values()
    )
    print(
        f"GENERATION MANIFEST: STRUCTURALLY VALID "
        f"({len(manifest['modules'])} modules, {function_count} functions)"
    )
    print("Note: structural coverage does not prove SQL-table completeness or generation fencing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
