from decimal import Decimal

from diagnostic import RISK_LEVEL_LABELS, diagnose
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


def test_cash_flow_keeps_exact_kopeck_precision():
    result = diagnose(
        base(
            income=1_000.01,
            essential_expenses=100.02,
            discretionary_expenses=0.03,
            debt_payment=0.04,
            savings=500.00,
        )
    )

    assert result.balance == Decimal("899.92")


def test_debt_threshold_uses_exact_decimal_ratio():
    result = diagnose(
        base(
            income=1_000.00,
            essential_expenses=100.00,
            discretionary_expenses=100.00,
            debt_payment=300.00,
            savings=500.00,
        )
    )

    assert result.debt_ratio == Decimal('0.3')
    assert "moderate_debt" in {finding.code for finding in result.findings}
    assert "high_debt" not in {finding.code for finding in result.findings}


def test_healthy_profile_has_low_risk_and_preventive_plan():
    result = diagnose(base())
    assert result.balance == 30_000
    assert result.level == "low"
    assert result.debt_ratio == Decimal('0.1')
    assert result.findings == []
    assert result.plan
    assert len(result.plan) <= 6
    assert any("резерв" in action.lower() for action in result.plan)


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
    assert result.balance == Decimal("45000.50")
    assert "unstable_income" in {item.code for item in result.findings}
    assert result.plan
    assert any("консервативной оценки дохода" in action for action in result.plan)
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


def test_debt_thresholds_are_exact_at_fifty_percent():
    below = diagnose(
        base(
            income=1_000.00,
            essential_expenses=100.00,
            discretionary_expenses=100.00,
            debt_payment=499.99,
            savings=500.00,
        )
    )
    at_threshold = diagnose(
        base(
            income=1_000.00,
            essential_expenses=100.00,
            discretionary_expenses=100.00,
            debt_payment=500.00,
            savings=500.00,
        )
    )

    assert "high_debt" not in {finding.code for finding in below.findings}
    assert "high_debt" in {finding.code for finding in at_threshold.findings}


def test_reserve_quarter_month_threshold_is_exact():
    below = diagnose(
        base(
            income=1_000.00,
            essential_expenses=100.00,
            discretionary_expenses=0,
            debt_payment=0,
            savings=24.99,
        )
    )
    at_threshold = diagnose(
        base(
            income=1_000.00,
            essential_expenses=100.00,
            discretionary_expenses=0,
            debt_payment=0,
            savings=25.00,
        )
    )

    assert "no_reserve" in {finding.code for finding in below.findings}
    assert "no_reserve" not in {finding.code for finding in at_threshold.findings}
    assert "small_reserve" in {finding.code for finding in at_threshold.findings}


def test_unstable_income_in_russian_is_detected():
    result = diagnose(base(income_stability="нестабильный"))
    assert "unstable_income" in {item.code for item in result.findings}


def test_no_tracking_budget_and_impulse_are_detected():
    result = diagnose(
        base(tracks_expenses=False, has_budget=False, impulse_spending=True)
    )
    codes = {item.code for item in result.findings}
    assert {"no_tracking", "no_budget", "impulse"}.issubset(codes)


def test_zero_income_makes_debt_ratio_not_calculable_without_debt():
    result = diagnose(base(income=0, debt_payment=0))
    assert result.debt_ratio is None


def test_zero_income_with_debt_payment_keeps_high_debt_finding():
    result = diagnose(base(income=0, debt_payment=1))
    assert result.debt_ratio is None
    assert result.level == "high"
    debt_finding = next(item for item in result.findings if item.code == "high_debt")
    assert "нулевом доходе" in debt_finding.evidence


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



def test_zero_income_is_a_high_risk_finding_even_without_expenses():
    result = diagnose(
        base(
            income=0,
            essential_expenses=0,
            discretionary_expenses=0,
            debt_payment=0,
            savings=0,
        )
    )
    assert result.level == "high"
    assert "no_income" in {finding.code for finding in result.findings}
    assert result.plan
    assert any("источник дохода" in action for action in result.plan)


def test_overdue_actions_are_not_dropped_from_critical_plan():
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
    assert any("кредитор" in action.lower() for action in result.plan)
    assert any("просроч" in finding.title.lower() for finding in result.findings)


def test_invalid_financial_values_are_rejected():
    import math
    import pytest

    for value in (-1, float("nan"), float("inf"), -float("inf"), True, "не число"):
        with pytest.raises(ValueError):
            diagnose(base(income=value))


def test_zero_savings_and_no_debt_produce_zero_months_of_reserve():
    result = diagnose(
        base(
            savings=0,
            essential_expenses=50_000,
            debt_payment=0,
        )
    )
    assert result.reserve_months == 0
    assert "no_reserve" in {finding.code for finding in result.findings}


def test_high_debt_without_negative_balance_avoids_unconditional_restructuring_claim():
    result = diagnose(
        base(
            income=200_000,
            essential_expenses=40_000,
            discretionary_expenses=20_000,
            debt_payment=100_000,
            savings=100_000,
        )
    )
    debt_finding = next(f for f in result.findings if f.code == "high_debt")
    assert any("досрочное погашение" in action for action in debt_finding.actions)
    assert not any("изменения графика" in action for action in debt_finding.actions)



def test_short_plan_covers_cash_flow_debt_reserve_and_income_stability():
    result = diagnose(
        base(
            income=70_000,
            essential_expenses=20_000,
            discretionary_expenses=5_000,
            debt_payment=80_000,
            savings=0,
            income_stability="нестабильный",
        )
    )
    plan = [action.lower() for action in result.plan]
    assert len(plan) <= 6
    assert any("обязательные расходы" in action for action in plan)
    assert any("новые долги" in action for action in plan)
    assert any("резерв" in action for action in plan)
    assert any("консервативной оценки дохода" in action for action in plan)



def test_zero_income_remains_high_risk_even_with_large_savings():
    result = diagnose(
        base(
            income=0,
            essential_expenses=0,
            discretionary_expenses=0,
            debt_payment=0,
            savings=5_000_000,
        )
    )
    assert result.level == "high"
    assert result.risk_score >= 8
    assert result.reserve_months is None
    assert "reserve_basis_missing" in {item.code for item in result.findings}


def test_reserve_is_not_calculated_when_mandatory_expenses_are_zero():
    result = diagnose(
        base(
            income=100_000,
            essential_expenses=0,
            discretionary_expenses=20_000,
            debt_payment=0,
            savings=50_000,
        )
    )
    assert result.reserve_months is None
    finding = next(
        item for item in result.findings if item.code == "reserve_basis_missing"
    )
    assert "регулярных трат" in finding.actions[0]
    assert "no_reserve" not in {item.code for item in result.findings}


def test_reserve_is_not_calculated_from_debt_payments_without_living_costs():
    result = diagnose(
        base(
            income=100_000,
            essential_expenses=0,
            discretionary_expenses=20_000,
            debt_payment=10_000,
            savings=30_000,
        )
    )

    assert result.reserve_months is None
    finding = next(
        item for item in result.findings if item.code == "reserve_basis_missing"
    )
    assert "обязательных расходов" in finding.evidence.lower()
    assert "no_reserve" not in {item.code for item in result.findings}



def test_money_range_is_enforced_before_diagnostic_calculation():
    import pytest
    from decimal import Decimal
    from models import MAX_MONEY_KOPECKS

    with pytest.raises(ValueError, match="supported database range"):
        base(income=Decimal(MAX_MONEY_KOPECKS) / 100 + 1)

    maximum = UserAnswers(
        user_id=999,
        income_kopecks=MAX_MONEY_KOPECKS,
        essential_expenses_kopecks=MAX_MONEY_KOPECKS,
        discretionary_expenses_kopecks=0,
        debt_payment_kopecks=0,
        savings_kopecks=MAX_MONEY_KOPECKS,
    )
    result = diagnose(maximum)
    assert result.balance_kopecks == 0
    assert result.debt_ratio == Decimal(0)
    assert result.reserve_months == Decimal(1)


def test_numeric_text_is_rejected_as_financial_input():
    import pytest

    with pytest.raises(ValueError, match="numeric"):
        diagnose(base(income="100000"))


def test_non_boolean_yes_no_answers_are_rejected():
    import pytest

    for field in (
        "has_overdue",
        "tracks_expenses",
        "has_budget",
        "impulse_spending",
    ):
        with pytest.raises(ValueError, match="boolean"):
            diagnose(base(**{field: "нет"}))


def test_unknown_income_stability_is_rejected():
    import pytest

    with pytest.raises(ValueError, match="Income stability"):
        diagnose(base(income_stability="иногда"))


def test_supported_english_and_russian_stability_values_are_accepted():
    for value in ("stable", "unstable", "стабильный", "нестабильный", "нестабильная"):
        result = diagnose(base(income_stability=value))
        assert result.level in {"low", "medium", "high"}


def test_each_critical_financial_signal_prevents_low_risk_label():
    profiles = [
        base(income=50_000, essential_expenses=60_000,
             discretionary_expenses=0, debt_payment=0, savings=100_000),
        base(income=100_000, essential_expenses=10_000,
             discretionary_expenses=0, debt_payment=50_000, savings=100_000),
        base(has_overdue=True),
    ]

    for answers in profiles:
        result = diagnose(answers)
        assert result.level in {"medium", "high"}



def test_risk_level_and_summary_are_displayed_in_russian():
    assert RISK_LEVEL_LABELS == {
        "low": "низкий",
        "medium": "средний",
        "high": "высокий",
    }

    low = diagnose(base())
    medium = diagnose(base(debt_payment=50_000, discretionary_expenses=0))
    high = diagnose(base(has_overdue=True, debt_payment=60_000))

    assert "Уровень риска: низкий" in low.summary
    assert "финансовых сигналов" not in low.summary
    assert "Уровень риска: средний" in medium.summary
    assert "Уровень риска: высокий" in high.summary
    assert "Найдено финансовых сигналов:" in high.summary
    assert "Найдено проблем:" not in high.summary
    assert all(
        english_level not in result.summary
        for english_level, result in (
            ("low", low),
            ("medium", medium),
            ("high", high),
        )
    )


def test_calculated_balance_must_fit_signed_64_bit_storage():
    import pytest

    boundary = UserAnswers(
        user_id=1030,
        income_kopecks=0,
        essential_expenses_kopecks=3_000_000_000_000_000_000,
        discretionary_expenses_kopecks=3_000_000_000_000_000_000,
        debt_payment_kopecks=3_000_000_000_000_000_000,
    )
    result = diagnose(boundary)
    assert result.balance_kopecks == -9_000_000_000_000_000_000

    overflow = UserAnswers(
        user_id=1031,
        income_kopecks=0,
        essential_expenses_kopecks=3_100_000_000_000_000_000,
        discretionary_expenses_kopecks=3_100_000_000_000_000_000,
        debt_payment_kopecks=3_100_000_000_000_000_000,
    )
    with pytest.raises(ValueError, match="signed 64-bit database range"):
        diagnose(overflow)

def test_overdue_alone_gets_high_action_priority_without_overstating_total_risk():
    result = diagnose(base(has_overdue=True))

    overdue = next(item for item in result.findings if item.code == "overdue")
    assert overdue.severity == "high"
    # The overall score is cumulative; one high-priority finding does not
    # automatically mean that the whole financial profile is high risk.
    assert result.level == "medium"
    assert result.plan[0] == "Уточнить у кредиторов текущую сумму и статус задолженности"


def test_negative_cash_flow_prioritizes_stabilization_before_debt_acceleration():
    result = diagnose(
        base(
            income=100_000,
            essential_expenses=80_000,
            discretionary_expenses=30_000,
            debt_payment=10_000,
            savings=100_000,
        )
    )

    negative = next(item for item in result.findings if item.code == "negative_balance")
    assert negative.severity == "high"
    assert result.plan[0] == "В первую очередь обеспечить обязательные расходы"
    assert not any("досроч" in action.lower() for action in result.plan)
