import pytest

from financial_tools import (
    ExpenseItem,
    analyze_expenses,
    calculate_savings_scenario,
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
