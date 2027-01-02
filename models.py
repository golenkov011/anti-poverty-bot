from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

MAX_MONEY_KOPECKS = 9_000_000_000_000_000_000


def _rubles_to_kopecks(value) -> int:
    """Compatibility boundary: convert an exact ruble value to integer kopecks."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError("Money must be a numeric value, not text or boolean")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Money must be a valid numeric amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Money must be finite and non-negative")
    if amount > Decimal(MAX_MONEY_KOPECKS) / Decimal(100):
        raise ValueError("Money exceeds the supported database range")
    with localcontext() as context:
        context.prec = max(28, len(amount.as_tuple().digits) + 4)
        scaled = amount * 100
        if scaled != scaled.to_integral_value():
            raise ValueError("Money cannot contain fractions of a kopeck")
        return int(scaled)


@dataclass(init=False)
class UserAnswers:
    """Diagnostic answers; all *_kopecks fields are exact integer kopecks."""

    user_id: int
    income_kopecks: int
    essential_expenses_kopecks: int
    discretionary_expenses_kopecks: int
    debt_payment_kopecks: int
    savings_kopecks: int
    has_overdue: bool
    tracks_expenses: bool
    has_budget: bool
    impulse_spending: bool
    income_stability: str
    current_step: str

    def __init__(
        self,
        user_id: int,
        income_kopecks: int = 0,
        essential_expenses_kopecks: int = 0,
        discretionary_expenses_kopecks: int = 0,
        debt_payment_kopecks: int = 0,
        savings_kopecks: int = 0,
        has_overdue: bool = False,
        tracks_expenses: bool = False,
        has_budget: bool = False,
        impulse_spending: bool = False,
        income_stability: str = "stable",
        current_step: str = "start",
        *,
        income=None,
        essential_expenses=None,
        discretionary_expenses=None,
        debt_payment=None,
        savings=None,
    ):
        self.user_id = user_id
        legacy_values = {
            "income_kopecks": income,
            "essential_expenses_kopecks": essential_expenses,
            "discretionary_expenses_kopecks": discretionary_expenses,
            "debt_payment_kopecks": debt_payment,
            "savings_kopecks": savings,
        }
        values = {
            "income_kopecks": income_kopecks,
            "essential_expenses_kopecks": essential_expenses_kopecks,
            "discretionary_expenses_kopecks": discretionary_expenses_kopecks,
            "debt_payment_kopecks": debt_payment_kopecks,
            "savings_kopecks": savings_kopecks,
        }
        for field, legacy_value in legacy_values.items():
            if legacy_value is not None:
                if values[field] != 0:
                    raise ValueError(f"Specify either {field} or its ruble alias")
                values[field] = _rubles_to_kopecks(legacy_value)
        for field, value in values.items():
            if type(value) is not int or value < 0 or value > MAX_MONEY_KOPECKS:
                raise ValueError(f"{field} must be a non-negative integer kopeck value")
            setattr(self, field, value)

        self.has_overdue = has_overdue
        self.tracks_expenses = tracks_expenses
        self.has_budget = has_budget
        self.impulse_spending = impulse_spending
        self.income_stability = income_stability
        self.current_step = current_step

    # Temporary compatibility aliases for callers still expressing values in rubles.
    # Internal calculations and persistence must use *_kopecks exclusively.
    @property
    def income(self):
        return Decimal(self.income_kopecks) / 100

    @income.setter
    def income(self, value):
        self.income_kopecks = _rubles_to_kopecks(value)

    @property
    def essential_expenses(self):
        return Decimal(self.essential_expenses_kopecks) / 100

    @essential_expenses.setter
    def essential_expenses(self, value):
        self.essential_expenses_kopecks = _rubles_to_kopecks(value)

    @property
    def discretionary_expenses(self):
        return Decimal(self.discretionary_expenses_kopecks) / 100

    @discretionary_expenses.setter
    def discretionary_expenses(self, value):
        self.discretionary_expenses_kopecks = _rubles_to_kopecks(value)

    @property
    def debt_payment(self):
        return Decimal(self.debt_payment_kopecks) / 100

    @debt_payment.setter
    def debt_payment(self, value):
        self.debt_payment_kopecks = _rubles_to_kopecks(value)

    @property
    def savings(self):
        return Decimal(self.savings_kopecks) / 100

    @savings.setter
    def savings(self, value):
        self.savings_kopecks = _rubles_to_kopecks(value)
