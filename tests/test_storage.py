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
