"""Deterministic, privacy-conscious financial planning helpers.

All monetary inputs and outputs are integer kopecks. These functions do not
persist data, call an AI provider, assume investment returns, or give credit
or investment recommendations.
"""
from dataclasses import dataclass
from typing import Iterable

from models import MAX_MONEY_KOPECKS


@dataclass(frozen=True)
class ExpenseItem:
    category: str
    amount_kopecks: int


@dataclass(frozen=True)
class ExpenseCategoryResult:
    category: str
    amount_kopecks: int
    share_percent: int | None


@dataclass(frozen=True)
class ExpenseAnalysis:
    total_kopecks: int
    categories: tuple[ExpenseCategoryResult, ...]
    largest_category: str | None


@dataclass(frozen=True)
class SavingsScenario:
    target_kopecks: int
    current_kopecks: int
    monthly_contribution_kopecks: int
    remaining_kopecks: int
    months_to_goal: int | None
    required_monthly_kopecks: int | None


def _money(value: int, field: str) -> int:
    if type(value) is not int or value < 0 or value > MAX_MONEY_KOPECKS:
        raise ValueError(f"{field} must be a bounded non-negative integer kopeck value")
    return value


def analyze_expenses(
    items: Iterable[ExpenseItem],
    *,
    expected_total_kopecks: int | None = None,
) -> ExpenseAnalysis:
    """Summarize user-entered expense categories without judging necessity.

    Categories are caller-defined labels. Duplicate labels are rejected rather
    than silently merged. If an aggregate is supplied, the breakdown must
    reconcile exactly before results are returned.
    """
    normalized = []
    seen = set()
    total = 0
    for item in items:
        if not isinstance(item, ExpenseItem):
            raise ValueError("Each expense entry must be an ExpenseItem")
        if not isinstance(item.category, str) or not item.category.strip():
            raise ValueError("Expense category must be a non-empty label")
        category = item.category.strip()
        key = category.casefold()
        if key in seen:
            raise ValueError("Expense categories must be unique")
        seen.add(key)
        amount = _money(item.amount_kopecks, "amount_kopecks")
        total += amount
        if total > MAX_MONEY_KOPECKS:
            raise ValueError("Expense total exceeds the supported money range")
        normalized.append((category, amount))

    if not normalized:
        raise ValueError("At least one expense category is required")
    if expected_total_kopecks is not None:
        expected = _money(expected_total_kopecks, "expected_total_kopecks")
        if total != expected:
            raise ValueError("Category amounts do not match the reported expense total")

    ordered = sorted(normalized, key=lambda pair: (-pair[1], pair[0].casefold()))
    results = tuple(
        ExpenseCategoryResult(
            category=category,
            amount_kopecks=amount,
            share_percent=(amount * 100 + total // 2) // total if total else None,
        )
        for category, amount in ordered
    )
    largest = ordered[0][0] if total and ordered else None
    return ExpenseAnalysis(total, results, largest)


def calculate_savings_scenario(
    *,
    target_kopecks: int,
    current_kopecks: int,
    monthly_contribution_kopecks: int,
    horizon_months: int | None = None,
) -> SavingsScenario:
    """Calculate a no-interest savings path; no investment return is assumed.

    months_to_goal is None when the contribution is zero and the goal is not
    already met. required_monthly_kopecks is returned only when a horizon is
    explicitly supplied by the user.
    """
    target = _money(target_kopecks, "target_kopecks")
    current = _money(current_kopecks, "current_kopecks")
    contribution = _money(monthly_contribution_kopecks, "monthly_contribution_kopecks")
    if horizon_months is not None and (
        type(horizon_months) is not int or not 1 <= horizon_months <= 1200
    ):
        raise ValueError("horizon_months must be an integer from 1 to 1200")

    remaining = max(0, target - current)
    if remaining == 0:
        months = 0
    elif contribution == 0:
        months = None
    else:
        months = (remaining + contribution - 1) // contribution

    required = None
    if horizon_months is not None:
        required = (remaining + horizon_months - 1) // horizon_months

    return SavingsScenario(
        target_kopecks=target,
        current_kopecks=current,
        monthly_contribution_kopecks=contribution,
        remaining_kopecks=remaining,
        months_to_goal=months,
        required_monthly_kopecks=required,
    )
