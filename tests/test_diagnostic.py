from diagnostic import diagnose
from models import UserAnswers


def base(**overrides):
    data = dict(
        user_id=1,
        income=100_000,
        essential_expenses=50_000,
        discretionary_expenses=10_000,
        debt_payment=10_000,
        savings=100_000,
        has_overdue=False,
        tracks_expenses=True,
        has_budget=True,
        impulse_spending=False,
        income_stability="стабильный",
    )
    data.update(overrides)
    return UserAnswers(**data)


def test_healthy_profile_has_low_risk():
    result = diagnose(base())
    assert result.balance == 30_000
    assert result.level == "low"
    assert result.debt_ratio == 0.1
    assert result.findings == []


def test_unstable_income_in_low_risk_profile_still_has_action_plan():
    result = diagnose(
        base(
            income=100_000.50,
            essential_expenses=30_000,
            discretionary_expenses=10_000,
            debt_payment=15_000,
            savings=50_000,
            income_stability="нестабильный",
        )
    )
    assert result.level == "low"
    assert result.balance == 45_000.50
    assert "unstable_income" in {item.code for item in result.findings}
    assert result.plan
    assert any("консервативной оценке дохода" in action for action in result.plan)
    assert any("обязательные платежи" in action for action in result.plan)


def test_negative_balance_is_detected():
    result = diagnose(base(essential_expenses=80_000, discretionary_expenses=30_000))
    assert any(item.code == "negative_balance" for item in result.findings)
    assert result.balance < 0


def test_high_debt_and_overdue_raise_risk():
    result = diagnose(base(debt_payment=60_000, has_overdue=True, savings=0))
    codes = {item.code for item in result.findings}
    assert "high_debt" in codes
    assert "overdue" in codes
    assert result.level == "high"


def test_unstable_income_in_russian_is_detected():
    result = diagnose(base(income_stability="нестабильный"))
    assert "unstable_income" in {item.code for item in result.findings}


def test_no_tracking_budget_and_impulse_are_detected():
    result = diagnose(
        base(tracks_expenses=False, has_budget=False, impulse_spending=True)
    )
    codes = {item.code for item in result.findings}
    assert {"no_tracking", "no_budget", "impulse"}.issubset(codes)


def test_zero_income_without_debt_has_zero_debt_ratio():
    result = diagnose(base(income=0, debt_payment=0))
    assert result.debt_ratio == 0


def test_zero_income_with_debt_payment_has_maximum_debt_ratio():
    result = diagnose(base(income=0, debt_payment=1))
    assert result.debt_ratio == 1


def test_negative_cash_flow_does_not_recommend_accelerated_debt_payment():
    result = diagnose(
        base(income=70_000, essential_expenses=20_000,
             discretionary_expenses=5_000, debt_payment=80_000,
             savings=15_000, income_stability="нестабильный")
    )
    actions = [action.lower() for action in result.plan]
    assert result.balance == -35_000
    assert not any("досроч" in action for action in actions)
    assert any("кредитор" in action for action in actions)


def test_action_plan_is_limited_and_has_no_duplicates():
    result = diagnose(
        base(
            income=50_000,
            essential_expenses=40_000,
            discretionary_expenses=20_000,
            debt_payment=30_000,
            savings=0,
            has_overdue=True,
            tracks_expenses=False,
            has_budget=False,
            impulse_spending=True,
            income_stability="нестабильный",
        )
    )
    assert 1 <= len(result.plan) <= 6
    assert len(result.plan) == len(set(result.plan))
