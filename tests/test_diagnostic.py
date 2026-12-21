from diagnostic import diagnose
from models import UserAnswers


def base(**overrides):
    data = {
        "user_id": 1,
        "income": 100000,
        "essential_expenses": 50000,
        "discretionary_expenses": 10000,
        "debt_payment": 10000,
        "savings": 100000,
        "has_overdue": False,
        "tracks_expenses": True,
        "has_budget": True,
        "impulse_spending": False,
        "income_stability": "stable",
    }
    data.update(overrides)
    return UserAnswers(**data)


def test_healthy_profile_has_low_risk():
    result = diagnose(base())

    assert result.balance == 30000
    assert result.level == "low"
    assert result.debt_ratio == 0.1
    assert result.findings == []
    assert 1 <= len(result.plan) <= 6


def test_negative_balance_is_detected():
    result = diagnose(base(essential_expenses=80000, discretionary_expenses=30000))

    assert any(item.code == "negative_balance" for item in result.findings)
    assert result.balance < 0


def test_high_debt_and_overdue_raise_risk():
    result = diagnose(
        base(debt_payment=60000, has_overdue=True, savings=0)
    )
    codes = {item.code for item in result.findings}

    assert "high_debt" in codes
    assert "overdue" in codes
    assert result.level == "high"


def test_no_tracking_budget_and_impulse_are_detected():
    result = diagnose(
        base(tracks_expenses=False, has_budget=False, impulse_spending=True)
    )
    codes = {item.code for item in result.findings}

    assert {"no_tracking", "no_budget", "impulse"}.issubset(codes)


def test_income_stability_accepts_russian_answers():
    from diagnostic import normalize_income_stability

    assert normalize_income_stability("Нестабильный") == "unstable"
    assert normalize_income_stability("Стабильный") == "stable"


def test_risk_level_labels_are_russian():
    from diagnostic import risk_level_label

    assert risk_level_label("low") == "Низкий"
    assert risk_level_label("medium") == "Средний"
    assert risk_level_label("high") == "Высокий"


def test_unstable_income_is_detected_after_normalization():
    from diagnostic import normalize_income_stability

    result = diagnose(base(income_stability=normalize_income_stability("Нестабильный")))

    assert any(item.code == "unstable_income" for item in result.findings)
    assert "Уровень риска:" in result.summary
