from diagnostic import diagnose
from models import UserAnswers


def test_result_contains_actionable_plan():
    answers = UserAnswers(
        user_id=1,
        income=80_000,
        essential_expenses=60_000,
        discretionary_expenses=15_000,
        debt_payment=10_000,
        savings=5_000,
        has_overdue=False,
        tracks_expenses=False,
        has_budget=False,
        impulse_spending=True,
        income_stability="нестабильный",
    )
    result = diagnose(answers)

    assert len(result.findings) >= 3
    assert 1 <= len(result.plan) <= 6
    assert all(isinstance(action, str) and action for action in result.plan)
