from tools.generation_callsite_manifest import validate_callsite_manifest


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _manifest(callsites):
    return {
        "manifest_version": 1,
        "source_blobs": {"bot_sample.py": "source-sha"},
        "callsites": callsites,
    }


def _entry(api="save_profile", caller="handler", count=1):
    return {
        "source": "bot_sample.py",
        "module": "storage",
        "api": api,
        "caller": caller,
        "count": count,
    }


def _sources(tmp_path):
    _write(tmp_path / "storage.py", "def save_profile():\n    pass\n")
    _write(tmp_path / "commercial_storage.py", "def save_plan():\n    pass\n")
    _write(
        tmp_path / "bot_sample.py",
        "from storage import save_profile\n"
        "from commercial_storage import save_plan\n"
        "class StorageError(Exception):\n    pass\n"
        "def handler():\n"
        "    save_profile()\n"
        "    save_profile()\n"
        "    def nested():\n"
        "        save_plan()\n"
        "    nested()\n",
    )


def test_callsite_manifest_accepts_exact_direct_calls(tmp_path):
    _sources(tmp_path)
    manifest = _manifest([
        _entry(count=2),
        {
            "source": "bot_sample.py",
            "module": "commercial_storage",
            "api": "save_plan",
            "caller": "nested",
            "count": 1,
        },
    ])

    assert validate_callsite_manifest(tmp_path, manifest) == []


def test_callsite_manifest_rejects_new_caller(tmp_path):
    _sources(tmp_path)
    _write(
        tmp_path / "bot_sample.py",
        "from storage import save_profile\n"
        "def handler():\n    save_profile()\n"
        "def new_handler():\n    save_profile()\n",
    )
    manifest = _manifest([_entry()])

    errors = validate_callsite_manifest(tmp_path, manifest)

    assert any("unregistered callsite" in error for error in errors)


def test_callsite_manifest_rejects_changed_call_count(tmp_path):
    _sources(tmp_path)
    manifest = _manifest([_entry(count=1)])

    errors = validate_callsite_manifest(tmp_path, manifest)

    assert any("call count changed" in error for error in errors)


def test_callsite_manifest_rejects_stale_entry(tmp_path):
    _write(tmp_path / "storage.py", "def save_profile():\n    pass\n")
    _write(tmp_path / "commercial_storage.py", "def save_plan():\n    pass\n")
    _write(tmp_path / "bot_sample.py", "from storage import save_profile\n")
    manifest = _manifest([_entry()])

    errors = validate_callsite_manifest(tmp_path, manifest)

    assert any("stale callsite" in error for error in errors)


def test_callsite_manifest_ignores_imported_classes(tmp_path):
    _write(tmp_path / "storage.py", "class StorageError(Exception):\n    pass\ndef save_profile():\n    pass\n")
    _write(tmp_path / "commercial_storage.py", "def save_plan():\n    pass\n")
    _write(
        tmp_path / "bot_sample.py",
        "from storage import StorageError, save_profile\n"
        "def handler():\n    StorageError('safe')\n    save_profile()\n",
    )
    manifest = _manifest([_entry()])

    assert validate_callsite_manifest(tmp_path, manifest) == []


def test_callsite_manifest_rejects_missing_source(tmp_path):
    _write(tmp_path / "storage.py", "def save_profile():\n    pass\n")
    _write(tmp_path / "commercial_storage.py", "def save_plan():\n    pass\n")
    manifest = _manifest([_entry()])

    errors = validate_callsite_manifest(tmp_path, manifest)

    assert any("source file is missing" in error for error in errors)
