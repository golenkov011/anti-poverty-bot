import sqlite3

from models import UserAnswers
import storage


def test_new_user_has_default_answers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()

    user = storage.get_user(123)

    assert user.user_id == 123
    assert user.income == 0
    assert user.current_step == "start"


def test_save_and_reload_preserves_all_answer_fields(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    original = UserAnswers(
        user_id=456,
        income=70_000,
        essential_expenses=20_000,
        discretionary_expenses=5_000,
        debt_payment=80_000,
        savings=15_000,
        has_overdue=True,
        tracks_expenses=True,
        has_budget=False,
        impulse_spending=True,
        income_stability="нестабильный",
        current_step="complete",
    )

    storage.save_user(original)
    restored = storage.get_user(456)

    assert restored == original


def test_money_is_round_tripped_as_exact_integer_kopecks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    original = UserAnswers(
        user_id=445,
        income=50_000.01,
        essential_expenses=12_345.67,
        discretionary_expenses=0.01,
        debt_payment=999.99,
        savings=100_000.10,
    )

    storage.save_user(original)
    restored = storage.get_user(445)

    assert restored == original
    assert restored.income_kopecks == 5_000_001
    assert restored.essential_expenses_kopecks == 1_234_567
    assert restored.discretionary_expenses_kopecks == 1
    assert restored.debt_payment_kopecks == 99_999
    assert restored.savings_kopecks == 10_000_010


def test_sqlite_money_columns_use_integer_affinity(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()

    with storage.get_db() as conn:
        columns = {
            row["name"]: (row["type"].upper(), bool(row["notnull"]))
            for row in conn.execute("PRAGMA table_info(user_answers)").fetchall()
        }

    for field in (
        "income_kopecks",
        "essential_expenses_kopecks",
        "discretionary_expenses_kopecks",
        "debt_payment_kopecks",
        "savings_kopecks",
    ):
        assert columns[field] == ("INTEGER", True)


def test_progress_uses_versioned_integer_kopeck_payload(tmp_path, monkeypatch):
    import json

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    answers = UserAnswers(user_id=446, income=12_345.67)
    storage.save_progress(answers, "essential")

    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT answers_json FROM diagnostic_progress WHERE user_id = ?",
            (446,),
        ).fetchone()
    payload = json.loads(row["answers_json"])

    assert payload["schema_version"] == 2
    assert payload["income_kopecks"] == 1_234_567
    assert "income" not in payload
    assert storage.get_progress(446) == UserAnswers(
        user_id=446, income=12_345.67, current_step="essential"
    )


def test_legacy_progress_rubles_are_converted_exactly_on_restore(tmp_path, monkeypatch):
    import json

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    legacy_payload = {
        "user_id": 447,
        "income": 12345.67,
        "essential_expenses": 1000.01,
        "discretionary_expenses": 0,
        "debt_payment": 500.5,
        "savings": 9999.99,
        "has_overdue": False,
        "tracks_expenses": False,
        "has_budget": False,
        "impulse_spending": False,
        "income_stability": "stable",
        "current_step": "debt",
    }
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (447, json.dumps(legacy_payload), "debt"),
        )
        conn.commit()

    restored = storage.get_progress(447)
    assert restored.income_kopecks == 1_234_567
    assert restored.essential_expenses_kopecks == 100_001
    assert restored.debt_payment_kopecks == 50_050
    assert restored.savings_kopecks == 999_999


def test_saving_again_replaces_previous_user_record(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    storage.save_user(UserAnswers(user_id=789, income=100))

    storage.save_user(UserAnswers(user_id=789, income=200))

    assert storage.get_user(789).income == 200


def test_progress_survives_reload_without_overwriting_completed_profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    completed = UserAnswers(user_id=321, income=90_000, current_step="complete")
    storage.save_user(completed)

    partial = UserAnswers(
        user_id=321,
        income=70_000,
        essential_expenses=20_000,
        income_stability="нестабильный",
    )
    storage.save_progress(partial, "discretionary")

    restored = storage.get_progress(321)

    assert restored == UserAnswers(
        user_id=321,
        income=70_000,
        essential_expenses=20_000,
        income_stability="нестабильный",
        current_step="discretionary",
    )
    assert storage.get_user(321) == completed


def test_progress_is_isolated_by_user_id(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    storage.save_progress(UserAnswers(user_id=1, income=10), "essential")
    storage.save_progress(UserAnswers(user_id=2, income=20), "debt")

    assert storage.get_progress(1).income == 10
    assert storage.get_progress(1).current_step == "essential"
    assert storage.get_progress(2).income == 20
    assert storage.get_progress(2).current_step == "debt"


def test_delete_progress_does_not_delete_completed_profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    completed = UserAnswers(user_id=654, income=55_000, current_step="complete")
    storage.save_user(completed)
    storage.save_progress(UserAnswers(user_id=654, income=60_000), "savings")

    storage.delete_progress(654)

    assert storage.get_progress(654) is None
    assert storage.get_user(654) == completed


def _create_legacy_sqlite_user_table(path, income_value):
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE user_answers ("
        "user_id INTEGER PRIMARY KEY, income REAL DEFAULT 0, "
        "essential_expenses REAL DEFAULT 0, discretionary_expenses REAL DEFAULT 0, "
        "debt_payment REAL DEFAULT 0, savings REAL DEFAULT 0, "
        "has_overdue INTEGER DEFAULT 0, tracks_expenses INTEGER DEFAULT 0, "
        "has_budget INTEGER DEFAULT 0, impulse_spending INTEGER DEFAULT 0, "
        "income_stability TEXT DEFAULT 'stable', current_step TEXT DEFAULT 'start')"
    )
    connection.execute(
        "INSERT INTO user_answers (user_id, income, current_step) VALUES (778, ?, 'complete')",
        (income_value,),
    )
    connection.commit()
    connection.close()


def test_legacy_sqlite_schema_is_not_migrated_without_explicit_opt_in(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ALLOW_LEGACY_MONEY_MIGRATION", raising=False)
    _create_legacy_sqlite_user_table("users_data.db", 42_000)

    try:
        storage.init_db()
        assert False, "Expected migration to require explicit opt-in"
    except storage.StorageError as exc:
        assert "ALLOW_LEGACY_MONEY_MIGRATION=1" in str(exc)

    connection = sqlite3.connect("users_data.db")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(user_answers)")}
    row = connection.execute(
        "SELECT income FROM user_answers WHERE user_id = 778"
    ).fetchone()
    connection.close()
    assert "income" in columns
    assert "income_kopecks" not in columns
    assert row[0] == 42_000


def test_sqlite_migration_rejects_sub_kopeck_legacy_data_without_loss(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALLOW_LEGACY_MONEY_MIGRATION", "1")
    _create_legacy_sqlite_user_table("users_data.db", 1.001)

    try:
        storage.init_db()
        assert False, "Expected sub-kopeck legacy value to be rejected"
    except storage.StorageError as exc:
        assert "cannot be converted exactly" in str(exc)

    connection = sqlite3.connect("users_data.db")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(user_answers)")}
    row = connection.execute(
        "SELECT income FROM user_answers WHERE user_id = 778"
    ).fetchone()
    connection.close()
    assert "income" in columns
    assert "income_kopecks" not in columns
    assert row[0] == 1.001


def test_sqlite_migration_refuses_unexpected_columns_without_data_loss(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALLOW_LEGACY_MONEY_MIGRATION", "1")
    _create_legacy_sqlite_user_table("users_data.db", 42_000)
    connection = sqlite3.connect("users_data.db")
    connection.execute("ALTER TABLE user_answers ADD COLUMN custom_note TEXT")
    connection.execute(
        "UPDATE user_answers SET custom_note = 'preserve me' WHERE user_id = 778"
    )
    connection.commit()
    connection.close()

    try:
        storage.init_db()
        assert False, "Expected migration to reject an unexpected column"
    except storage.StorageError as exc:
        assert "unexpected columns" in str(exc)

    connection = sqlite3.connect("users_data.db")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(user_answers)")}
    row = connection.execute(
        "SELECT income, custom_note FROM user_answers WHERE user_id = 778"
    ).fetchone()
    connection.close()
    assert "income" in columns
    assert "income_kopecks" not in columns
    assert row == (42_000, "preserve me")


def test_sqlite_migration_refuses_custom_indexes_and_triggers_without_data_loss(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALLOW_LEGACY_MONEY_MIGRATION", "1")
    _create_legacy_sqlite_user_table("users_data.db", 42_000)
    connection = sqlite3.connect("users_data.db")
    connection.execute(
        "CREATE INDEX custom_income_index ON user_answers(income)"
    )
    connection.execute(
        "CREATE TRIGGER custom_user_answers_trigger "
        "AFTER UPDATE ON user_answers BEGIN SELECT 1; END"
    )
    connection.commit()
    connection.close()

    try:
        storage.init_db()
        assert False, "Expected migration to reject custom schema objects"
    except storage.StorageError as exc:
        assert "custom indexes or triggers" in str(exc)

    connection = sqlite3.connect("users_data.db")
    objects = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE tbl_name = 'user_answers' "
            "AND type IN ('index', 'trigger')"
        )
    }
    columns = {row[1] for row in connection.execute("PRAGMA table_info(user_answers)")}
    row = connection.execute(
        "SELECT income FROM user_answers WHERE user_id = 778"
    ).fetchone()
    connection.close()
    assert "custom_income_index" in objects
    assert "custom_user_answers_trigger" in objects
    assert "income" in columns
    assert "income_kopecks" not in columns
    assert row == (42_000,)


def test_init_db_preserves_existing_user_data_and_adds_progress_table(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALLOW_LEGACY_MONEY_MIGRATION", "1")
    connection = sqlite3.connect("users_data.db")
    connection.execute(
        "CREATE TABLE user_answers ("
        "user_id INTEGER PRIMARY KEY, income REAL DEFAULT 0, "
        "essential_expenses REAL DEFAULT 0, discretionary_expenses REAL DEFAULT 0, "
        "debt_payment REAL DEFAULT 0, savings REAL DEFAULT 0, "
        "has_overdue INTEGER DEFAULT 0, tracks_expenses INTEGER DEFAULT 0, "
        "has_budget INTEGER DEFAULT 0, impulse_spending INTEGER DEFAULT 0, "
        "income_stability TEXT DEFAULT 'stable', current_step TEXT DEFAULT 'start')"
    )
    connection.execute(
        "INSERT INTO user_answers (user_id, income, current_step) VALUES (777, 42000.01, 'complete')"
    )
    connection.commit()
    connection.close()

    storage.init_db()
    # A second startup must recognize the migrated schema and preserve its rows.
    storage.init_db()

    assert storage.get_user(777) == UserAnswers(
        user_id=777, income=42_000.01, current_step="complete"
    )
    storage.save_progress(UserAnswers(user_id=777, income=43_000), "essential")
    assert storage.get_progress(777).income_kopecks == 4_300_000


def test_complete_diagnostic_atomically_replaces_profile_and_clears_progress(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    previous = UserAnswers(user_id=987, income=50_000, current_step="complete")
    storage.save_user(previous)
    storage.save_progress(
        UserAnswers(user_id=987, income=60_000, essential_expenses=20_000),
        "discretionary",
    )

    completed = UserAnswers(
        user_id=987,
        income=80_000,
        essential_expenses=25_000,
        income_stability="нестабильный",
        current_step="complete",
    )
    storage.complete_diagnostic(completed)

    assert storage.get_user(987) == completed
    assert storage.get_progress(987) is None


def test_complete_diagnostic_rolls_back_profile_if_progress_cleanup_fails(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    previous = UserAnswers(user_id=6543, income=40_000, current_step="complete")
    storage.save_user(previous)
    storage.save_progress(UserAnswers(user_id=6543, income=70_000), "debt")

    original_get_db = storage.get_db

    class FailingConnection:
        def __init__(self, conn):
            self.conn = conn
            self.row_factory = conn.row_factory

        def execute(self, query, params=()):
            if query.startswith("DELETE FROM diagnostic_progress"):
                raise sqlite3.OperationalError("simulated cleanup failure")
            return self.conn.execute(query, params)

        def commit(self):
            self.conn.commit()

        def close(self):
            self.conn.close()

    from contextlib import contextmanager

    @contextmanager
    def failing_get_db():
        conn = sqlite3.connect(storage.DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield FailingConnection(conn)
        finally:
            conn.close()

    monkeypatch.setattr(storage, "get_db", failing_get_db)
    try:
        storage.complete_diagnostic(
            UserAnswers(user_id=6543, income=99_000, current_step="complete")
        )
        assert False, "Expected the simulated cleanup failure"
    except sqlite3.OperationalError:
        pass

    monkeypatch.setattr(storage, "get_db", original_get_db)
    assert storage.get_user(6543) == previous
    assert storage.get_progress(6543).income == 70_000


def test_corrupt_progress_json_raises_specific_error_without_deleting_row(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (4321, "{broken json", "income"),
        )
        conn.commit()

    try:
        storage.get_progress(4321)
        assert False, "Expected ProgressDataError"
    except storage.ProgressDataError:
        pass

    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT answers_json FROM diagnostic_progress WHERE user_id = ?",
            (4321,),
        ).fetchone()
    assert row is not None
    assert row["answers_json"] == "{broken json"


def test_progress_with_mismatched_user_id_is_rejected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (111, '{"user_id": 222}', "income"),
        )
        conn.commit()

    try:
        storage.get_progress(111)
        assert False, "Expected ProgressDataError"
    except storage.ProgressDataError:
        pass



def test_progress_rejects_invalid_financial_field_types_and_values(tmp_path, monkeypatch):
    import json

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    valid = {
        "user_id": 700,
        "income": 70_000,
        "essential_expenses": 20_000,
        "discretionary_expenses": 5_000,
        "debt_payment": 10_000,
        "savings": 15_000,
        "has_overdue": False,
        "tracks_expenses": True,
        "has_budget": True,
        "impulse_spending": False,
        "income_stability": "нестабильный",
    }
    invalid_payloads = []
    for field, value in [
        ("income", "70000"),
        ("income", 10 ** 1000),
        ("essential_expenses", True),
        ("discretionary_expenses", -1),
        ("debt_payment", float("inf")),
        ("savings", float("nan")),
        ("has_overdue", 0),
        ("tracks_expenses", "yes"),
        ("has_budget", 1),
        ("impulse_spending", None),
        ("income_stability", "sometimes"),
        ("user_id", True),
    ]:
        invalid = dict(valid)
        invalid["user_id"] = 700 + len(invalid_payloads)
        invalid[field] = value
        invalid_payloads.append(invalid)

    for index, payload in enumerate(invalid_payloads):
        user_id = payload["user_id"]
        with storage.get_db() as conn:
            conn.execute(
                "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
                "VALUES (?, ?, ?)",
                (user_id, json.dumps(payload), "income"),
            )
            conn.commit()

        try:
            storage.get_progress(user_id)
            assert False, f"Expected invalid progress to be rejected: {payload}"
        except storage.ProgressDataError:
            pass

        with storage.get_db() as conn:
            row = conn.execute(
                "SELECT user_id FROM diagnostic_progress WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        assert row is not None


def test_version_two_progress_rejects_float_money_values(tmp_path, monkeypatch):
    import json

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    payload = {
        "schema_version": 2,
        "user_id": 448,
        "income_kopecks": 7_000_000.0,
        "essential_expenses_kopecks": 2_000_000,
        "discretionary_expenses_kopecks": 0,
        "debt_payment_kopecks": 0,
        "savings_kopecks": 0,
        "has_overdue": False,
        "tracks_expenses": False,
        "has_budget": False,
        "impulse_spending": False,
        "income_stability": "stable",
        "current_step": "essential",
    }
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (448, json.dumps(payload), "essential"),
        )
        conn.commit()

    try:
        storage.get_progress(448)
        assert False, "Version 2 must reject float-valued money fields"
    except storage.ProgressDataError:
        pass


def test_progress_rejects_invalid_last_message_id_without_deleting_row(
    tmp_path, monkeypatch
):
    import json
    import pytest

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    answers = UserAnswers(user_id=452, current_step="income")
    storage.save_progress(answers, "income", 123)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (452,),
        ).fetchone()
        payload = json.loads(row["answers_json"])
        payload["last_message_id"] = True
        raw_json = json.dumps(payload)
        conn.execute(
            "UPDATE diagnostic_progress SET answers_json=? WHERE user_id=?",
            (raw_json, 452),
        )
        conn.commit()

    with pytest.raises(storage.ProgressDataError, match="invalid"):
        storage.get_progress(452)

    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (452,),
        ).fetchone()
    assert row["answers_json"] == raw_json


def test_progress_persists_last_telegram_message_id_without_adding_it_to_answers(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    storage.init_db()
    answers = UserAnswers(user_id=451, income=50_000, current_step="essential")

    storage.save_progress(answers, "essential", 987654)
    restored = storage.get_progress(451)

    assert restored == answers
    assert restored.last_message_id == 987654
    assert "last_message_id" not in answers.__dict__
    assert "last_message_id" not in __import__("dataclasses").asdict(restored)


def test_progress_rejects_mismatched_json_and_database_steps_without_deleting_row(
    tmp_path, monkeypatch
):
    import json
    import pytest

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    payload = {
        "schema_version": 2,
        "user_id": 449,
        "income_kopecks": 5_000_000,
        "essential_expenses_kopecks": 1_000_000,
        "discretionary_expenses_kopecks": 0,
        "debt_payment_kopecks": 0,
        "savings_kopecks": 0,
        "has_overdue": False,
        "tracks_expenses": False,
        "has_budget": False,
        "impulse_spending": False,
        "income_stability": "stable",
        "current_step": "income",
    }
    raw_json = json.dumps(payload)
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (449, raw_json, "essential"),
        )
        conn.commit()

    with pytest.raises(storage.ProgressDataError, match="Saved diagnostic progress is invalid"):
        storage.get_progress(449)

    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT answers_json, current_step FROM diagnostic_progress WHERE user_id=?",
            (449,),
        ).fetchone()
    assert row["answers_json"] == raw_json
    assert row["current_step"] == "essential"


def test_progress_rejects_unsupported_database_step_without_deleting_row(
    tmp_path, monkeypatch
):
    import json
    import pytest

    monkeypatch.chdir(tmp_path)
    storage.init_db()
    payload = {
        "schema_version": 2,
        "user_id": 450,
        "income_kopecks": 5_000_000,
        "essential_expenses_kopecks": 1_000_000,
        "discretionary_expenses_kopecks": 0,
        "debt_payment_kopecks": 0,
        "savings_kopecks": 0,
        "has_overdue": False,
        "tracks_expenses": False,
        "has_budget": False,
        "impulse_spending": False,
        "income_stability": "stable",
        "current_step": "income",
    }
    raw_json = json.dumps(payload)
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (450, raw_json, "unknown-step"),
        )
        conn.commit()

    with pytest.raises(storage.ProgressDataError, match="Saved diagnostic progress is invalid"):
        storage.get_progress(450)

    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT answers_json, current_step FROM diagnostic_progress WHERE user_id=?",
            (450,),
        ).fetchone()
    assert row["answers_json"] == raw_json
    assert row["current_step"] == "unknown-step"


def test_progress_accepts_all_supported_income_stability_variants(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage.init_db()

    for index, stability in enumerate(
        ("stable", "unstable", "стабильный", "нестабильный", "нестабильная", " НЕСТАБИЛЬНАЯ "),
        start=1,
    ):
        answers = UserAnswers(user_id=9000 + index, income_stability=stability)
        storage.save_progress(answers, "stability")
        restored = storage.get_progress(9000 + index)
        assert restored is not None
        assert restored.income_stability == stability


def test_sqlite_migration_refuses_table_level_unique_constraints_without_data_loss(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALLOW_LEGACY_MONEY_MIGRATION", "1")
    connection = sqlite3.connect("users_data.db")
    connection.execute(
        "CREATE TABLE user_answers ("
        "user_id INTEGER PRIMARY KEY, income REAL UNIQUE DEFAULT 0, "
        "essential_expenses REAL DEFAULT 0, discretionary_expenses REAL DEFAULT 0, "
        "debt_payment REAL DEFAULT 0, savings REAL DEFAULT 0, "
        "has_overdue INTEGER DEFAULT 0, tracks_expenses INTEGER DEFAULT 0, "
        "has_budget INTEGER DEFAULT 0, impulse_spending INTEGER DEFAULT 0, "
        "income_stability TEXT DEFAULT 'stable', current_step TEXT DEFAULT 'start')"
    )
    connection.execute(
        "INSERT INTO user_answers (user_id, income, current_step) "
        "VALUES (779, 42000.01, 'complete')"
    )
    connection.commit()
    connection.close()

    try:
        storage.init_db()
        assert False, "Expected migration to reject an implicit UNIQUE index"
    except storage.StorageError as exc:
        assert "implicit unique constraints" in str(exc)

    connection = sqlite3.connect("users_data.db")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(user_answers)")}
    row = connection.execute(
        "SELECT income FROM user_answers WHERE user_id = 779"
    ).fetchone()
    indexes = connection.execute("PRAGMA index_list('user_answers')").fetchall()
    connection.close()

    assert "income" in columns
    assert "income_kopecks" not in columns
    assert row == (42000.01,)
    assert any(index[2] == 1 for index in indexes)
