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


def test_init_db_preserves_existing_user_data_and_adds_progress_table(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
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
        "INSERT INTO user_answers (user_id, income, current_step) VALUES (777, 42000, 'complete')"
    )
    connection.commit()
    connection.close()

    storage.init_db()

    assert storage.get_user(777) == UserAnswers(
        user_id=777, income=42_000, current_step="complete"
    )
    storage.save_progress(UserAnswers(user_id=777, income=43_000), "essential")
    assert storage.get_progress(777).income == 43_000
