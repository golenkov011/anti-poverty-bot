import json

from tools.generation_manifest import validate_manifest


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _manifest(functions):
    return {
        "manifest_version": 1,
        "modules": {
            "storage_sample.py": {
                "functions": functions,
            }
        },
    }


def _entry(classification="PRODUCT", tables=None):
    return {"classification": classification, "tables": tables or []}


def test_manifest_accepts_exact_module_level_function_inventory(tmp_path):
    _write(
        tmp_path / "storage_sample.py",
        "def read_profile():\n    return None\n\nasync def save_profile():\n    return None\n",
    )
    manifest = _manifest({
        "read_profile": _entry("PRODUCT", ["profiles"]),
        "save_profile": _entry("PRODUCT", ["profiles"]),
    })

    assert validate_manifest(tmp_path, manifest) == []


def test_manifest_rejects_new_unregistered_function(tmp_path):
    _write(
        tmp_path / "storage_sample.py",
        "def read_profile():\n    return None\n\ndef delete_profile():\n    return None\n",
    )
    manifest = _manifest({"read_profile": _entry()})

    errors = validate_manifest(tmp_path, manifest)

    assert "storage_sample.py: unregistered function delete_profile" in errors


def test_manifest_rejects_stale_function_entry(tmp_path):
    _write(tmp_path / "storage_sample.py", "def read_profile():\n    return None\n")
    manifest = _manifest({
        "read_profile": _entry(),
        "old_profile_writer": _entry(),
    })

    errors = validate_manifest(tmp_path, manifest)

    assert "storage_sample.py: stale manifest function old_profile_writer" in errors


def test_manifest_rejects_missing_or_unknown_classification(tmp_path):
    _write(tmp_path / "storage_sample.py", "def read_profile():\n    return None\n")
    manifest = _manifest({"read_profile": {"tables": []}})

    errors = validate_manifest(tmp_path, manifest)

    assert "storage_sample.py:read_profile: invalid or missing classification" in errors


def test_manifest_rejects_malformed_table_list(tmp_path):
    _write(tmp_path / "storage_sample.py", "def read_profile():\n    return None\n")
    manifest = _manifest({
        "read_profile": {"classification": "PRODUCT", "tables": ["profiles", " "]},
    })

    errors = validate_manifest(tmp_path, manifest)

    assert "storage_sample.py:read_profile: tables must be a list of non-empty strings" in errors


def test_manifest_rejects_missing_source_file(tmp_path):
    manifest = _manifest({"read_profile": _entry()})

    errors = validate_manifest(tmp_path, manifest)

    assert "storage_sample.py: source file is missing" in errors
