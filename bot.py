import logging
import re
import sqlite3

from app.safe_logging import log_exception_safely
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
from dataclasses import replace

from aiogram import Router, F
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from storage import (
    ProgressDataError,
    StorageError,
    deserialize_progress_record,
    serialize_progress_payload,
    save_user,
)
from diagnostic import RISK_LEVEL_LABELS, diagnose
from models import MAX_MONEY_KOPECKS, UserAnswers
from transaction_uow import (
    AccountCloseCancellationOutcome,
    AccountCloseCancellationReceipt,
)
from commercial_storage import (
    finalize_diagnostic,
    authorize_sensitive_data_delivery,
    get_subscription,
    get_account_close_subscription_state,
    begin_account_close,
    finalize_account_close,
    accept_privacy_consent,
    has_privacy_consent,
    revoke_privacy_consent,
    get_financial_snapshots_with_consent,
    _user_data_transaction_manager,
    PRIVACY_NOTICE_VERSION,
)

logging.basicConfig(level=logging.INFO)
router = Router()
# Financial answers must never be collected in group chats.
router.message.filter(F.chat.type == "private")


class AccountActions(StatesGroup):
    delete_confirmation = State()


class PrivacyActions(StatesGroup):
    revoke_confirmation = State()


class DiagnosticForm(StatesGroup):
    income = State()
    essential = State()
    discretionary = State()
    debt = State()
    savings = State()
    overdue = State()
    tracking = State()
    budget = State()
    impulse = State()
    stability = State()


STEP_CONFIG = {
    "income": (
        DiagnosticForm.income,
        "Вопрос 1/10: Какой твой среднемесячный доход? (введи число, например 50000)",
    ),
    "essential": (
        DiagnosticForm.essential,
        "Вопрос 2/10: Обязательные расходы (аренда, еда, транспорт)?",
    ),
    "discretionary": (
        DiagnosticForm.discretionary,
        "Вопрос 3/10: Необязательные расходы (развлечения, хобби)?",
    ),
    "debt": (
        DiagnosticForm.debt,
        "Вопрос 4/10: Платежи по долгам/кредитам в месяц? (если нет, введи 0)",
    ),
    "savings": (
        DiagnosticForm.savings,
        "Вопрос 5/10: Сколько у тебя сбережений? (введи число)",
    ),
    "overdue": (
        DiagnosticForm.overdue,
        "Вопрос 6/10: Есть ли просроченные платежи? Ответь Да или Нет.",
    ),
    "tracking": (
        DiagnosticForm.tracking,
        "Вопрос 7/10: Ведёшь ли учёт расходов? Ответь Да или Нет.",
    ),
    "budget": (
        DiagnosticForm.budget,
        "Вопрос 8/10: Планируешь ли месячный бюджет? Ответь Да или Нет.",
    ),
    "impulse": (
        DiagnosticForm.impulse,
        "Вопрос 9/10: Бывают ли импульсивные покупки? Ответь Да или Нет.",
    ),
    "stability": (
        DiagnosticForm.stability,
        "Вопрос 10/10: Насколько стабилен твой доход? Ответь Стабильный или Нестабильный.",
    ),
}


def parse_yes_no(value: object):
    """Return a boolean for Russian yes/no answers, or None if invalid."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold()
    if normalized == "да":
        return True
    if normalized == "нет":
        return False
    return None


def parse_income_stability(value: object):
    """Normalize Russian income-stability answers, or return None if invalid."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold()
    if normalized == "стабильный":
        return "стабильный"
    if normalized == "нестабильный":
        return "нестабильный"
    return None


def format_amount(value: Decimal) -> str:
    """Format rubles using explicit decimal half-up rounding."""
    amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    formatted = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return formatted.rstrip("0").rstrip(",")


def format_kopecks(value: int) -> str:
    """Format canonical integer kopecks as a ruble amount."""
    return format_amount(Decimal(value) / Decimal(100))


def format_percent(value: Decimal) -> str:
    """Format a ratio as a whole percentage using half-up rounding."""
    percentage = (Decimal(str(value)) * Decimal("100")).to_integral_value(
        rounding=ROUND_HALF_UP
    )
    return f"{percentage:,.0f}%".replace(",", " ")


def format_months(value: Decimal) -> str:
    """Format reserve months to one decimal using half-up rounding."""
    months = Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{months:.1f}"


def format_diagnostic_comparison(snapshots) -> str:
    """Describe changes from the previous completed diagnostic without financial overclaims."""
    if len(snapshots) < 2:
        return (
            "Это первая сохранённая диагностика. При следующем повторном прохождении "
            "здесь появится сравнение финансовых показателей."
        )

    current, previous = snapshots[0], snapshots[1]
    lines = ["СРАВНЕНИЕ С ПРЕДЫДУЩЕЙ ДИАГНОСТИКОЙ"]

    current_balance = int(current.balance_kopecks)
    previous_balance = int(previous.balance_kopecks)
    balance_delta = current_balance - previous_balance
    if balance_delta > 0:
        balance_note = "положительная динамика денежного баланса"
    elif balance_delta < 0:
        balance_note = "денежный баланс снизился"
    else:
        balance_note = "денежный баланс не изменился"
    lines.append(
        f"Месячный баланс: {format_kopecks(previous_balance)} → "
        f"{format_kopecks(current_balance)} ₽ "
        f"({'+' if balance_delta > 0 else ''}{format_kopecks(balance_delta)} ₽). {balance_note}."
    )

    for field, label, higher_is_better in (
        ("debt_ratio", "Долговая нагрузка", False),
        ("reserve_months", "Финансовый резерв", True),
    ):
        old_value = getattr(previous, field)
        new_value = getattr(current, field)
        if old_value is None or new_value is None:
            lines.append(f"{label}: недостаточно сопоставимых данных для сравнения.")
            continue
        try:
            old_decimal = Decimal(str(old_value))
            new_decimal = Decimal(str(new_value))
        except Exception:
            lines.append(f"{label}: не удалось безопасно сравнить сохранённые значения.")
            continue
        delta = new_decimal - old_decimal
        if delta == 0:
            note = "без изменений"
            direction = "изменений нет"
        elif (delta > 0) == higher_is_better:
            note = "положительная динамика"
            direction = "рост" if delta > 0 else "снижение"
        else:
            note = "неблагоприятная динамика"
            direction = "рост" if delta > 0 else "снижение"
        if field == "debt_ratio":
            lines.append(
                f"{label}: {format_percent(old_decimal)} → {format_percent(new_decimal)} "
                f"({(abs(delta) * Decimal('100')).quantize(Decimal('0.1'))} п.п. "
                f"{direction}; {note})."
            )
        else:
            old_months = format_months(old_decimal)
            new_months = format_months(new_decimal)
            lines.append(
                f"{label}: {old_months} → {new_months} мес. "
                f"({abs(delta):.1f} мес. {direction}; {note})."
            )

    risk_order = {
        "low": 0, "низкий": 0,
        "medium": 1, "средний": 1,
        "high": 2, "высокий": 2,
    }
    old_risk = str(previous.risk_level).strip().casefold()
    new_risk = str(current.risk_level).strip().casefold()
    old_rank = risk_order.get(old_risk)
    new_rank = risk_order.get(new_risk)
    old_label = RISK_LEVEL_LABELS.get(old_risk, str(previous.risk_level))
    new_label = RISK_LEVEL_LABELS.get(new_risk, str(current.risk_level))
    if old_rank is None or new_rank is None:
        lines.append(f"Уровень риска: {old_label} → {new_label}.")
    elif new_rank < old_rank:
        lines.append(f"Уровень риска: {old_label} → {new_label} (улучшение).")
    elif new_rank > old_rank:
        lines.append(f"Уровень риска: {old_label} → {new_label} (ухудшение).")
    else:
        lines.append(f"Уровень риска: {old_label} → {new_label} (без изменений).")

    old_income = int(previous.income_kopecks)
    new_income = int(current.income_kopecks)
    income_delta = new_income - old_income
    lines.append(
        f"Доход: {format_kopecks(old_income)} → {format_kopecks(new_income)} ₽ "
        f"({'+' if income_delta > 0 else ''}{format_kopecks(income_delta)} ₽). Изменение дохода само по себе не означает "
        "улучшение или ухудшение финансового положения."
    )
    lines.append(
        "Сравнение основано на ответах диагностики и не подтверждает движение денег "
        "по банковским счетам. Проверь точность введённых данных."
    )
    return "\n".join(lines)


def build_action_plan_titles(plan: list[str], subscription) -> list[str]:
    """Add tariff-appropriate review checkpoints without changing diagnostic actions."""
    titles = list(plan)
    plan_name = subscription["plan"] if subscription else None
    if plan_name == "premium":
        titles.extend([
            "Контрольная точка 30 дней: пересмотри бюджет и отметь изменения.",
            "Контрольная точка 60 дней: проверь динамику долгов и резерва.",
            "Контрольная точка 90 дней: повтори диагностику и обнови план.",
        ])
    elif plan_name == "helper":
        titles.append(
            "Контрольная точка 30 дней: пересмотри бюджет, оцени прогресс и обнови диагностику."
        )
    return titles


def format_diagnostic_report(result, actions=None) -> str:
    """Build the same Russian report for a fresh result and a restored profile."""
    reserve_display = (
        f"{format_months(result.reserve_months)} мес."
        if result.reserve_months is not None
        else "не рассчитан: обязательные расходы не указаны или равны нулю"
    )
    debt_display = (
        format_percent(result.debt_ratio)
        if result.debt_ratio is not None
        else "не рассчитывается (доход равен нулю)"
    )
    result_text = (
        f"РЕЗУЛЬТАТ ДИАГНОСТИКИ\n\n"
        f"Уровень риска: {RISK_LEVEL_LABELS[result.level]}\n"
        f"Баланс: {format_kopecks(result.balance_kopecks)} руб/мес\n"
        f"Долговая нагрузка: {debt_display}\n"
        f"Резерв: {reserve_display}\n\n"
        f"{result.summary}\n"
    )
    if result.findings:
        severity_labels = {
            "high": "высокий приоритет",
            "medium": "средний приоритет",
            "low": "низкий приоритет",
        }
        result_text += (
            "\nВЫЯВЛЕННЫЕ ПРОБЛЕМЫ И СИГНАЛЫ:\n"
            "Приоритет — срочность отдельной проблемы; уровень риска — "
            "совокупная оценка финансовой ситуации.\n"
        )
        for finding in result.findings:
            severity = severity_labels.get(
                finding.severity, "приоритет не определён"
            )
            result_text += (
                f"• {finding.title} — {severity}.\n"
                f"  Основание: {finding.evidence}\n"
            )
    else:
        result_text += "\nКРИТИЧНЫХ СИГНАЛОВ НЕ ВЫЯВЛЕНО.\n"

    result_text += "\nПЛАН ДЕЙСТВИЙ:\n"
    for index, action in enumerate(
        result.plan if actions is None else actions, 1
    ):
        result_text += f"{index}. {action}\n"
    return result_text


def get_kb(*buttons: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=button)] for button in buttons],
        resize_keyboard=True,
    )


async def require_current_privacy_consent(
    message: Message, state: FSMContext
) -> bool:
    """Fail closed on every diagnostic answer, not only the start button."""
    try:
        if has_privacy_consent(message.from_user.id):
            return True
    except Exception:
        log_exception_safely("Cannot verify privacy consent during diagnostic")
        await state.clear()
        await message.answer(
            "Не удалось проверить согласие из-за ошибки хранилища. "
            "Ответ не обработан; попробуй позже."
        )
        return False

    await state.clear()
    await message.answer(
        "Согласие на обработку данных отсутствует или устарело. "
        "Диагностика остановлена. Прочитай /privacy и нажми кнопку "
        "«Даю согласие на обработку данных», затем начни заново."
    )
    return False


async def persist_progress(message: Message, answers: UserAnswers, next_step: str) -> bool:
    """Save progress before advancing the in-memory conversation state."""
    message_id = getattr(message, "message_id", None)
    try:
        answers_json = serialize_progress_payload(answers, next_step, message_id)
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            saved = uow.diagnostic_progress.save_progress_record(
                user_id=message.from_user.id,
                answers_json=answers_json,
                current_step=next_step,
                privacy_version=PRIVACY_NOTICE_VERSION,
            )
        if not saved:
            await message.answer(
                "Согласие на обработку данных отсутствует или устарело. "
                "Ответ не сохранён; открой /privacy и подтверди согласие заново."
            )
            return False
        answers.last_message_id = message_id
    except Exception:
        log_exception_safely("Cannot save diagnostic progress through USER_DATA UoW")
        await message.answer(
            "Не удалось безопасно сохранить ответ из-за временной ошибки хранилища. "
            "Текущий вопрос не изменён — повтори ответ немного позже."
        )
        return False
    return True


async def reject_duplicate_progress_message(message: Message, state: FSMContext) -> bool:
    """Ignore a Telegram update already durably accepted for this user's progress."""
    message_id = getattr(message, "message_id", None)
    if type(message_id) is not int or message_id <= 0:
        return False
    data = await state.get_data()
    answers = data.get("user_answers")
    if getattr(answers, "last_message_id", None) != message_id:
        return False
    await message.answer(
        "Этот ответ уже был принят и сохранён. Продолжай с текущего вопроса."
    )
    return True


PRIVACY_NOTICE_TEXT = (
    "УВЕДОМЛЕНИЕ О ДАННЫХ (версия 2026-12-23-plan-history-carryover-v6)\n\n"
    "Для финансовой диагностики бот обрабатывает ваш Telegram user ID, "
    "ответы о доходах, расходах, долгах, сбережениях и финансовых привычках, "
    "а также незавершённые ответы и результаты диагностики. При использовании "
    "платного анализа расходов дополнительно обрабатываются введённые категории "
    "трат и суммы для расчёта структуры расходов. Эти сведения используются "
    "для финансовой диагностики, построения плана действий, анализа категорий "
    "расходов и сохранения прогресса. "
    "Для платного сопровождения сохраняются версии планов, даты и статусы задач, "
    "сведения о пересмотре плана и связи между исходной архивной задачей и задачей, "
    "которую пользователь сам решил перенести в новую версию. Незавершённые задачи "
    "не переносятся автоматически: пользователь выбирает их через /plan_archive "
    "и задаёт новый срок командой /carry_task. История версий и связи перенесённых "
    "задач хранятся до отзыва согласия или удаления аккаунта; отдельный автоматический "
    "срок хранения для этих записей пока не установлен. "
    "Незавершённый ввод хранится только во временной памяти диалога и теряется "
    "при перезапуске или отмене. После завершения разбивка сохраняется в прикладной "
    "базе не более 30 дней; новая разбивка заменяет предыдущую. Просмотр доступен "
    "через /expenses_view, немедленное удаление — через /expenses_delete, а отзыв "
    "согласия или удаление аккаунта также удаляет сохранённую разбивку.\n\n"
    "При использовании платного сценария анализа долгов дополнительно обрабатываются " 
    "указанные вами среднемесячный доход, обязательные и прочие фиксированные расходы, " 
    "названия долгов, остатки задолженности, минимальные платежи, годовые ставки, " 
    "признаки просрочки, выбранная очередность погашения и запрошенный дополнительный платёж. " 
    "Эти данные используются только для расчёта денежного остатка и порядка приоритетов. " 
    "Незавершённый ввод долгов хранится только во временной памяти диалога, не записывается " 
    "в прикладную базу и теряется при перезапуске или отмене; после расчёта черновик очищается. " 
    "Для начала сценария требуется действующая платная подписка и актуальное отдельное согласие.\n\n"
    "При использовании платного планирования накоплений дополнительно обрабатываются " 
    "указанные вами сумма финансовой цели, уже накопленная сумма, планируемый ежемесячный взнос " 
    "и необязательный желаемый срок достижения цели. Эти сведения используются только для " 
    "арифметического расчёта остатка, ориентировочного срока и требуемого взноса. Черновик " 
    "хранится только во временной памяти диалога, не записывается в прикладную базу и теряется " 
    "при перезапуске или отмене; после расчёта очищается. Для начала сценария требуется " 
    "действующая платная подписка и актуальное отдельное согласие.\n\n"
    "Сообщения передаются через Telegram. Для работы приложения используется "
    "внешний хостинг-провайдер. Точная страна размещения рабочего сервера, "
    "полный список инфраструктурных обработчиков и сроки хранения прочих данных сейчас "
    "не подтверждены. Поэтому не отправляйте боту номера карт, пароли, "
    "паспортные данные, коды подтверждения или иные лишние сведения.\n\n"
    "Команда /privacy повторно показывает это уведомление. Команда "
    "/revoke_privacy отзывает согласие и удаляет из прикладной базы финансовый "
    "профиль, незавершённую диагностику, результаты, версии планов и историю "
    "переноса задач, задачи, напоминания, AI-учёт и ожидающие платёжные намерения, "
    "а также очищает активный черновик диалога, включая незавершённый ввод расходов и расчёты долгов и накоплений. Платёжная история, платёжные события и результаты сверок, журнал цепочек подписок, записи подтверждения отмены и техническая запись блокировки платёжных операций сохраняются; запись подписки остаётся без изменения. "
    "Отмена подписки выполняется отдельно. "
    "Команда /delete_me запускает отдельную процедуру удаления аккаунта. "
    "Удаление в базе бота не удаляет историю сообщений Telegram и журналы "
    "внешних платформ.\n\n"
    "Это предварительное техническое уведомление, а не окончательная "
    "политика конфиденциальности или юридическое заключение. До внешнего "
    "пилота должны быть определены оператор данных, контакт для обращений, "
    "правовые основания, сроки хранения, инфраструктурные регионы и "
    "окончательная политика."
)


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    # The FSM state is in RAM; saved progress remains in the database and can be resumed.
    current_state = await state.get_state()
    paid_wizard_prefixes = (
        "ExpenseAnalysisForm:",
        "DebtPlanForm:",
        "SavingsPlanForm:",
    )
    if isinstance(current_state, str) and current_state.startswith(paid_wizard_prefixes):
        await message.answer(
            "Команда /start завершает текущий временный финансовый расчёт. "
            "Его черновик удалён из памяти диалога; сохранённый прогресс диагностики не изменён."
        )
    await state.clear()
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception:
        log_exception_safely("Cannot verify privacy consent during /start")
        await message.answer(
            "Не удалось проверить согласие из-за ошибки хранилища. "
            "Финансовые ответы не собираются; попробуй позже."
        )
        return

    if consented:
        await message.answer(
            "С возвращением! Твоё согласие на обработку данных действует. "
            "Можешь продолжить работу с финансовой диагностикой.",
            reply_markup=get_kb("Начать диагностику"),
        )
        return

    await message.answer(
        "Привет! Это финансовый помощник. Перед диагностикой ознакомься "
        "с уведомлением об обработке данных ниже. Начать диагностику можно "
        "только после отдельного явного согласия."
    )
    await message.answer(PRIVACY_NOTICE_TEXT)
    await message.answer(
        "Если ты ознакомился с уведомлением и согласен на описанную обработку "
        "данных, нажми кнопку ниже. Без этого шага финансовые ответы собираться "
        "не будут.",
        reply_markup=get_kb("Даю согласие на обработку данных"),
    )


@router.message(Command("privacy"))
async def cmd_privacy(message: Message):
    await message.answer(PRIVACY_NOTICE_TEXT)


@router.message(Command("accept_privacy"))
async def cmd_accept_privacy_command(message: Message):
    # The command is a shortcut to the notice, not consent by itself.
    await message.answer(PRIVACY_NOTICE_TEXT)
    await message.answer(
        "Если ты ознакомился с уведомлением и согласен на описанную обработку "
        "данных, нажми кнопку ниже. Отправка команды сама по себе согласием "
        "не является.",
        reply_markup=get_kb("Даю согласие на обработку данных"),
    )


@router.message(F.text == "Даю согласие на обработку данных")
async def cmd_accept_privacy(message: Message):
    try:
        accept_privacy_consent(message.from_user.id)
    except Exception:
        log_exception_safely("Cannot persist explicit privacy consent")
        await message.answer(
            "Не удалось сохранить согласие из-за ошибки хранилища. "
            "Согласие не подтверждено, финансовые ответы не собираются. "
            "Попробуй позже."
        )
        return

    await message.answer(
        "Согласие на обработку финансовых данных и использование описанных платных финансовых сценариев сохранено "
        "(версия 2026-12-23-plan-history-carryover-v6). Теперь можно нажать «Начать диагностику» или использовать доступные функции. "
        "Отозвать согласие и удалить финансовые данные можно через /revoke_privacy.",
        reply_markup=get_kb("Начать диагностику"),
    )


@router.message(Command("revoke_privacy"))
async def cmd_revoke_privacy(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(PrivacyActions.revoke_confirmation)
    await message.answer(
        "Отзыв согласия удалит из прикладной базы финансовый профиль, "
        "незавершённую диагностику, результаты, версии планов, историю переноса задач, "
        "задачи, напоминания и связанные данные ИИ. Активный временный черновик "
        "платного расчёта также будет "
        "удалён из памяти диалога. Платёжная история, платёжные события/сверки и запись подписки сохраняются; подписка "
        "не отменяется этой командой. Для подтверждения отправь ОТКАЗ. "
        "Для отмены отправь ОТМЕНА."
    )


@router.message(PrivacyActions.revoke_confirmation)
async def confirm_privacy_revoke(message: Message, state: FSMContext):
    answer = (message.text or "").strip().casefold()
    if answer in {"отмена", "отменить"}:
        await state.clear()
        await message.answer("Отзыв согласия отменён. Данные не изменены.")
        return
    if answer not in {"отказ", "отозвать"}:
        await message.answer("Отправь ОТКАЗ для подтверждения или ОТМЕНА для отмены.")
        return
    try:
        revoke_privacy_consent(message.from_user.id)
    except Exception:
        log_exception_safely("Cannot revoke financial-data consent")
        await message.answer(
            "Не удалось завершить отзыв согласия из-за ошибки хранилища. "
            "Состояние данных не подтверждено; попробуй позже или обратись в поддержку."
        )
        return
    await state.clear()
    await message.answer(
        "Согласие отозвано. Финансовый профиль, незавершённая диагностика, сохранённая разбивка расходов, "
        "результаты, версии планов, историю переноса задач, задачи, напоминания и "
        "связанные данные ИИ удалены из прикладной базы. Платёжная история, платёжные события/сверки и запись подписки сохранены; "
        "подписка не отменена. История чата Telegram и журналы внешних "
        "платформ этой командой не удаляются. Для новой диагностики потребуется "
        "снова прочитать /privacy (или открыть /accept_privacy) и отдельно нажать "
        "кнопку «Даю согласие на обработку данных»."
    )


@router.message(Command("info"))
async def cmd_info(message: Message):
    await message.answer(
        "10 вопросов -> анализ данных -> персональный план действий. " 
        "Платное сопровождение: календарь по неделям /calendar, выполнить задачу /done ID, перенести срок /reschedule ID ДНИ, история сроков задачи /task_history ID, архив незавершённых задач /plan_archive, перенос выбранной задачи /carry_task ID ДНИ, история планов /plan_history, прогресс /progress, напоминания /reminders on или /reminders off, частота /reminders interval 24|48|72|168, время /reminders time HH:MM, часовой пояс /reminders timezone Europe/Moscow. "
        "Платный разбор категорий расходов: /expenses, завершить: /expenses_done, отменить: /expenses_cancel. "
        "Платный расчёт приоритетов долгов: /debt_plan, завершить ввод: /debt_done, отменить: /debt_plan_cancel. Платное планирование накоплений: /savings_plan, отменить: /savings_plan_cancel. "
        "Уведомление: /privacy; показать уведомление и кнопку согласия: "
        "/accept_privacy; результат: /last_result; "
        "история финансовых показателей: /financial_history; отзыв согласия: /revoke_privacy; сохранённые расходы: /expenses_view, удалить их: /expenses_delete; удаление аккаунта: /delete_me."
    )

@router.message(Command("last_result"))
async def cmd_last_result(message: Message):
    """Restore the latest committed diagnostic report under one consent-fenced read."""
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            allowed = uow.privacy_consent.authorize_sensitive_data_delivery(
                user_id=message.from_user.id,
                privacy_version=PRIVACY_NOTICE_VERSION,
            )
            if not allowed:
                profile = None
                tasks = None
            else:
                profile = uow.diagnostic_progress.get_completed_profile(
                    user_id=message.from_user.id,
                    privacy_version=PRIVACY_NOTICE_VERSION,
                )
                tasks = uow.privacy_consent.get_active_tasks(
                    user_id=message.from_user.id,
                    privacy_version=PRIVACY_NOTICE_VERSION,
                )
                if tasks is None:
                    raise StorageError("Active tasks are unavailable under current consent")
        if not allowed:
            await message.answer(
                "Для просмотра финансового результата необходимо действующее "
                "согласие. Открой /privacy и при необходимости подтверди согласие."
            )
            return
        if profile is None:
            await message.answer(
                "Завершённого результата пока нет. Сначала пройди финансовую диагностику."
            )
            return
        result = diagnose(profile)
        actions = [
            f"{task.title} — {'выполнено' if task.status == 'done' else 'в работе'}"
            for task in tasks
        ]
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
        await message.answer(format_diagnostic_report(result, actions or None))
    except (sqlite3.Error, StorageError):
        log_exception_safely("Cannot restore the last diagnostic report")
        await message.answer(
            "Не удалось загрузить сохранённый результат из-за ошибки хранилища. "
            "Данные не изменены; попробуй позже."
        )
    except (TypeError, ValueError, OverflowError):
        log_exception_safely("Saved diagnostic profile cannot be recalculated")
        await message.answer(
            "Не удалось безопасно восстановить результат из сохранённого профиля. "
            "Данные не изменены; обратись в поддержку."
        )

@router.message(Command("financial_history"))
async def cmd_financial_history(message: Message):
    """Show up to twelve saved diagnostic snapshots for the current Telegram user."""
    try:
        snapshots = get_financial_snapshots_with_consent(message.from_user.id, limit=12)
        if snapshots is None:
            await message.answer(
                "Для просмотра финансовой истории необходимо действующее согласие. "
                "Открой /privacy и при необходимости подтверди согласие."
            )
            return
    except Exception as exc:
        logging.error(
            "Financial history read failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer(
            "Не удалось загрузить финансовую историю. Данные не изменены; попробуй позже."
        )
        return

    if not snapshots:
        try:
            if not authorize_sensitive_data_delivery(message.from_user.id):
                return
        except Exception:
            log_exception_safely("Financial history delivery authorization failed")
            return
        await message.answer(
            "Сохранённой финансовой истории пока нет. Пройди диагностику, "
            "чтобы создать первую запись."
        )
        return

    lines = ["ИСТОРИЯ ФИНАНСОВЫХ ПОКАЗАТЕЛЕЙ"]
    for index, snapshot in enumerate(snapshots, 1):
        recorded_at = datetime.fromisoformat(snapshot.recorded_at)
        if recorded_at.tzinfo is None:
            recorded_at = recorded_at.replace(tzinfo=timezone.utc)
        debt = (
            format_percent(Decimal(str(snapshot.debt_ratio)))
            if snapshot.debt_ratio is not None else "нет данных"
        )
        reserve = (
            f"{format_months(Decimal(str(snapshot.reserve_months)))} мес."
            if snapshot.reserve_months is not None else "не рассчитан"
        )
        risk = RISK_LEVEL_LABELS.get(
            str(snapshot.risk_level).casefold(), str(snapshot.risk_level)
        )
        lines.append(
            f"{index}. {recorded_at:%d.%m.%Y %H:%M} UTC\n"
            f"   Баланс: {format_kopecks(int(snapshot.balance_kopecks))} ₽/мес.\n"
            f"   Долговая нагрузка: {debt} · резерв: {reserve}\n"
            f"   Уровень риска: {risk}."
        )
    lines.append(
        "Это сохранённые ответы диагностики, а не банковская выписка. "
        "Сравнение двух последних записей показывается после повторной диагностики."
    )
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Financial history delivery authorization failed")
        return

    await message.answer("\n\n".join(lines))


@router.message(Command("delete_me"))
async def cmd_delete_me(message: Message, state: FSMContext):
    """Ask for explicit confirmation before deleting the user's stored records."""
    await state.clear()
    await state.set_state(AccountActions.delete_confirmation)
    await message.answer(
        "Ты запросил удаление своих данных из «Моего Финансового Помощника». "
        "Будут удалены финансовый профиль, незавершённая диагностика, сохранённая разбивка расходов, "
        "версии планов, история переноса задач, задачи плана, напоминания, "
        "согласие на обработку данных и согласие на ИИ; "
        "активный временный черновик платного расчёта будет удалён из памяти диалога, "
        "при наличии активной подписки будет отключено автопродление через Telegram. "
        "Платёжная история, платёжные события и результаты сверок, журнал цепочек подписок, записи подтверждения отмены и техническая запись блокировки платёжных операций сохраняются для учёта; запись подписки сохраняется и помечается отменённой. "
        "Для подтверждения отправь УДАЛИТЬ. Для отмены отправь ОТМЕНА. "
        "Это не удаляет сообщения из истории Telegram."
    )


@router.message(AccountActions.delete_confirmation)
async def confirm_delete_me(message: Message, state: FSMContext):
    answer = (message.text or "").strip().casefold()
    if answer in {"отмена", "отменить"}:
        await state.clear()
        await message.answer("Удаление отменено. Сохранённые данные не изменены.")
        return
    if answer not in {"удалить", "удалить мои данные"}:
        await message.answer("Отправь УДАЛИТЬ для подтверждения или ОТМЕНА для отмены.")
        return

    try:
        user_id = message.from_user.id

        # Commit the blocked account-close fence before any external Telegram call.
        begin_account_close(user_id)
        subscription_state = get_account_close_subscription_state(user_id)
        verified_at = datetime.now(timezone.utc)

        if subscription_state is None:
            cancellation_receipt = AccountCloseCancellationReceipt(
                user_id=user_id,
                outcome=AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION,
                verified_at=verified_at,
            )
        else:
            subscription = subscription_state["subscription"]
            charge_id = subscription["telegram_charge_id"]
            chain_auto_renew = subscription_state["chain_auto_renew"]
            chain_state = subscription_state["chain_state"]

            if (
                not bool(subscription["auto_renew"])
                and chain_auto_renew == "disabled"
                and chain_state == "active"
            ):
                cancellation_receipt = AccountCloseCancellationReceipt(
                    user_id=user_id,
                    outcome=AccountCloseCancellationOutcome.ALREADY_DISABLED,
                    verified_at=verified_at,
                    initial_charge_id=charge_id,
                )
            else:
                from subscription_cancellation_service import (
                    CancellationActorKind,
                    CancellationRequest,
                    CancellationResultStatus,
                    execute_subscription_cancellation,
                )

                cancellation = await execute_subscription_cancellation(
                    CancellationRequest(
                        user_id=user_id,
                        initial_charge_id=charge_id,
                        actor_id=user_id,
                        actor_kind=CancellationActorKind.ACCOUNT_CLOSE,
                    ),
                    telegram_call=lambda uid, initial_charge_id: message.bot.edit_user_star_subscription(
                        user_id=uid,
                        telegram_payment_charge_id=initial_charge_id,
                        is_canceled=True,
                    ),
                )
                if cancellation.status not in {
                    CancellationResultStatus.SUCCEEDED,
                    CancellationResultStatus.ALREADY_DISABLED,
                }:
                    raise RuntimeError(
                        "Account-close cancellation did not reach a verified terminal state"
                    )
                cancellation_receipt = AccountCloseCancellationReceipt(
                    user_id=user_id,
                    outcome=(
                        AccountCloseCancellationOutcome.SUCCEEDED
                        if cancellation.status is CancellationResultStatus.SUCCEEDED
                        else AccountCloseCancellationOutcome.ALREADY_DISABLED
                    ),
                    verified_at=datetime.now(timezone.utc),
                    initial_charge_id=charge_id,
                )

        # Local deletion is a second transaction and requires the same blocked fence.
        finalize_account_close(user_id, cancellation_receipt)
    except Exception:
        log_exception_safely(
            "Cannot safely complete account-close lifecycle"
        )
        await message.answer(
            "Удаление пока не завершено. Данные сохранены. Для защиты от новых "
            "платёжных операций аккаунт может оставаться заблокированным до "
            "подтверждения отмены автопродления или ручной проверки. Повтори "
            "команду позже; если состояние подписки неопределённое, обратись в /paysupport."
        )
        return

    await state.clear()
    await message.answer(
        "Финансовый профиль, незавершённая диагностика, сохранённая разбивка расходов, финансовые снимки, версии планов и история их изменения, задачи и история переноса сроков, напоминания, AI-учёт и согласия удалены; "
        "платёжная история, платёжные события и результаты сверок, журнал цепочек подписок, записи подтверждения отмены и техническая запись блокировки платёжных операций сохраняются; запись подписки помечена отменённой. История сообщений Telegram "
        "и технические журналы платформы этой командой не удаляются."
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state in {
        AccountActions.delete_confirmation.state,
        PrivacyActions.revoke_confirmation.state,
    }:
        await state.clear()
        await message.answer(
            "Текущее действие отменено. Сохранённые данные не изменены."
        )
        return

    # Paid financial wizards keep drafts only in FSM memory. /cancel must clear
    # that draft without deleting a separately persisted diagnostic questionnaire.
    paid_wizard_prefixes = (
        "ExpenseAnalysisForm:",
        "DebtPlanForm:",
        "SavingsPlanForm:",
    )
    if isinstance(current_state, str) and current_state.startswith(paid_wizard_prefixes):
        await state.clear()
        await message.answer(
            "Текущий финансовый расчёт отменён. Черновые данные удалены из памяти диалога; "
            "сохранённый прогресс диагностики не изменён."
        )
        return

    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            uow.diagnostic_progress.delete_progress_record(
                user_id=message.from_user.id
            )
    except Exception:
        log_exception_safely("Cannot cancel diagnostic progress through USER_DATA UoW")
        await message.answer(
            "Не удалось отменить диагностику из-за ошибки хранилища. "
            "Сохранённый прогресс не подтверждён как удалённый; попробуй ещё раз позже."
        )
        return
    await state.clear()
    await message.answer(
        "Текущая диагностика отменена. Нажми кнопку, чтобы начать заново.",
        reply_markup=get_kb("Начать диагностику"),
    )


@router.message(F.text == "Начать диагностику")
async def start_diag(message: Message, state: FSMContext):
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception:
        log_exception_safely("Cannot verify privacy consent")
        await message.answer(
            "Не удалось проверить согласие из-за временной ошибки хранилища. "
            "Финансовые ответы не собираются; попробуй позже."
        )
        return
    if not consented:
        await state.clear()
        await message.answer(
            "Перед началом диагностики необходимо прочитать /privacy и нажать "
            "кнопку «Даю согласие на обработку данных». До этого финансовые "
            "ответы не собираются."
        )
        return
    # Prevent a second button press from restarting or duplicating the active question.
    if await state.get_state() is not None:
        await message.answer(
            "Диагностика уже идёт. Ответь на текущий вопрос или отправь /cancel."
        )
        return

    user_id = message.from_user.id
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(user_id)
            progress_record = uow.diagnostic_progress.get_progress_record(
                user_id=user_id, privacy_version=PRIVACY_NOTICE_VERSION
            )
        progress = (
            deserialize_progress_record(
                user_id, progress_record.answers_json, progress_record.current_step
            )
            if progress_record is not None else None
        )
        if progress is not None and progress.current_step not in STEP_CONFIG:
            raise ProgressDataError("Saved diagnostic step is unknown")
    except ProgressDataError:
        log_exception_safely("Cannot restore diagnostic progress")
        await message.answer(
            "Не удалось безопасно восстановить незавершённую диагностику. "
            "Сохранённые данные не удалены. Если хочешь начать заново, "
            "отправь /cancel, затем нажми «Начать диагностику»."
        )
        return
    except Exception:
        log_exception_safely("Cannot read diagnostic progress through USER_DATA UoW")
        await message.answer(
            "Временная ошибка хранилища. Сохранённые ответы не удалены. "
            "Попробуй нажать кнопку ещё раз позже."
        )
        return

    if progress is not None:
        answers = progress
        step = progress.current_step
        prompt = "Продолжим диагностику с сохранённого шага.\n" + STEP_CONFIG[step][1]
    else:
        answers = UserAnswers(user_id=user_id)
        step = "income"
        prompt = STEP_CONFIG[step][1]
        if not await persist_progress(message, answers, step):
            return

    await state.update_data(
        user_answers=answers,
        last_message_id=getattr(answers, "last_message_id", None),
    )
    await state.set_state(STEP_CONFIG[step][0])
    await message.answer(prompt)



def parse_money(value: object) -> int:
    """Parse a non-negative ruble amount, rejecting precision below one kopeck.

    Return an exact integer count of kopecks; never round sub-kopeck input.
    """
    if not isinstance(value, str):
        raise ValueError("Amount must be text")

    normalized = value.strip().lower()
    for suffix in ("руб.", "руб", "₽"):
        if normalized.endswith(suffix):
            normalized = normalized[:-len(suffix)].strip()
            break

    # Spaces are allowed only as correct thousands separators.
    grouped = r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+"
    plain = r"\d+"
    decimal = r"(?:[,.]\d{1,2})?"
    leading_decimal = r"[,.]\d{1,2}"
    if not re.fullmatch(rf"(?:{grouped}|{plain}){decimal}|{leading_decimal}", normalized):
        raise ValueError("Amount has an invalid format")

    amount_text = re.sub(r"[ \u00a0\u202f]", "", normalized).replace(",", ".")
    try:
        amount = Decimal(amount_text)
    except Exception as exc:
        raise ValueError("Amount has an invalid format") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Amount must be finite and non-negative")
    if amount > Decimal(MAX_MONEY_KOPECKS) / Decimal(100):
        raise ValueError("Amount exceeds the supported database range")
    with localcontext() as context:
        context.prec = max(28, len(amount.as_tuple().digits) + 4)
        scaled = amount * 100
        if scaled != scaled.to_integral_value():
            raise ValueError("Amount contains fractions of a kopeck")
        return int(scaled)

async def process_number(
    message: Message,
    state: FSMContext,
    field: str,
    next_state: State,
    next_step: str,
    next_text: str,
):
    if await reject_duplicate_progress_message(message, state):
        return
    try:
        value = parse_money(message.text)
    except ValueError:
        return await message.answer(
            "Введи конечное число не меньше нуля. Пример: 50000"
        )

    data = await state.get_data()
    answers = replace(data["user_answers"])
    setattr(answers, field, value)
    if next_step not in STEP_CONFIG:
        raise ValueError(f"Unknown diagnostic step: {next_step}")
    if not await persist_progress(message, answers, next_step):
        return
    await state.update_data(user_answers=answers)
    await state.set_state(next_state)
    await message.answer(next_text)


@router.message(DiagnosticForm.income)
async def p_income(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    await process_number(
        message, state, "income_kopecks", DiagnosticForm.essential,
        "essential", STEP_CONFIG["essential"][1],
    )


@router.message(DiagnosticForm.essential)
async def p_essential(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    await process_number(
        message, state, "essential_expenses_kopecks", DiagnosticForm.discretionary,
        "discretionary", STEP_CONFIG["discretionary"][1],
    )


@router.message(DiagnosticForm.discretionary)
async def p_discretionary(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    await process_number(
        message, state, "discretionary_expenses_kopecks", DiagnosticForm.debt,
        "debt", STEP_CONFIG["debt"][1],
    )


@router.message(DiagnosticForm.debt)
async def p_debt(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    await process_number(
        message, state, "debt_payment_kopecks", DiagnosticForm.savings,
        "savings", STEP_CONFIG["savings"][1],
    )


@router.message(DiagnosticForm.savings)
async def p_savings(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    await process_number(
        message, state, "savings_kopecks", DiagnosticForm.overdue,
        "overdue", STEP_CONFIG["overdue"][1],
    )


@router.message(DiagnosticForm.overdue)
async def p_overdue(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    if await reject_duplicate_progress_message(message, state):
        return
    answer = parse_yes_no(message.text)
    if answer is None:
        return await message.answer("Ответь Да или Нет")
    data = await state.get_data()
    answers = replace(data["user_answers"])
    answers.has_overdue = answer
    if not await persist_progress(message, answers, "tracking"):
        return
    await state.update_data(user_answers=answers)
    await state.set_state(DiagnosticForm.tracking)
    await message.answer(STEP_CONFIG["tracking"][1])


@router.message(DiagnosticForm.tracking)
async def p_tracking(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    if await reject_duplicate_progress_message(message, state):
        return
    answer = parse_yes_no(message.text)
    if answer is None:
        return await message.answer("Ответь Да или Нет")
    data = await state.get_data()
    answers = replace(data["user_answers"])
    answers.tracks_expenses = answer
    if not await persist_progress(message, answers, "budget"):
        return
    await state.update_data(user_answers=answers)
    await state.set_state(DiagnosticForm.budget)
    await message.answer(STEP_CONFIG["budget"][1])


@router.message(DiagnosticForm.budget)
async def p_budget(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    if await reject_duplicate_progress_message(message, state):
        return
    answer = parse_yes_no(message.text)
    if answer is None:
        return await message.answer("Ответь Да или Нет")
    data = await state.get_data()
    answers = replace(data["user_answers"])
    answers.has_budget = answer
    if not await persist_progress(message, answers, "impulse"):
        return
    await state.update_data(user_answers=answers)
    await state.set_state(DiagnosticForm.impulse)
    await message.answer(STEP_CONFIG["impulse"][1])


@router.message(DiagnosticForm.impulse)
async def p_impulse(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    if await reject_duplicate_progress_message(message, state):
        return
    answer = parse_yes_no(message.text)
    if answer is None:
        return await message.answer("Ответь Да или Нет")
    data = await state.get_data()
    answers = replace(data["user_answers"])
    answers.impulse_spending = answer
    if not await persist_progress(message, answers, "stability"):
        return
    await state.update_data(user_answers=answers)
    await state.set_state(DiagnosticForm.stability)
    await message.answer(STEP_CONFIG["stability"][1])


@router.message(DiagnosticForm.stability)
async def p_stability(message: Message, state: FSMContext):
    if not await require_current_privacy_consent(message, state):
        return
    if await reject_duplicate_progress_message(message, state):
        return
    stability = parse_income_stability(message.text)
    if stability is None:
        return await message.answer("Ответь Стабильный или Нестабильный")

    data = await state.get_data()
    answers = replace(data["user_answers"])
    answers.income_stability = stability
    answers.current_step = "complete"

    # Calculate first: invalid data must never replace the last completed profile.
    try:
        result = diagnose(answers)
    except (TypeError, ValueError, OverflowError):
        log_exception_safely(
            "Cannot calculate diagnostic"
        )
        await message.answer(
            "Не удалось рассчитать результат из-за некорректных данных. "
            "Сохранённый предыдущий профиль не изменён. Обратись в поддержку."
        )
        return

    try:
        subscription = get_subscription(message.from_user.id)
        if subscription is not None and subscription["plan"] not in {"helper", "premium"}:
            raise StorageError("Active subscription has an unsupported plan")
        horizon_days = 90 if subscription and subscription["plan"] == "premium" else 30
        task_titles = build_action_plan_titles(result.plan, subscription)
        finalize_diagnostic(
            answers,
            result,
            task_titles,
            horizon_days=horizon_days,
            expected_subscription_plan=subscription["plan"] if subscription else None,
        )
    except (sqlite3.Error, StorageError):
        log_exception_safely("Cannot atomically finalize diagnostic and action plan")
        await message.answer(
            "Не удалось подтвердить завершение диагностики из-за ошибки базы данных. "
            "Повтори последний ответ позже: если результат уже успел сохраниться, "
            "бот покажет его без повторного создания снимка и задач."
        )
        return

    result_text = format_diagnostic_report(result)
    try:
        snapshots = get_financial_snapshots_with_consent(message.from_user.id, limit=2)
        if snapshots is None:
            raise StorageError("Current privacy consent is unavailable for diagnostic comparison")
        comparison_text = format_diagnostic_comparison(snapshots)
    except Exception as exc:
        logging.error(
            "Diagnostic comparison read failed (exception_type=%s)", type(exc).__name__
        )
        comparison_text = (
            "Результат диагностики сохранён, но сравнение с предыдущими данными "
            "временно недоступно. История не изменена."
        )

    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            await state.clear()
            return
    except Exception:
        log_exception_safely("Diagnostic result delivery authorization failed")
        await state.clear()
        return

    await message.answer(
        result_text,
        reply_markup=get_kb("Начать диагностику"),
    )

    # Recheck separately: consent may be revoked after the first Telegram send.
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            await state.clear()
            return
    except Exception:
        log_exception_safely("Diagnostic comparison delivery authorization failed")
        await state.clear()
        return

    await message.answer(comparison_text)
    await state.clear()
