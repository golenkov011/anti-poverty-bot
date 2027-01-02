import pytest

from financial_tools import (
    DebtItem,
    ExpenseItem,
    analyze_expenses,
    calculate_savings_scenario,
    plan_debt_repayment,
)


def test_expense_analysis_sorts_categories_and_calculates_shares():
    result = analyze_expenses(
        [
            ExpenseItem("Транспорт", 2_000),
            ExpenseItem("Продукты", 6_000),
            ExpenseItem("Связь", 2_000),
        ],
        expected_total_kopecks=10_000,
    )
    assert result.total_kopecks == 10_000
    assert result.largest_category == "Продукты"
    assert [(item.category, item.share_percent) for item in result.categories] == [
        ("Продукты", 60),
        ("Связь", 20),
        ("Транспорт", 20),
    ]


def test_expense_analysis_zero_total_has_no_fake_percentages():
    result = analyze_expenses([ExpenseItem("Жильё", 0)])
    assert result.total_kopecks == 0
    assert result.largest_category is None
    assert result.categories[0].share_percent is None


def test_expense_analysis_rejects_mismatched_aggregate():
    with pytest.raises(ValueError, match="do not match"):
        analyze_expenses(
            [ExpenseItem("Продукты", 1_000)],
            expected_total_kopecks=1_001,
        )


@pytest.mark.parametrize(
    "items",
    [
        [ExpenseItem("Еда", -1)],
        [ExpenseItem("Еда", True)],
        [ExpenseItem("Еда", 1), ExpenseItem("еда", 2)],
        [ExpenseItem(" ", 1)],
        [],
    ],
)
def test_expense_analysis_rejects_invalid_entries(items):
    with pytest.raises(ValueError):
        analyze_expenses(items)


def test_savings_scenario_calculates_months_without_interest():
    result = calculate_savings_scenario(
        target_kopecks=100_000,
        current_kopecks=25_000,
        monthly_contribution_kopecks=20_000,
        horizon_months=6,
    )
    assert result.remaining_kopecks == 75_000
    assert result.months_to_goal == 4
    assert result.required_monthly_kopecks == 12_500


def test_savings_scenario_zero_contribution_does_not_invent_a_date():
    result = calculate_savings_scenario(
        target_kopecks=100_000,
        current_kopecks=10_000,
        monthly_contribution_kopecks=0,
    )
    assert result.months_to_goal is None


def test_savings_scenario_already_reached_goal():
    result = calculate_savings_scenario(
        target_kopecks=10_000,
        current_kopecks=12_000,
        monthly_contribution_kopecks=0,
        horizon_months=3,
    )
    assert result.remaining_kopecks == 0
    assert result.months_to_goal == 0
    assert result.required_monthly_kopecks == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_kopecks": -1, "current_kopecks": 0, "monthly_contribution_kopecks": 0},
        {"target_kopecks": 1, "current_kopecks": True, "monthly_contribution_kopecks": 0},
        {"target_kopecks": 1, "current_kopecks": 0, "monthly_contribution_kopecks": -1},
        {"target_kopecks": 1, "current_kopecks": 0, "monthly_contribution_kopecks": 0, "horizon_months": 0},
        {"target_kopecks": 1, "current_kopecks": 0, "monthly_contribution_kopecks": 0, "horizon_months": True},
    ],
)
def test_savings_scenario_rejects_invalid_inputs(kwargs):
    with pytest.raises(ValueError):
        calculate_savings_scenario(**kwargs)



def test_debt_plan_blocks_extra_payments_when_cash_flow_is_negative():
    result = plan_debt_repayment(
        monthly_income_kopecks=200_000,
        essential_expenses_kopecks=120_000,
        other_fixed_expenses_kopecks=20_000,
        debts=[DebtItem("Кредит", 500_000, 70_000, 1800)],
        requested_extra_payment_kopecks=10_000,
    )
    assert result.monthly_surplus_after_minimums_kopecks == -10_000
    assert result.safe_extra_payment_limit_kopecks == 0
    assert result.status == "cash_flow_deficit"


def test_debt_plan_does_not_invent_extra_payment_when_no_surplus():
    result = plan_debt_repayment(
        monthly_income_kopecks=250_000,
        essential_expenses_kopecks=150_000,
        other_fixed_expenses_kopecks=20_000,
        debts=[DebtItem("Кредит", 500_000, 80_000)],
    )
    assert result.monthly_surplus_after_minimums_kopecks == 0
    assert result.safe_extra_payment_limit_kopecks == 0
    assert result.status == "no_surplus"


def test_debt_plan_caps_user_extra_payment_at_real_surplus():
    result = plan_debt_repayment(
        monthly_income_kopecks=300_000,
        essential_expenses_kopecks=150_000,
        other_fixed_expenses_kopecks=20_000,
        debts=[DebtItem("Кредит", 500_000, 50_000)],
        requested_extra_payment_kopecks=100_000,
    )
    assert result.monthly_surplus_after_minimums_kopecks == 80_000
    assert result.safe_extra_payment_limit_kopecks == 80_000
    assert result.status == "surplus_available"


def test_debt_plan_prioritizes_overdue_then_highest_rate_for_avalanche():
    debts = [
        DebtItem("Низкая ставка", 200_000, 10_000, 900),
        DebtItem("Просрочка", 500_000, 20_000, 500, overdue=True),
        DebtItem("Высокая ставка", 100_000, 5_000, 2400),
    ]
    result = plan_debt_repayment(
        monthly_income_kopecks=500_000,
        essential_expenses_kopecks=100_000,
        other_fixed_expenses_kopecks=20_000,
        debts=debts,
        strategy="avalanche",
    )
    assert result.priority_order == ("Просрочка", "Высокая ставка", "Низкая ставка")
    assert result.safe_extra_payment_limit_kopecks == 0


def test_debt_plan_snowball_orders_smallest_balance_after_overdue():
    debts = [
        DebtItem("Большой", 900_000, 20_000),
        DebtItem("Маленький", 100_000, 5_000),
        DebtItem("Просрочка", 700_000, 10_000, overdue=True),
    ]
    result = plan_debt_repayment(
        monthly_income_kopecks=500_000,
        essential_expenses_kopecks=100_000,
        other_fixed_expenses_kopecks=20_000,
        debts=debts,
        strategy="snowball",
    )
    assert result.priority_order == ("Просрочка", "Маленький", "Большой")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"monthly_income_kopecks": -1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": [DebtItem("A", 1, 0)]},
        {"monthly_income_kopecks": 1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": []},
        {"monthly_income_kopecks": 1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": [DebtItem("A", 1, 0, overdue=1)]},
        {"monthly_income_kopecks": 1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": [DebtItem("A", 1, 0, 100001)]},
        {"monthly_income_kopecks": 1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": [DebtItem("A", 1, 0), DebtItem("a", 1, 0)]},
        {"monthly_income_kopecks": 1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": [DebtItem(str(i), 1, 0) for i in range(13)]},
        {"monthly_income_kopecks": 1, "essential_expenses_kopecks": 0, "other_fixed_expenses_kopecks": 0, "debts": [DebtItem("A", 1, 0)], "strategy": []},
    ],
)
def test_debt_plan_rejects_invalid_inputs(kwargs):
    with pytest.raises(ValueError):
        plan_debt_repayment(**kwargs)
