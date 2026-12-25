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




@dataclass(frozen=True)
class DebtItem:
    name: str
    balance_kopecks: int
    minimum_payment_kopecks: int
    annual_rate_bps: int | None = None
    overdue: bool = False


@dataclass(frozen=True)
class DebtRepaymentPlan:
    monthly_surplus_after_minimums_kopecks: int
    total_debt_kopecks: int
    total_minimum_payments_kopecks: int
    requested_extra_payment_kopecks: int | None
    safe_extra_payment_limit_kopecks: int
    status: str
    priority_order: tuple[str, ...]


def plan_debt_repayment(
    *,
    monthly_income_kopecks: int,
    essential_expenses_kopecks: int,
    other_fixed_expenses_kopecks: int,
    debts: Iterable[DebtItem],
    strategy: str = "avalanche",
    requested_extra_payment_kopecks: int | None = None,
) -> DebtRepaymentPlan:
    """Calculate cash-flow capacity and a transparent debt priority order.

    This does not estimate payoff dates or interest savings. Minimum payments
    and essential/fixed expenses are protected first. An extra payment is
    capped by positive remaining cash flow and is zero unless the user
    explicitly supplies an extra-payment amount.
    """
    income = _money(monthly_income_kopecks, "monthly_income_kopecks")
    essential = _money(essential_expenses_kopecks, "essential_expenses_kopecks")
    fixed = _money(other_fixed_expenses_kopecks, "other_fixed_expenses_kopecks")
    if not isinstance(strategy, str) or strategy not in {"avalanche", "snowball"}:
        raise ValueError("strategy must be avalanche or snowball")
    if requested_extra_payment_kopecks is not None:
        requested = _money(requested_extra_payment_kopecks, "requested_extra_payment_kopecks")
    else:
        requested = None

    normalized = []
    seen = set()
    total_balance = 0
    total_minimums = 0
    for debt in debts:
        if not isinstance(debt, DebtItem):
            raise ValueError("Each debt must be a DebtItem")
        if not isinstance(debt.name, str) or not 1 <= len(debt.name.strip()) <= 60:
            raise ValueError("Debt name must be a non-empty label")
        key = debt.name.strip().casefold()
        if key in seen:
            raise ValueError("Debt names must be unique")
        seen.add(key)
        balance = _money(debt.balance_kopecks, "balance_kopecks")
        minimum = _money(debt.minimum_payment_kopecks, "minimum_payment_kopecks")
        if debt.annual_rate_bps is not None and (
            type(debt.annual_rate_bps) is not int or not 0 <= debt.annual_rate_bps <= 100_000
        ):
            raise ValueError("annual_rate_bps must be from 0 to 100000")
        if type(debt.overdue) is not bool:
            raise ValueError("overdue must be a boolean")
        total_balance += balance
        total_minimums += minimum
        if total_balance > MAX_MONEY_KOPECKS or total_minimums > MAX_MONEY_KOPECKS:
            raise ValueError("Debt totals exceed the supported money range")
        normalized.append(debt)
        if len(normalized) > 12:
            raise ValueError("At most 12 debts are supported")

    if not normalized:
        raise ValueError("At least one debt is required")

    surplus = income - essential - fixed - total_minimums
    if surplus < 0:
        status = "cash_flow_deficit"
        safe_extra = 0
    elif surplus == 0:
        status = "no_surplus"
        safe_extra = 0
    else:
        status = "surplus_available"
        safe_extra = min(surplus, requested) if requested is not None else 0

    if strategy == "avalanche":
        ordered = sorted(
            normalized,
            key=lambda d: (
                not d.overdue,
                d.annual_rate_bps is None,
                -(d.annual_rate_bps or 0),
                d.balance_kopecks,
                d.name.casefold(),
            ),
        )
    else:
        ordered = sorted(
            normalized,
            key=lambda d: (
                not d.overdue,
                d.balance_kopecks,
                d.name.casefold(),
            ),
        )

    return DebtRepaymentPlan(
        monthly_surplus_after_minimums_kopecks=surplus,
        total_debt_kopecks=total_balance,
        total_minimum_payments_kopecks=total_minimums,
        requested_extra_payment_kopecks=requested,
        safe_extra_payment_limit_kopecks=safe_extra,
        status=status,
        priority_order=tuple(d.name.strip() for d in ordered),
    )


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
