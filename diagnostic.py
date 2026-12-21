from dataclasses import dataclass
import math
from typing import List, Optional

from models import UserAnswers

RISK_LEVEL_LABELS = {
    "low": "низкий",
    "medium": "средний",
    "high": "высокий",
}


@dataclass
class Finding:
    code: str
    title: str
    severity: str
    evidence: str
    actions: List[str]


@dataclass
class DiagnosticResult:
    balance: float
    debt_ratio: Optional[float]
    reserve_months: Optional[float]
    risk_score: int
    level: str
    findings: List[Finding]
    summary: str
    plan: List[str]


def _validate_money(value: float) -> float:
    """Validate financial inputs; never let invalid values corrupt risk calculations."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Financial values must be numeric, not boolean or text")
    try:
        amount = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Financial values must be numeric") from exc
    if not math.isfinite(amount) or amount < 0:
        raise ValueError("Financial values must be finite and non-negative")
    return amount


def diagnose(answers: UserAnswers) -> DiagnosticResult:
    income = _validate_money(answers.income)
    essential = _validate_money(answers.essential_expenses)
    discretionary = _validate_money(answers.discretionary_expenses)
    debt_payment = _validate_money(answers.debt_payment)
    savings = _validate_money(answers.savings)

    boolean_fields = (
        answers.has_overdue,
        answers.tracks_expenses,
        answers.has_budget,
        answers.impulse_spending,
    )
    if any(type(value) is not bool for value in boolean_fields):
        raise ValueError("Diagnostic yes/no answers must be boolean")

    stability = str(answers.income_stability).strip().casefold()
    if stability not in {"stable", "unstable", "стабильный", "нестабильный", "нестабильная"}:
        raise ValueError("Income stability must be a supported stable/unstable value")

    balance = income - essential - discretionary - debt_payment
    # A debt burden percentage is undefined when monthly income is zero.
    debt_ratio = debt_payment / income if income > 0 else None
    # A reserve estimate needs verified essential living costs.
    # Debt payments alone are not a sufficient basis for estimating runway.
    reserve_base = essential + debt_payment
    reserve_months = savings / reserve_base if essential > 0 else None

    derived_values = (balance, reserve_base)
    if debt_ratio is not None:
        derived_values += (debt_ratio,)
    if not all(math.isfinite(value) for value in derived_values):
        raise ValueError("Financial values exceed the supported calculation range")
    if reserve_months is not None and not math.isfinite(reserve_months):
        raise ValueError("Calculated reserve is outside the supported numeric range")

    findings: List[Finding] = []
    score = 0

    if income <= 0:
        score += 8
        findings.append(
            Finding(
                "no_income",
                "Нет подтверждённого ежемесячного дохода",
                "high",
                "Указанный ежемесячный доход равен нулю",
                [
                    "Определить ближайший доступный источник дохода и сроки его поступления",
                    "До появления дохода приоритизировать жильё, питание и другие жизненно важные расходы",
                ],
            )
        )

    if balance < 0:
        score += 4
        findings.append(
            Finding(
                "negative_balance",
                "Расходы выше доходов",
                "high",
                f"Баланс: {balance:,.0f}",
                [
                    "В первую очередь обеспечить обязательные расходы",
                    "Разделить расходы на обязательные и временно сокращаемые",
                    "Найти безопасную статью для сокращения расходов",
                ],
            )
        )

    if income <= 0 and debt_payment > 0:
        score += 4
        findings.append(
            Finding(
                "high_debt",
                "Высокая долговая нагрузка",
                "high",
                "Есть обязательные платежи по долгам при нулевом доходе",
                [
                    "Не брать новые долги",
                    "Связаться с кредиторами и уточнить варианты изменения графика платежей",
                    "Составить список долгов, ставок и обязательных платежей",
                ],
            )
        )
    elif debt_ratio is not None and debt_ratio >= 0.5:
        score += 4
        if balance < 0:
            debt_actions = [
                "Не брать новые долги",
                "Связаться с кредиторами и уточнить варианты изменения графика платежей",
                "Составить список долгов, ставок и обязательных платежей",
            ]
        else:
            debt_actions = [
                "Не брать новые долги",
                "Составить список долгов, ставок и обязательных платежей",
                "Оценить досрочное погашение только без ущерба обязательным расходам и резерву",
            ]
        findings.append(
            Finding(
                "high_debt",
                "Высокая долговая нагрузка",
                "high",
                f"Платежи по долгам: {debt_ratio:.0%} дохода",
                debt_actions,
            )
        )
    elif debt_ratio is not None and debt_ratio >= 0.3:
        score += 2
        findings.append(
            Finding(
                "moderate_debt",
                "Заметная долговая нагрузка",
                "medium",
                f"Платежи по долгам: {debt_ratio:.0%} дохода",
                [
                    "Не наращивать долговые платежи за счёт обязательных расходов",
                    "Сравнить процентные ставки и полную стоимость долгов",
                ],
            )
        )

    if answers.has_overdue:
        score += 4
        findings.append(
            Finding(
                "overdue",
                "Есть просрочки",
                "high",
                "Пользователь указал просроченные платежи",
                [
                    "Уточнить у кредиторов текущую сумму и статус задолженности",
                    "Связаться с кредиторами и запросить доступные варианты урегулирования",
                    "Не брать новый долг для закрытия старого без расчёта полной стоимости",
                ],
            )
        )

    if not answers.tracks_expenses:
        score += 2
        findings.append(
            Finding(
                "no_tracking",
                "Нет учёта расходов",
                "medium",
                "Расходы не фиксируются",
                [
                    "14 дней фиксировать каждый расход",
                    "Разделить расходы на обязательные и необязательные",
                ],
            )
        )

    if not answers.has_budget:
        score += 1
        findings.append(
            Finding(
                "no_budget",
                "Нет бюджета",
                "low",
                "Нет месячного плана",
                ["Составить простой план обязательных расходов на месяц"],
            )
        )

    if answers.impulse_spending:
        score += 2
        findings.append(
            Finding(
                "impulse",
                "Импульсивные покупки",
                "medium",
                "Покупки иногда совершаются без плана",
                [
                    "Ввести паузу перед необязательными покупками",
                    "Отмечать обстоятельства и эмоции, сопровождающие незапланированные траты",
                ],
            )
        )

    if reserve_months is None:
        findings.append(
            Finding(
                "reserve_basis_missing",
                "Не удалось оценить срок финансового резерва",
                "low",
                "Сумма обязательных расходов не указана или равна нулю",
                [
                    "Проверить, что в обязательные расходы включены жильё, питание, транспорт и другие регулярных трат"
                ],
            )
        )
    elif reserve_months < 0.25:
        score += 2
        reserve_actions = (
            ["Сначала стабилизировать ежемесячный баланс; затем формировать небольшой резерв"]
            if balance < 0
            else ["Начать формировать небольшой доступный резерв регулярными посильными суммами"]
        )
        findings.append(
            Finding(
                "no_reserve",
                "Почти нет финансового резерва",
                "medium",
                f"Резерв: {reserve_months:.1f} мес.",
                reserve_actions,
            )
        )
    elif reserve_months < 1:
        score += 1
        reserve_actions = (
            ["После устранения ежемесячного дефицита постепенно пополнять резерв"]
            if balance < 0
            else ["Определить цель резерва и пополнять его посильными суммами"]
        )
        findings.append(
            Finding(
                "small_reserve",
                "Небольшой финансовый резерв",
                "low",
                f"Резерв: {reserve_months:.1f} мес.",
                reserve_actions,
            )
        )

    if stability in {"unstable", "нестабильный", "нестабильная"}:
        score += 1
        findings.append(
            Finding(
                "unstable_income",
                "Нестабильный доход",
                "medium",
                "Доход нестабилен",
                [
                    "Планировать расходы по консервативной оценке дохода",
                    "В первую очередь резервировать деньги на обязательные платежи",
                ],
            )
        )

    if score >= 8:
        level = "high"
    elif score >= 4:
        level = "medium"
    else:
        level = "low"

    summary = (
        f"Уровень риска: {RISK_LEVEL_LABELS[level]}. Критичных сигналов не выявлено. Продолжай поддерживать учёт и планирование."
        if not findings
        else f"Уровень риска: {RISK_LEVEL_LABELS[level]}. Найдено финансовых сигналов: {len(findings)}."
    )

    severity_order = {"high": 0, "medium": 1, "low": 2}
    critical_order = {
        "no_income": 0,
        "overdue": 1,
        "negative_balance": 2,
        "high_debt": 3,
    }
    priority = sorted(
        findings,
        key=lambda finding: (
            severity_order[finding.severity],
            critical_order.get(finding.code, 10),
        ),
    )
    # Round-robin selection keeps the short plan representative of all top risks.
    plan: List[str] = []
    max_actions = max((len(finding.actions) for finding in priority), default=0)
    for action_index in range(max_actions):
        for finding in priority:
            if action_index >= len(finding.actions):
                continue
            action = finding.actions[action_index]
            if action not in plan:
                plan.append(action)
            if len(plan) >= 6:
                break
        if len(plan) >= 6:
            break

    # A healthy profile still receives preventive guidance, not an empty section.
    if not plan:
        plan = [
            "Раз в неделю проверять расходы и сверять их с месячным бюджетом",
            "Поддерживать резерв и не использовать его для необязательных покупок",
            "Пересматривать финансовый план при изменении доходов или обязательных расходов",
        ]

    return DiagnosticResult(
        balance=balance,
        debt_ratio=debt_ratio,
        reserve_months=reserve_months,
        risk_score=score,
        level=level,
        findings=findings,
        summary=summary,
        plan=plan,
    )
