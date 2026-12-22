import logging
import re
import sqlite3
from decimal import Decimal, ROUND_HALF_UP, localcontext
from dataclasses import replace

from aiogram import Router, F
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from storage import (
    delete_progress,
    get_progress,
    get_user,
    ProgressDataError,
    StorageError,
    save_progress,
    save_user,
)
from diagnostic import RISK_LEVEL_LABELS, diagnose
from models import MAX_MONEY_KOPECKS, UserAnswers
from commercial_storage import (
    finalize_diagnostic,
    delete_account_data,
    get_subscription,
    get_subscription_for_cancellation,
    mark_subscription_cancelled,
    accept_privacy_consent,
    has_privacy_consent,
    revoke_privacy_consent,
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
        logging.exception("Cannot verify privacy consent during diagnostic")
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
        save_progress(answers, next_step, message_id)
        answers.last_message_id = message_id
    except (sqlite3.Error, StorageError):
        logging.exception(
            "Cannot save diagnostic progress"
        )
        await message.answer(
            "Не удалось сохранить ответ из-за временной ошибки базы данных. "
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
    "УВЕДОМЛЕНИЕ О ДАННЫХ (версия 2026-12-22)\n\n"
    "Для финансовой диагностики бот обрабатывает ваш Telegram user ID, "
    "ответы о доходах, расходах, долгах, сбережениях и финансовых привычках, "
    "а также незавершённые ответы и результаты диагностики. Эти сведения "
    "сохраняются в прикладной базе данных бота и используются для расчёта "
    "диагностики, плана действий и сохранения прогресса.\n\n"
    "Сообщения передаются через Telegram. Для работы приложения используется "
    "внешний хостинг-провайдер. Точная страна размещения рабочего сервера, "
    "полный список инфраструктурных обработчиков и сроки хранения сейчас "
    "не подтверждены. Поэтому не отправляйте боту номера карт, пароли, "
    "паспортные данные, коды подтверждения или иные лишние сведения.\n\n"
    "Команда /privacy повторно показывает это уведомление. Команда "
    "/revoke_privacy отзывает согласие и удаляет из прикладной базы финансовый "
    "профиль, незавершённую диагностику, результаты, задачи, напоминания, "
    "AI-учёт и ожидающие платёжные намерения. Платёжная история и запись "
    "подписки могут сохраняться для учёта; отмена подписки выполняется отдельно. "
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
    await state.clear()
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception:
        logging.exception("Cannot verify privacy consent during /start")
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
        logging.exception("Cannot persist explicit privacy consent")
        await message.answer(
            "Не удалось сохранить согласие из-за ошибки хранилища. "
            "Согласие не подтверждено, финансовые ответы не собираются. "
            "Попробуй позже."
        )
        return

    await message.answer(
        "Согласие на обработку данных для финансовой диагностики сохранено "
        "(версия 2026-12-22). Теперь можно нажать «Начать диагностику». "
        "Отозвать согласие и удалить финансовые данные можно через /revoke_privacy.",
        reply_markup=get_kb("Начать диагностику"),
    )


@router.message(Command("revoke_privacy"))
async def cmd_revoke_privacy(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(PrivacyActions.revoke_confirmation)
    await message.answer(
        "Отзыв согласия удалит из прикладной базы финансовый профиль, "
        "незавершённую диагностику, результаты, задачи, напоминания и связанные "
        "данные ИИ. Платёжная история и запись подписки сохраняются; подписка "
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
        logging.exception("Cannot revoke financial-data consent")
        await message.answer(
            "Не удалось завершить отзыв согласия из-за ошибки хранилища. "
            "Состояние данных не подтверждено; попробуй позже или обратись в поддержку."
        )
        return
    await state.clear()
    await message.answer(
        "Согласие отозвано. Финансовый профиль, незавершённая диагностика, "
        "результаты, задачи, напоминания и связанные данные ИИ удалены из "
        "прикладной базы. Платёжная история и запись подписки сохранены; "
        "подписка не отменена. История чата Telegram и журналы внешних "
        "платформ этой командой не удаляются. Для новой диагностики потребуется "
        "снова прочитать /privacy (или открыть /accept_privacy) и отдельно нажать "
        "кнопку «Даю согласие на обработку данных»."
    )


@router.message(Command("info"))
async def cmd_info(message: Message):
    await message.answer(
        "10 вопросов -> анализ данных -> план действий. "
        "Уведомление: /privacy; показать уведомление и кнопку согласия: "
        "/accept_privacy; отзыв согласия: /revoke_privacy; удаление аккаунта: /delete_me."
    )

@router.message(Command("delete_me"))
async def cmd_delete_me(message: Message, state: FSMContext):
    """Ask for explicit confirmation before deleting the user's stored records."""
    await state.clear()
    await state.set_state(AccountActions.delete_confirmation)
    await message.answer(
        "Ты запросил удаление своих данных из «Моего Финансового Помощника». "
        "Будут удалены финансовый профиль, незавершённая диагностика, задачи плана, "
        "напоминания, согласие на обработку данных и согласие на ИИ; "
        "подписка будет помечена отменённой. "
        "Платёжные записи сохраняются для учёта. "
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
        subscription = get_subscription_for_cancellation(message.from_user.id)
        if subscription:
            cancelled = await message.bot.edit_user_star_subscription(
                user_id=message.from_user.id,
                telegram_payment_charge_id=subscription["telegram_charge_id"],
                is_canceled=True,
            )
            if not cancelled:
                raise RuntimeError("Telegram did not confirm subscription cancellation")
            # Persist the external cancellation before the all-or-nothing data deletion.
            # A retry then skips the Telegram call if the database deletion fails.
            mark_subscription_cancelled(message.from_user.id)
        delete_account_data(message.from_user.id)
    except Exception:
        logging.exception(
            "Cannot cancel subscription or delete financial records"
        )
        await message.answer(
            "Не удалось завершить удаление данных. Удаление в базе не подтверждено. "
            "Если у тебя была активная подписка, автопродление могло уже отключиться "
            "в Telegram. Проверь статус подписки и повтори УДАЛИТЬ позже; "
            "если проблема повторится, обратись в /paysupport."
        )
        return

    await state.clear()
    await message.answer(
        "Финансовый профиль, незавершённая диагностика, задачи плана, "
        "напоминания, согласие на обработку данных и согласие на ИИ удалены; "
        "платёжные записи сохраняются "
        "для учёта, а подписка помечена отменённой. История сообщений Telegram "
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

    try:
        delete_progress(message.from_user.id)
    except (sqlite3.Error, StorageError):
        logging.exception(
            "Cannot cancel diagnostic progress"
        )
        await message.answer(
            "Не удалось отменить диагностику из-за ошибки базы данных. "
            "Сохранённый прогресс не удалён; попробуй ещё раз позже."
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
        logging.exception("Cannot verify privacy consent")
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
        progress = get_progress(user_id)
        if progress is not None and progress.current_step not in STEP_CONFIG:
            raise ProgressDataError("Saved diagnostic step is unknown")
    except (sqlite3.Error, StorageError):
        logging.exception("Cannot read diagnostic progress")
        await message.answer(
            "Временная ошибка базы данных. Сохранённые ответы не удалены. "
            "Попробуй нажать кнопку ещё раз позже."
        )
        return
    except ProgressDataError:
        logging.exception("Cannot restore diagnostic progress")
        await message.answer(
            "Не удалось безопасно восстановить незавершённую диагностику. "
            "Сохранённые данные не удалены. Если хочешь начать заново, "
            "отправь /cancel, затем нажми «Начать диагностику»."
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
        logging.exception(
            "Cannot calculate diagnostic"
        )
        await message.answer(
            "Не удалось рассчитать результат из-за некорректных данных. "
            "Сохранённый предыдущий профиль не изменён. Обратись в поддержку."
        )
        return

    try:
        subscription = get_subscription(message.from_user.id)
        horizon_days = 90 if subscription and subscription["plan"] == "premium" else 30
        task_titles = list(result.plan)
        if horizon_days == 90:
            task_titles.extend([
                "Контрольная точка 30 дней: пересмотри бюджет и отметь изменения.",
                "Контрольная точка 60 дней: проверь динамику долгов и резерва.",
                "Контрольная точка 90 дней: повтори диагностику и обнови план.",
            ])
        finalize_diagnostic(
            answers,
            result,
            task_titles,
            horizon_days=horizon_days,
        )
    except (sqlite3.Error, StorageError):
        logging.exception("Cannot atomically finalize diagnostic and action plan")
        await message.answer(
            "Не удалось подтвердить завершение диагностики из-за ошибки базы данных. "
            "Повтори последний ответ позже: если результат уже успел сохраниться, "
            "бот покажет его без повторного создания снимка и задач."
        )
        return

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
        f"{result.summary}\n\nПЛАН ДЕЙСТВИЙ:\n"
    )
    for index, action in enumerate(result.plan, 1):
        result_text += f"{index}. {action}\n"

    await message.answer(
        result_text,
        reply_markup=get_kb("Начать диагностику"),
    )
    await state.clear()
    "УВЕДОМЛЕНИЕ О ДАННЫХ (версия 2026-12-22)\n\n"
    "Для финансовой диагностики бот обрабатывает ваш Telegram user ID, "
    "ответы о доходах, расходах, долгах, сбережениях и финансовых привычках, "
    "а также незавершённые ответы и результаты диагностики. Эти сведения "
    "сохраняются в прикладной базе данных бота и используются для расчёта "
    "диагностики, плана действий и сохранения прогресса.\n\n"
    "Сообщения передаются через Telegram. Для работы приложения используется "
    "внешний хостинг-провайдер. Точная страна размещения рабочего сервера, "
    "полный список инфраструктурных обработчиков и сроки хранения сейчас "
    "не подтверждены. Поэтому не отправляйте боту номера карт, пароли, "
    "паспортные данные, коды подтверждения или иные лишние сведения.\n\n"
    "Команда /privacy повторно показывает это уведомление. Команда "
    "/revoke_privacy отзывает согласие и удаляет из прикладной базы финансовый "
    "профиль, незавершённую диагностику, результаты, задачи, напоминания, "
    "AI-учёт и ожидающие платёжные намерения. Платёжная история и запись "
    "подписки могут сохраняться для учёта; отмена подписки выполняется отдельно. "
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
    await state.clear()
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception:
        logging.exception("Cannot verify privacy consent during /start")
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
        logging.exception("Cannot persist explicit privacy consent")
        await message.answer(
            "Не удалось сохранить согласие из-за ошибки хранилища. "
            "Согласие не подтверждено, финансовые ответы не собираются. "
            "Попробуй позже."
        )
        return

    await message.answer(
        "Согласие на обработку данных для финансовой диагностики сохранено "
        "(версия 2026-12-22). Теперь можно нажать «Начать диагностику». "
        "Отозвать согласие и удалить финансовые данные можно через /revoke_privacy.",
        reply_markup=get_kb("Начать диагностику"),
    )


@router.message(Command("revoke_privacy"))
async def cmd_revoke_privacy(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(PrivacyActions.revoke_confirmation)
    await message.answer(
        "Отзыв согласия удалит из прикладной базы финансовый профиль, "
        "незавершённую диагностику, результаты, задачи, напоминания и связанные "
        "данные ИИ. Платёжная история и запись подписки сохраняются; подписка "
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
        logging.exception("Cannot revoke financial-data consent")
        await message.answer(
            "Не удалось завершить отзыв согласия из-за ошибки хранилища. "
            "Состояние данных не подтверждено; попробуй позже или обратись в поддержку."
        )
        return
    await state.clear()
    await message.answer(
        "Согласие отозвано. Финансовый профиль, незавершённая диагностика, "
        "результаты, задачи, напоминания и связанные данные ИИ удалены из "
        "прикладной базы. Платёжная история и запись подписки сохранены; "
        "подписка не отменена. История чата Telegram и журналы внешних "
        "платформ этой командой не удаляются. Для новой диагностики потребуется "
        "снова прочитать /privacy (или открыть /accept_privacy) и отдельно нажать "
        "кнопку «Даю согласие на обработку данных»."
    )


@router.message(Command("info"))
async def cmd_info(message: Message):
    await message.answer(
        "10 вопросов -> анализ данных -> план действий. "
        "Уведомление: /privacy; показать уведомление и кнопку согласия: "
        "/accept_privacy; отзыв согласия: /revoke_privacy; удаление аккаунта: /delete_me."
    )

@router.message(Command("delete_me"))
async def cmd_delete_me(message: Message, state: FSMContext):
    """Ask for explicit confirmation before deleting the user's stored records."""
    await state.clear()
    await state.set_state(AccountActions.delete_confirmation)
    await message.answer(
        "Ты запросил удаление своих данных из «Моего Финансового Помощника». "
        "Будут удалены финансовый профиль, незавершённая диагностика, задачи плана, "
        "напоминания, согласие на обработку данных и согласие на ИИ; "
        "подписка будет помечена отменённой. "
        "Платёжные записи сохраняются для учёта. "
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
        subscription = get_subscription_for_cancellation(message.from_user.id)
        if subscription:
            cancelled = await message.bot.edit_user_star_subscription(
                user_id=message.from_user.id,
                telegram_payment_charge_id=subscription["telegram_charge_id"],
                is_canceled=True,
            )
            if not cancelled:
                raise RuntimeError("Telegram did not confirm subscription cancellation")
            # Persist the external cancellation before the all-or-nothing data deletion.
            # A retry then skips the Telegram call if the database deletion fails.
            mark_subscription_cancelled(message.from_user.id)
        delete_account_data(message.from_user.id)
    except Exception:
        logging.exception(
            "Cannot cancel subscription or delete financial records"
        )
        await message.answer(
            "Не удалось завершить удаление данных. Удаление в базе не подтверждено. "
            "Если у тебя была активная подписка, автопродление могло уже отключиться "
            "в Telegram. Проверь статус подписки и повтори УДАЛИТЬ позже; "
            "если проблема повторится, обратись в /paysupport."
        )
        return

    await state.clear()
    await message.answer(
        "Финансовый профиль, незавершённая диагностика, задачи плана, "
        "напоминания, согласие на обработку данных и согласие на ИИ удалены; "
        "платёжные записи сохраняются "
        "для учёта, а подписка помечена отменённой. История сообщений Telegram "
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

    try:
        delete_progress(message.from_user.id)
    except (sqlite3.Error, StorageError):
        logging.exception(
            "Cannot cancel diagnostic progress"
        )
        await message.answer(
            "Не удалось отменить диагностику из-за ошибки базы данных. "
            "Сохранённый прогресс не удалён; попробуй ещё раз позже."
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
        logging.exception("Cannot verify privacy consent")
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
        progress = get_progress(user_id)
        if progress is not None and progress.current_step not in STEP_CONFIG:
            raise ProgressDataError("Saved diagnostic step is unknown")
    except (sqlite3.Error, StorageError):
        logging.exception("Cannot read diagnostic progress")
        await message.answer(
            "Временная ошибка базы данных. Сохранённые ответы не удалены. "
            "Попробуй нажать кнопку ещё раз позже."
        )
        return
    except ProgressDataError:
        logging.exception("Cannot restore diagnostic progress")
        await message.answer(
            "Не удалось безопасно восстановить незавершённую диагностику. "
            "Сохранённые данные не удалены. Если хочешь начать заново, "
            "отправь /cancel, затем нажми «Начать диагностику»."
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

    await state.update_data(user_answers=answers)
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
        logging.exception(
            "Cannot calculate diagnostic"
        )
        await message.answer(
            "Не удалось рассчитать результат из-за некорректных данных. "
            "Сохранённый предыдущий профиль не изменён. Обратись в поддержку."
        )
        return

    try:
        subscription = get_subscription(message.from_user.id)
        horizon_days = 90 if subscription and subscription["plan"] == "premium" else 30
        task_titles = list(result.plan)
        if horizon_days == 90:
            task_titles.extend([
                "Контрольная точка 30 дней: пересмотри бюджет и отметь изменения.",
                "Контрольная точка 60 дней: проверь динамику долгов и резерва.",
                "Контрольная точка 90 дней: повтори диагностику и обнови план.",
            ])
        finalize_diagnostic(
            answers,
            result,
            task_titles,
            horizon_days=horizon_days,
        )
    except sqlite3.Error:
        logging.exception("Cannot atomically finalize diagnostic and action plan")
        await message.answer(
            "Не удалось завершить диагностику из-за ошибки базы данных. "
            "Предыдущий профиль и сохранённый прогресс не изменены; "
            "повтори последний ответ позже."
        )
        return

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
        f"{result.summary}\n\nПЛАН ДЕЙСТВИЙ:\n"
    )
    for index, action in enumerate(result.plan, 1):
        result_text += f"{index}. {action}\n"

    await message.answer(
        result_text,
        reply_markup=get_kb("Начать диагностику"),
    )
    await state.clear()
