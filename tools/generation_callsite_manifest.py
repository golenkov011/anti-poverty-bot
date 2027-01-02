"""Pure AST checker for direct storage API caller coverage.

It parses source files without importing application modules or connecting to a
database. The manifest is a source-review baseline, not a proof of runtime safety.
"""
from __future__ import annotations

import argparse
import ast
import json
from collections import Counter
from pathlib import Path
from typing import Any

STORAGE_MODULES = {"storage": "storage.py", "commercial_storage": "commercial_storage.py"}
CALLSITE_FIELDS = {"source", "module", "api", "caller", "count"}


def _module_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.name for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


class _CallCollector(ast.NodeVisitor):
    def __init__(self, imported: dict[str, str]) -> None:
        self.imported = imported
        self.callers: list[str] = []
        self.counts: Counter[tuple[str, str, str]] = Counter()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.callers.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.callers.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.callers.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.callers.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in self.imported:
            module = self.imported[node.func.id]
            caller = self.callers[-1] if self.callers else "<module>"
            self.counts[(module, node.func.id, caller)] += 1
        self.generic_visit(node)


def extract_callsites(root: Path, source_paths: list[str]) -> Counter:
    storage_functions = {
        module: _module_functions(root / path)
        for module, path in STORAGE_MODULES.items()
    }
    actual: Counter = Counter()
    for relative in source_paths:
        source_path = root / relative
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        imported: dict[str, str] = {}
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom) or node.module not in STORAGE_MODULES:
                continue
            for alias in node.names:
                if alias.name in storage_functions[node.module]:
                    imported[alias.asname or alias.name] = node.module
        collector = _CallCollector(imported)
        collector.visit(tree)
        for (module, api, caller), count in collector.counts.items():
            actual[(relative, module, api, caller)] += count
    return actual


def validate_callsite_manifest(root: Path, manifest: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    source_blobs = manifest.get("source_blobs")
    callsites = manifest.get("callsites")
    if not isinstance(source_blobs, dict) or not source_blobs:
        return ["manifest.source_blobs must be a non-empty object"]
    if not isinstance(callsites, list):
        return ["manifest.callsites must be a list"]

    expected: Counter = Counter()
    sources = sorted(source_blobs)
    for source in sources:
        if not isinstance(source, str) or not (root / source).is_file():
            errors.append(f"source file is missing: {source}")
    for index, entry in enumerate(callsites):
        if not isinstance(entry, dict) or set(entry) != CALLSITE_FIELDS:
            errors.append(f"callsites[{index}] must contain exactly {sorted(CALLSITE_FIELDS)}")
            continue
        source, module, api, caller, count = (
            entry["source"], entry["module"], entry["api"], entry["caller"], entry["count"]
        )
        if source not in source_blobs or module not in STORAGE_MODULES:
            errors.append(f"callsites[{index}] has unknown source or storage module")
            continue
        if not all(isinstance(value, str) and value for value in (api, caller)):
            errors.append(f"callsites[{index}] has invalid api/caller")
            continue
        if type(count) is not int or count < 1:
            errors.append(f"callsites[{index}] count must be a positive integer")
            continue
        key = (source, module, api, caller)
        if key in expected:
            errors.append(f"duplicate manifest callsite: {key}")
        expected[key] += count

    if errors:
        return errors
    try:
        actual = extract_callsites(root, sources)
    except (SyntaxError, UnicodeError, OSError) as exc:
        return [f"source parse failed: {type(exc).__name__}"]

    for key in sorted(set(actual) - set(expected)):
        errors.append(f"unregistered callsite: {key}")
    for key in sorted(set(expected) - set(actual)):
        errors.append(f"stale callsite: {key}")
    for key in sorted(set(actual) & set(expected)):
        if actual[key] != expected[key]:
            errors.append(
                f"call count changed for {key}: expected {expected[key]}, found {actual[key]}"
            )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument(
        "--manifest", type=Path,
        default=Path("docs/generation-callsite-manifest.json"),
    )
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"manifest load failed: {type(exc).__name__}")
        return 2
    errors = validate_callsite_manifest(args.root, manifest)
    if errors:
        print("GENERATION CALLSITE MANIFEST: INCOMPLETE")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        f"GENERATION CALLSITE MANIFEST: STRUCTURALLY VALID "
        f"({len(manifest['source_blobs'])} caller modules, "
        f"{len(manifest['callsites'])} caller/API rows)"
    )
    print("Note: this checks direct imported function calls only; no transitive graph or fence proof.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
