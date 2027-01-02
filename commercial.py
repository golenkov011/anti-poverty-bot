"""Paid plans, Telegram Stars billing, progress, reminders and AI chat."""
import asyncio
import hashlib
import logging
import os
import re
import uuid

from app.safe_logging import log_exception_safely
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from datetime import datetime, timedelta, timezone

from aiogram import F, Router, Bot
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    BotSubscriptionUpdated,
    CallbackQuery,
    Update,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from ai_assistant import ai_is_configured, answer_financial_question, estimate_max_cost_kopecks
from admin_payment_event_review_service import promote_payment_event_to_review
from external_operation import ExternalOperationStatus
from payment_confirmation_service import (
    record_telegram_payment_event as record_durable_telegram_payment_event,
    review_telegram_payment_event,
    settle_telegram_payment_event,
    create_premium_plan_for_payment,
    reconcile_telegram_payment_event_as_processed,
)
from transaction_uow import (
    PaymentEventReviewStatus,
    PaymentEventReconciliationStatus,
    PaymentSettlementStatus,
)
from subscription_update_service import (
    record_subscription_update,
    apply_subscription_update,
    reconcile_canceled_subscription_operation,
)
from subscription_cancellation_service import (
    CancellationReviewAcknowledgementStatus,
    acknowledge_chain_cancel_review,
)
from payment_intent_service import (
    reserve_payment_invoice_operation,
    start_payment_invoice_operation,
    finish_payment_invoice_operation,
    claim_payment_intent_checkout,
)
from commercial_storage import (
    accept_terms,
    _plan_task_due_days,
    advance_reminder,
    fail_ai_request_by_id,
    settle_ai_request_by_id,
    utc_now,
    get_due_reminders,
    is_reminder_due,
    get_due_task_reminder_candidates,
    get_task_reminder_delivery_snapshot,
    advance_task_reminder,
    save_expense_breakdown_uow,
    get_expense_breakdown_uow,
    delete_expense_breakdown_uow,
    cleanup_expired_expense_breakdowns,
    get_payment_intent,
    get_payment_by_charge_id,
    has_unresolved_payment_activity,
    record_orphan_star_payment_for_refund,
    get_subscription,
    get_subscription_for_cancellation,
    has_accepted_terms,
    has_privacy_consent,
    get_tasks_with_consent,
    get_plan_history_with_consent,
    get_archived_open_tasks_with_consent,
    get_telegram_payment_event,
    list_pending_telegram_payment_events,
    list_pending_ai_requests,
    get_operational_queue_summary,
    list_unresolved_external_operations,
    prepare_ai_request_reconciliation,
    claim_ai_request_reconciliation,
    reconcile_ai_request,
    list_confirmed_payment_reviews,
    prepare_payment_recovery_confirmation,
    claim_payment_recovery_confirmation,
    release_payment_recovery_confirmation,
    list_payment_recovery_confirmations,
    recover_confirmed_first_payment,
    prepare_payment_renewal_recovery_confirmation,
    recover_confirmed_renewal_payment,
    list_telegram_subscription_chains,
    get_telegram_subscription_chain,
    prepare_chain_cancel_confirmation,
    claim_chain_cancel_confirmation,
    finish_chain_cancel_confirmation,
    list_chain_cancel_confirmations,
    list_acknowledged_chain_cancel_confirmations,
    get_reminder_settings_uow,
    update_reminder_settings_uow,
    task_progress,
    get_plan_adherence,
    get_task_schedule_history_with_consent,
    get_repeatedly_rescheduled_tasks,
    _user_data_transaction_manager,
    authorize_sensitive_data_delivery,
    authorize_paid_followup_delivery,
    PRIVACY_NOTICE_VERSION,
)
from reminder_dispatch import (
    prepare_occurrence_claim,
    authorize_and_mark_running,
    finalize_reminder_success,
    finalize_reminder_unknown,
    recover_active_occurrence,
)
from reminder_repository import ReminderSourceKind

from diagnostic import diagnose
from financial_tools import (
    DebtItem, ExpenseItem, analyze_expenses, calculate_savings_scenario, plan_debt_repayment,
)
from models import MAX_MONEY_KOPECKS

router = Router()
# Financial profiles, subscription state and AI conversations are private-chat only.
router.message.filter(F.chat.type == "private")
TERMS_VERSION = "2026-12-21"
RECURRING_CONSENT_VERSION = "2026-12-29-v1"
SUBSCRIPTION_PERIOD_SECONDS = 30 * 24 * 60 * 60


class ExpenseAnalysisForm(StatesGroup):
    entering = State()


class DebtPlanForm(StatesGroup):
    monthly_income = State()
    essential_expenses = State()
    other_fixed_expenses = State()
    debts = State()
    strategy = State()
    extra_payment = State()

class SavingsPlanForm(StatesGroup):
    target = State()
    current = State()
    monthly_contribution = State()
    horizon = State()


def _parse_ruble_amount(value: str) -> int:
    """Parse a non-negative ruble amount into bounded integer kopecks."""
    raw = (value or "").strip().replace(",", ".")
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", raw):
        raise ValueError("Укажи неотрицательную сумму в рублях, например 25000 или 25000,50")
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("Некорректная сумма") from exc
    scaled = amount * 100
    if not amount.is_finite() or scaled != scaled.to_integral_value():
        raise ValueError("Сумма должна быть указана с точностью до копеек")
    kopecks = int(scaled)
    if kopecks > MAX_MONEY_KOPECKS:
        raise ValueError("Сумма превышает допустимый диапазон")
    return kopecks


def parse_debt_line(value: str) -> DebtItem:
    """Parse: name | balance RUB | minimum RUB | annual rate % or - | overdue yes/no."""
    parts = [part.strip() for part in (value or "").split("|")]
    if len(parts) != 5:
        raise ValueError(
            "Формат: Название | остаток | минимальный платёж | ставка % или - | просрочка Да/Нет"
        )
    name, balance_text, minimum_text, rate_text, overdue_text = parts
    if not 1 <= len(name) <= 60 or any(ord(char) < 32 for char in name):
        raise ValueError("Название долга должно содержать от 1 до 60 символов без управляющих символов")
    balance = _parse_ruble_amount(balance_text)
    minimum = _parse_ruble_amount(minimum_text)
    rate = None
    if rate_text != "-":
        normalized_rate = rate_text.replace(",", ".")
        if not re.fullmatch(r"\d+(?:\.\d{1,2})?", normalized_rate):
            raise ValueError("Ставка должна быть числом в процентах или символом -")
        try:
            rate_value = Decimal(normalized_rate)
        except InvalidOperation as exc:
            raise ValueError("Некорректная ставка") from exc
        basis_points = rate_value * 100
        if (
            not rate_value.is_finite()
            or basis_points != basis_points.to_integral_value()
            or basis_points < 0
            or basis_points > 100_000
        ):
            raise ValueError("Ставка должна быть от 0 до 1000 процентов")
        rate = int(basis_points)
    overdue_value = overdue_text.casefold()
    if overdue_value not in {"да", "нет"}:
        raise ValueError("В последнем поле укажи Да или Нет")
    return DebtItem(
        name=name,
        balance_kopecks=balance,
        minimum_payment_kopecks=minimum,
        annual_rate_bps=rate,
        overdue=(overdue_value == "да"),
    )


def parse_expense_line(value: str) -> ExpenseItem:
    """Parse one private expense line: category — amount in whole rubles/kopecks."""
    raw = value or ""
    parsed = None
    for separator in re.finditer(r"[—:-]", raw):
        category_candidate = raw[:separator.start()].strip()
        amount_candidate = raw[separator.end():].strip()
        if (
            category_candidate
            and not category_candidate.endswith(("—", ":", "-"))
            and re.fullmatch(r"\d+(?:[,.]\d{1,2})?", amount_candidate)
        ):
            parsed = (category_candidate, amount_candidate)
            break
    if parsed is None:
        raise ValueError("Use the format: category — amount, e.g. Food — 12000")
    category, amount_text = parsed
    if len(category) > 40:
        raise ValueError("Category must contain 1 to 40 characters")
    amount_text = amount_text.replace(",", ".")
    from decimal import InvalidOperation
    try:
        amount = Decimal(amount_text)
    except InvalidOperation as exc:
        raise ValueError("Invalid expense amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Expense amount must be non-negative")
    scaled = amount * 100
    if scaled != scaled.to_integral_value():
        raise ValueError("Expense amount cannot contain fractions of a kopeck")
    amount_kopecks = int(scaled)
    if amount_kopecks > MAX_MONEY_KOPECKS:
        raise ValueError("Expense amount exceeds the supported range")
    return ExpenseItem(category=category, amount_kopecks=amount_kopecks)

PLANS = {
    "helper": {
        "title": "Антибедность — Помощник",
        "description": "Подписка на 30 дней: ИИ-диалог, план действий и контроль прогресса на 30 дней.",
        "env_price": "PLAN_HELPER_STARS",
        "quota": 10,
    },
    "premium": {
        "title": "Антибедность — Премиум",
        "description": "Подписка на 30 дней: расширенный ИИ-диалог и план действий с горизонтом 90 дней.",
        "env_price": "PLAN_PREMIUM_STARS",
        "quota": 30,
    },
}


def _redact_question(value: str) -> str:
    """Mask obvious direct identifiers before sending a question to an AI provider."""
    value = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", "[скрытый email]", value, flags=re.I)
    value = re.sub(r"(?<!\d)\+?\d[\d ()-]{8,}\d(?!\d)", "[скрытый номер]", value)
    value = re.sub(r"(?<!\d)\d{12,19}(?!\d)", "[скрытые цифры]", value)
    return value[:1500]


def _plan_price(plan: str):
    raw = os.getenv(PLANS[plan]["env_price"], "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if 1 <= value <= 10000 else None


def _terms_text() -> str:
    return (
        "УСЛОВИЯ СЕРВИСА «АНТИБЕДНОСТЬ»\n\n"
        "Сервис помогает вести личный бюджет и планировать бытовые финансовые действия. "
        "Он не является банком, кредитором, инвестиционным или юридическим консультантом "
        "и не гарантирует улучшение финансового положения.\n\n"
        "Платные цифровые функции в Telegram оплачиваются Telegram Stars (XTR). "
        "Доступ предоставляется после подтверждения платежа Telegram на срок подписки. "
        "Вопросы по платежам: /paysupport.\n\n"
        "Перед коммерческим запуском владелец сервиса должен опубликовать полные "
        "юридические условия, политику конфиденциальности, сведения об операторе "
        "персональных данных, порядке возвратов и поддержки. Эта краткая памятка "
        "не заменяет такие документы. Пока документы не утверждены, реальные "
        "продажи должны оставаться выключенными.\n\n"
        "Чтобы подтвердить ознакомление с этой версией кратких условий, нажми кнопку ниже. "
        "Полные юридические документы должны быть опубликованы до включения продаж."
    )


def _terms_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Ознакомился с условиями",
            callback_data="accept_terms",
        )
    ]])


@router.message(Command("terms"))
async def terms(message: Message):
    await message.answer(_terms_text(), reply_markup=_terms_keyboard())


@router.message(Command("accept_terms"))
async def accept_terms_handler(message: Message):
    await message.answer(_terms_text(), reply_markup=_terms_keyboard())


def _callback_is_from_own_private_chat(query: CallbackQuery) -> bool:
    """Accept sensitive callbacks only from the clicking user's private chat."""
    message = query.message
    chat = getattr(message, "chat", None)
    user = getattr(query, "from_user", None)
    return (
        message is not None
        and chat is not None
        and user is not None
        and getattr(chat, "type", None) == "private"
        and getattr(chat, "id", None) == getattr(user, "id", None)
    )


@router.callback_query(F.data == "accept_terms")
async def accept_terms_callback(query: CallbackQuery):
    if (
        query.message is None
        or not callable(getattr(query.message, "answer", None))
        or not _callback_is_from_own_private_chat(query)
    ):
        await query.answer("Открой условия в личном чате с ботом.")
        return
    try:
        accept_terms(query.from_user.id, TERMS_VERSION)
    except Exception as exc:
        logging.error(
            "Terms acceptance storage failed (exception_type=%s)",
            type(exc).__name__,
        )
        await query.answer("Не удалось сохранить подтверждение. Попробуй позже.", show_alert=True)
        return
    await query.answer("Подтверждение сохранено.")
    await query.message.answer(
        "Подтверждение ознакомления с краткими условиями зафиксировано. "
        "Это не заменяет полные юридические документы сервиса."
    )


@router.message(Command("plans"))
async def plans(message: Message):
    helper_price = _plan_price("helper")
    premium_price = _plan_price("premium")
    helper = f"{helper_price} ⭐ / 30 дней" if helper_price else "цена ещё не настроена"
    premium = f"{premium_price} ⭐ / 30 дней" if premium_price else "цена ещё не настроена"
    try:
        subscription = get_subscription(message.from_user.id)
    except Exception as exc:
        logging.error("Could not read subscription for tariff screen (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось проверить текущий доступ. Попробуй открыть тарифы позже.")
        return
    current = (
        f"\nТекущий доступ: {subscription['plan']} до {subscription['expires_at']} UTC."
        if subscription else "\nАктивной платной подписки нет."
    )
    buttons = []
    if helper_price:
        buttons.append([InlineKeyboardButton(
            text=f"Выбрать Помощник · {helper_price} ⭐ / 30 дней",
            callback_data="buy:helper",
        )])
    if premium_price:
        buttons.append([InlineKeyboardButton(
            text=f"Выбрать Премиум · {premium_price} ⭐ / 30 дней",
            callback_data="buy:premium",
        )])
    await message.answer(
        "ТАРИФЫ «АНТИБЕДНОСТЬ»\n\n"
        "Бесплатно — первичная диагностика и базовый план.\n"
        f"Помощник — {helper}: доступ на 30 дней, до 10 ИИ-вопросов и план сопровождения на 30 дней.\n"
        f"Премиум — {premium}: доступ на 30 дней, до 30 ИИ-вопросов и план действий с горизонтом 90 дней.\n"
        "Детальный анализ расходов, расчёт приоритетов погашения долгов и планирование накоплений доступны в обоих платных тарифах.\n"
        "В платное сопровождение также входят недельный календарь задач (/calendar), перенос срока задачи (/reschedule), история планов (/plan_history), контроль выполнения и прогресса.\n"
        + current
        + "\n\nОплата производится в Telegram Stars. Покупка доступна только после включения платежей владельцем; до этого кнопка сообщит, что продажи выключены.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None,
    )


@router.callback_query(F.data.in_({"buy:helper", "buy:premium"}))
async def buy_plan_callback(query: CallbackQuery):
    if (
        not isinstance(query.message, Message)
        or not _callback_is_from_own_private_chat(query)
    ):
        await query.answer("Открой тарифы в личном чате с ботом.")
        return
    await query.answer()
    plan = query.data.split(":", 1)[1]
    await _buy(query.message, plan, user_id=query.from_user.id)


async def _scan_unrecorded_paid_invoices(
    bot,
    *,
    user_id: int | None = None,
    max_pages: int = 100,
) -> tuple[list[dict], bool]:
    """Scan Telegram Stars history in pages; never infer or activate access."""
    offset = 0
    candidates = []
    seen_charge_ids = set()
    complete = False
    for _ in range(max_pages):
        history = await bot.get_star_transactions(offset=offset, limit=100)
        transactions = list(getattr(history, "transactions", []) or [])
        if not transactions:
            complete = True
            break
        for transaction in transactions:
            charge_id = getattr(transaction, "id", None)
            if not charge_id or charge_id in seen_charge_ids:
                continue
            seen_charge_ids.add(charge_id)
            source = getattr(transaction, "source", None)
            source_user = getattr(source, "user", None)
            payload = getattr(source, "invoice_payload", None)
            if (
                getattr(source, "type", None) != "user"
                or getattr(source, "transaction_type", None) != "invoice_payment"
                or not getattr(source_user, "id", None)
                or (user_id is not None and source_user.id != user_id)
                or not payload
                or getattr(transaction, "amount", 0) <= 0
            ):
                continue
            intent = get_payment_intent(payload)
            if (
                intent is None
                or intent["currency"] != "XTR"
                or intent["plan"] not in PLANS
                or intent["amount"] != transaction.amount
                or (user_id is not None and intent["user_id"] != user_id)
                or intent["user_id"] != source_user.id
            ):
                continue
            if get_payment_by_charge_id(charge_id) is not None:
                continue
            transaction_date = getattr(transaction, "date", None)
            candidates.append({
                "charge_id": charge_id,
                "user_id": intent["user_id"],
                "plan": intent["plan"],
                "amount": transaction.amount,
                "date": (
                    datetime.fromtimestamp(transaction_date, tz=timezone.utc)
                    if isinstance(transaction_date, (int, float))
                    else None
                ),
                "payload": payload,
            })
        offset += len(transactions)
        if len(transactions) < 100:
            complete = True
            break
    return candidates, complete


async def _telegram_history_confirms_orphan_first_payment(bot, event) -> bool:
    """Require a complete Telegram Stars scan and one exact unrecorded invoice match."""
    if (
        event is None
        or event["currency"] != "XTR"
        or event["is_recurring"] != 1
        or event["is_first_recurring"] != 1
        or not event["expires_at"]
    ):
        return False
    try:
        candidates, complete = await _scan_unrecorded_paid_invoices(
            bot, user_id=event["user_id"]
        )
    except Exception as exc:
        logging.error(
            "Could not verify orphan payment against Telegram history (exception_type=%s)",
            type(exc).__name__,
        )
        return False
    if not complete:
        return False
    exact = [
        item for item in candidates
        if item["charge_id"] == event["charge_id"]
        and item["user_id"] == event["user_id"]
        and item["payload"] == event["payload"]
        and item["amount"] == event["amount"]
    ]
    same_payload = [
        item for item in candidates
        if item["user_id"] == event["user_id"]
        and item["payload"] == event["payload"]
    ]
    return len(exact) == 1 and len(same_payload) == 1


async def _scan_multiple_paid_invoice_payloads(
    bot,
    *,
    max_pages: int = 100,
) -> tuple[list[dict], bool]:
    """Find users with multiple distinct paid invoice payloads; never infer active status."""
    offset = 0
    by_user = {}
    seen_charge_ids = set()
    complete = False
    for _ in range(max_pages):
        history = await bot.get_star_transactions(offset=offset, limit=100)
        transactions = list(getattr(history, "transactions", []) or [])
        if not transactions:
            complete = True
            break
        for transaction in transactions:
            charge_id = getattr(transaction, "id", None)
            if not charge_id or charge_id in seen_charge_ids:
                continue
            seen_charge_ids.add(charge_id)
            source = getattr(transaction, "source", None)
            source_user = getattr(source, "user", None)
            user_id = getattr(source_user, "id", None)
            payload = getattr(source, "invoice_payload", None)
            amount = getattr(transaction, "amount", 0)
            if (
                getattr(source, "type", None) != "user"
                or getattr(source, "transaction_type", None) != "invoice_payment"
                or not user_id
                or not payload
                or amount <= 0
            ):
                continue
            intent = get_payment_intent(payload)
            if (
                intent is None
                or intent["user_id"] != user_id
                or intent["currency"] != "XTR"
                or intent["amount"] != amount
                or intent["plan"] not in PLANS
            ):
                continue
            user_chains = by_user.setdefault(user_id, {})
            chain = user_chains.setdefault(payload, {
                "payload": payload,
                "plan": intent["plan"],
                "amount": amount,
                "payment_count": 0,
                "latest_date": None,
            })
            chain["payment_count"] += 1
            transaction_date = getattr(transaction, "date", None)
            if isinstance(transaction_date, (int, float)):
                date_value = datetime.fromtimestamp(transaction_date, tz=timezone.utc)
                if chain["latest_date"] is None or date_value > chain["latest_date"]:
                    chain["latest_date"] = date_value
        offset += len(transactions)
        if len(transactions) < 100:
            complete = True
            break

    findings = [
        {"user_id": user_id, "chains": list(chains.values())}
        for user_id, chains in by_user.items()
        if len(chains) > 1
    ]
    findings.sort(key=lambda item: item["user_id"])
    return findings, complete


async def _has_unrecorded_paid_invoice(bot, user_id: int) -> bool:
    """Fail closed if the complete bounded Telegram history scan cannot finish."""
    candidates, complete = await _scan_unrecorded_paid_invoices(bot, user_id=user_id)
    if not complete:
        raise RuntimeError("Telegram Stars history scan reached its safety page limit")
    return bool(candidates)


def _recurring_consent_disclosure(plan: str, amount: int) -> str:
    """Return the exact recurring-billing disclosure shown before invoice creation."""
    period_days = SUBSCRIPTION_PERIOD_SECONDS // (24 * 60 * 60)
    return (
        "Подтверждение автопродления\n"
        f"Тариф: {PLANS[plan]['title']}\n"
        f"Стоимость: {amount} XTR (Telegram Stars) за каждые {period_days} дней.\n\n"
        "Подписка автоматически продлевается каждые 30 дней. Telegram будет "
        "повторно списывать указанную сумму за каждый следующий период, пока "
        "автопродление не отключено.\n\n"
        "Отключить автопродление можно командой /cancel_subscription. После "
        "отключения доступ сохранится до окончания уже оплаченного периода."
    )


async def _buy(
    message: Message, plan: str, user_id: int | None = None,
    recurring_consent_action_id: str | None = None,
):
    if os.getenv("PAYMENTS_ENABLED", "").strip() != "1":
        await message.answer("Оплата пока выключена. Коммерческий запуск ещё не разрешён.")
        return
    if os.getenv("PAYMENTS_TERMS_APPROVED", "").strip() != "1":
        await message.answer(
            "Продажи заблокированы до утверждения полных условий, политики "
            "конфиденциальности и порядка возвратов."
        )
        return
    if not os.getenv("SUPPORT_CONTACT", "").strip():
        await message.answer("Продажи заблокированы: владелец ещё не настроил контакт поддержки.")
        return
    admin_id = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_id.isdigit():
        await message.answer("Продажи заблокированы: не настроен ответственный администратор для возвратов.")
        return
    user_id = message.from_user.id if user_id is None else user_id
    try:
        active_subscription = get_subscription(user_id)
        auto_renewing_subscription = get_subscription_for_cancellation(user_id)
        terms_accepted = has_accepted_terms(user_id, TERMS_VERSION)
    except Exception as exc:
        logging.error(
            "Purchase eligibility check failed (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось безопасно проверить подписку и принятие условий. "
            "Новый счёт не создан; попробуй позже."
        )
        return
    if active_subscription is not None or auto_renewing_subscription is not None:
        existing = active_subscription or auto_renewing_subscription
        if active_subscription is None:
            notice = (
                "Срок доступа уже истёк, но автопродление ещё включено. "
                "Сначала отключи его командой /cancel_subscription."
            )
        else:
            notice = (
                f"У тебя уже действует тариф «{existing['plan']}» до "
                f"{existing['expires_at']} UTC."
            )
        await message.answer(
            notice + " Чтобы избежать двойного списания, новую подписку пока нельзя купить. "
            "При необходимости отключи автопродление: /cancel_subscription."
        )
        return
    if not terms_accepted:
        await message.answer("Сначала ознакомься с условиями: /terms, затем отправь /accept_terms.")
        return
    amount = _plan_price(plan)
    if amount is None:
        await message.answer("Цена тарифа не настроена. Покупка временно недоступна.")
        return
    try:
        unresolved_payment = has_unresolved_payment_activity(user_id)
    except Exception as exc:
        logging.error(
            "Could not check unresolved payment activity before purchase (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось проверить незавершённые платежи. Чтобы избежать двойного списания, "
            "новый счёт пока не создан. Попробуй позже или обратись в /paysupport."
        )
        return
    if unresolved_payment:
        await message.answer(
            "У тебя есть подтверждённый Telegram-платёж или возврат, который ещё не завершён "
            "в журнале сервиса. Новый счёт пока не создаётся, чтобы избежать двойного списания. "
            "Обратись в /paysupport для сверки."
        )
        return
    try:
        orphan_payment = await _has_unrecorded_paid_invoice(message.bot, user_id)
    except Exception as exc:
        logging.error(
            "Could not reconcile Telegram Stars history before purchase (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось проверить историю предыдущих платежей Telegram. "
            "Чтобы избежать двойного списания, новый счёт пока не создан. Попробуй позже."
        )
        return
    if orphan_payment:
        await message.answer(
            "В истории Telegram найден подтверждённый платёж, которого пока нет в журнале "
            "сервиса. Не оплачивай повторно. Напиши /paysupport для сверки и восстановления доступа."
        )
        return
    disclosure = _recurring_consent_disclosure(plan, amount)
    if recurring_consent_action_id is None:
        await message.answer(
            disclosure,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text="Согласен на автопродление и продолжить",
                        callback_data=(
                            f"recurring_accept:{plan}:{amount}:{RECURRING_CONSENT_VERSION}"
                        ),
                    )
                ]]
            ),
        )
        return
    if message.text != disclosure:
        await message.answer(
            "Условия автопродления изменились. Запроси покупку тарифа заново, "
            "прочитай актуальное уведомление и подтверди его."
        )
        return
    recurring_consent_text_hash = hashlib.sha256(
        disclosure.encode("utf-8")
    ).hexdigest()
    recurring_consent_accepted_at = utc_now()
    payload = f"ab:{plan}:{user_id}:{uuid.uuid4().hex[:16]}"
    try:
        operation_id = reserve_payment_invoice_operation(
            user_id=user_id,
            plan=plan,
            amount=amount,
            payload=payload,
            subscription_period_days=SUBSCRIPTION_PERIOD_SECONDS // (24 * 60 * 60),
            recurring_consent_version=RECURRING_CONSENT_VERSION,
            recurring_consent_text_hash=recurring_consent_text_hash,
            recurring_consent_accepted_at=recurring_consent_accepted_at,
            recurring_consent_action_id=recurring_consent_action_id,
        )
    except Exception as exc:
        logging.error(
            "Could not reserve payment intent and external operation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось безопасно подготовить счёт. Попробуй позже.")
        return
    if operation_id is None:
        await message.answer(
            "У тебя уже есть незавершённый счёт. Заверши оплату или подожди 30 минут, "
            "после чего можно будет запросить новый."
        )
        return

    try:
        lease_token, fencing_version = start_payment_invoice_operation(
            user_id=user_id,
            operation_id=operation_id,
        )
    except Exception as exc:
        logging.error(
            "Could not claim invoice-link operation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Счёт зарезервирован, но запрос к Telegram не был начат. "
            "Не создавай новый счёт повторно; если проблема сохранится, обратись в /paysupport."
        )
        return

    # Telegram is called only after the PREPARED -> CLAIMED -> RUNNING transaction commits.
    try:
        invoice_url = await message.bot.create_invoice_link(
            title=PLANS[plan]["title"],
            description=PLANS[plan]["description"],
            payload=payload,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=PLANS[plan]["title"], amount=amount)],
            subscription_period=SUBSCRIPTION_PERIOD_SECONDS,
        )
    except Exception as exc:
        definitive_rejection = isinstance(exc, TelegramBadRequest)
        target = (
            ExternalOperationStatus.RETRYABLE_FAILURE
            if definitive_rejection
            else ExternalOperationStatus.UNKNOWN
        )
        try:
            finish_payment_invoice_operation(
                user_id=user_id,
                operation_id=operation_id,
                lease_token=lease_token,
                fencing_version=fencing_version,
                target=target,
                payload=payload if definitive_rejection else None,
            )
        except Exception as storage_exc:
            logging.error(
                "Could not persist invoice-link outcome (exception_type=%s)",
                type(storage_exc).__name__,
            )
        if definitive_rejection:
            log_exception_safely("Telegram rejected Stars subscription link creation")
            await message.answer("Telegram отклонил создание счёта. Попробуй позже.")
            return

        log_exception_safely("Uncertain outcome creating Telegram Stars subscription link")
        try:
            await message.answer(
                "Не удалось получить подтверждение создания счёта. Возможно, Telegram "
                "уже создал его. Не запрашивай и не оплачивай новый счёт повторно. "
                "Если счёт не появился, обратись в /paysupport."
            )
        except Exception:
            log_exception_safely("Could not send invoice creation uncertainty notice")
        return

    try:
        finish_payment_invoice_operation(
            user_id=user_id,
            operation_id=operation_id,
            lease_token=lease_token,
            fencing_version=fencing_version,
            target=ExternalOperationStatus.SUCCEEDED,
        )
    except Exception as exc:
        logging.error(
            "Could not confirm created invoice-link operation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Telegram мог создать счёт, но сервис не подтвердил запись результата. "
            "Не запрашивай и не оплачивай новый счёт повторно; обратись в /paysupport."
        )
        return

    try:
        await message.answer(
            "Нажми кнопку ниже, чтобы оформить подписку на 30 дней через Telegram Stars.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="Оплатить подписку", url=invoice_url)]
                ]
            ),
        )
    except Exception:
        # The URL may already have reached the user. Keep the intent pending:
        # marking it failed could make a later confirmed charge unrecoverable.
        log_exception_safely("Could not deliver Telegram Stars subscription link")
        try:
            await message.answer(
                "Не удалось подтвердить доставку сообщения со счётом. Возможно, счёт уже "
                "создан и отправлен. Не запрашивай и не оплачивай новый счёт повторно. "
                "Проверь сообщения от бота; если счёт не виден, обратись в /paysupport."
            )
        except Exception:
            log_exception_safely("Could not send invoice delivery uncertainty notice")


@router.message(Command("buy_helper"))
async def buy_helper(message: Message):
    await _buy(message, "helper")


@router.message(Command("buy_premium"))
async def buy_premium(message: Message):
    await _buy(message, "premium")


@router.callback_query(F.data.startswith("recurring_accept:"))
async def accept_recurring_consent(callback: CallbackQuery):
    message = callback.message
    if (
        message is None
        or message.chat.type != "private"
        or message.chat.id != callback.from_user.id
    ):
        await callback.answer("Подтверждение доступно только в личном чате с ботом.", show_alert=True)
        return
    try:
        parts = (callback.data or "").split(":")
        if len(parts) != 4 or parts[0] != "recurring_accept":
            raise ValueError("invalid recurring consent callback")
        plan = parts[1]
        accepted_amount = int(parts[2])
        version = parts[3]
        current_amount = _plan_price(plan) if plan in PLANS else None
        current_disclosure = (
            _recurring_consent_disclosure(plan, current_amount)
            if current_amount is not None else None
        )
        if (
            version != RECURRING_CONSENT_VERSION
            or current_amount is None
            or accepted_amount != current_amount
            or message.text != current_disclosure
        ):
            await callback.answer(
                "Условия или цена изменились. Запроси тариф заново и подтверди актуальные условия.",
                show_alert=True,
            )
            return
    except (TypeError, ValueError):
        await callback.answer("Не удалось проверить подтверждение. Запроси тариф заново.", show_alert=True)
        return

    await callback.answer()
    await _buy(
        message,
        plan,
        user_id=callback.from_user.id,
        recurring_consent_action_id=callback.id,
    )


@router.pre_checkout_query()
async def validate_pre_checkout(query: PreCheckoutQuery):
    valid = False
    try:
        intent = get_payment_intent(query.invoice_payload)
        plan = intent["plan"] if intent is not None else None
        current_amount = _plan_price(plan) if plan in PLANS else None
        disclosure = (
            _recurring_consent_disclosure(plan, current_amount)
            if current_amount is not None else None
        )
        disclosure_hash = (
            hashlib.sha256(disclosure.encode("utf-8")).hexdigest()
            if disclosure is not None else None
        )
        valid = (
            os.getenv("PAYMENTS_ENABLED", "").strip() == "1"
            and os.getenv("PAYMENTS_TERMS_APPROVED", "").strip() == "1"
            and bool(os.getenv("SUPPORT_CONTACT", "").strip())
            and os.getenv("ADMIN_TELEGRAM_ID", "").strip().isdigit()
            and has_accepted_terms(query.from_user.id, TERMS_VERSION)
            and query.currency == "XTR"
            and intent is not None
            and intent["user_id"] == query.from_user.id
            and intent["amount"] == current_amount == query.total_amount
            and disclosure_hash is not None
        )
        if valid:
            valid = claim_payment_intent_checkout(
                payload=query.invoice_payload,
                user_id=query.from_user.id,
                currency=query.currency,
                amount=query.total_amount,
                query_id=query.id,
                allowed_plans=tuple(PLANS),
                subscription_period_days=SUBSCRIPTION_PERIOD_SECONDS // (24 * 60 * 60),
                expected_recurring_consent_version=RECURRING_CONSENT_VERSION,
                expected_recurring_consent_text_hash=disclosure_hash,
                expected_recurring_consent_period_days=SUBSCRIPTION_PERIOD_SECONDS // (24 * 60 * 60),
            )
    except Exception:
        log_exception_safely("Could not validate Telegram pre-checkout query")
    await query.answer(
        ok=bool(valid),
        error_message=None if valid else "Счёт недействителен или уже использован.",
    )


@router.subscription()
async def subscription_updated(
    event: BotSubscriptionUpdated,
    event_update: Update,
    bot: Bot,
):
    """Persist the provider update first, then apply its local state in a fenced UoW."""
    if event.state not in {"canceled", "active", "failed"}:
        logging.warning("Unknown Telegram subscription state received")
        return
    bot_identity = str(bot.id)
    try:
        receipt_result = record_subscription_update(
            bot_identity=bot_identity,
            update_id=event_update.update_id,
            user_id=event.user.id,
            invoice_payload=event.invoice_payload,
            state=event.state,
        )
        if receipt_result == "conflict":
            logging.warning("Conflicting Telegram subscription update identity was retained for review")
            return
    except Exception as exc:
        logging.error(
            "Could not persist Telegram subscription update receipt (exception_type=%s)",
            type(exc).__name__,
        )
        return

    try:
        result = apply_subscription_update(
            bot_identity=bot_identity,
            update_id=event_update.update_id,
            user_id=event.user.id,
        )
        if event.state == "canceled" and result in {"processed", "already_processed"}:
            reconciliation = reconcile_canceled_subscription_operation(
                bot_identity=bot_identity,
                update_id=event_update.update_id,
                user_id=event.user.id,
            )
            if reconciliation not in {"reconciled", "already_reconciled", "no_matching_cancellation_operation"}:
                logging.warning(
                    "Telegram canceled update did not reconcile a cancellation operation (result=%s)",
                    reconciliation,
                )
        if result == "needs_review":
            logging.warning(
                "Telegram subscription update was retained for manual review (state=%s)",
                event.state,
            )
        elif result == "already_processed":
            logging.info("Duplicate Telegram subscription update was ignored")
        elif event.state == "failed":
            logging.info(
                "Telegram reported a failed renewal payment; local auto-renew state was preserved"
            )
    except Exception as exc:
        logging.error(
            "Could not apply Telegram subscription update (exception_type=%s)",
            type(exc).__name__,
        )


def _ensure_premium_plan_for_payment(user_id: int, charge_id: str) -> int:
    """Create the 90-day plan after a consent-fenced completed-profile read."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        allowed = uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=user_id,
            privacy_version=PRIVACY_NOTICE_VERSION,
        )
        profile = (
            uow.diagnostic_progress.get_completed_profile(
                user_id=user_id,
                privacy_version=PRIVACY_NOTICE_VERSION,
            )
            if allowed else None
        )
    if not allowed or profile is None:
        return 0

    diagnostic = diagnose(profile)
    titles = tuple(diagnostic.plan) + (
        "Контрольная точка 30 дней: пересмотри бюджет и отметь изменения.",
        "Контрольная точка 60 дней: проверь динамику долгов и резерва.",
        "Контрольная точка 90 дней: повтори диагностику и обнови план.",
    )
    due_days = tuple(_plan_task_due_days(list(titles), 90))
    return create_premium_plan_for_payment(
        user_id=user_id,
        charge_id=charge_id,
        privacy_version=PRIVACY_NOTICE_VERSION,
        task_titles=titles,
        due_days=due_days,
    )


@router.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    payment_expiry_timestamp = getattr(payment, "subscription_expiration_date", None)
    payment_expiry = (
        datetime.fromtimestamp(payment_expiry_timestamp, tz=timezone.utc)
        if payment_expiry_timestamp else None
    )
    first_recurring_value = getattr(payment, "is_first_recurring", None)
    first_recurring = (
        first_recurring_value if type(first_recurring_value) is bool else None
    )
    is_recurring = getattr(payment, "is_recurring", False) is True
    charge_id = getattr(payment, "telegram_payment_charge_id", None)
    user_id = message.from_user.id

    # T1: durable Telegram receipt. This transaction exposes no entitlement,
    # payment-lock, authorization-fence, review-ledger or processed-status writes.
    try:
        record_durable_telegram_payment_event(
            charge_id=charge_id,
            payload=payment.invoice_payload,
            user_id=user_id,
            currency=payment.currency,
            amount=payment.total_amount,
            is_recurring=is_recurring,
            is_first_recurring=first_recurring,
            expires_at=payment_expiry,
        )
    except ValueError as exc:
        # A conflicting immutable charge identity is never overwritten. If the
        # original event belongs to this user, attempt a separate fenced review.
        logging.error(
            "Conflicting Telegram payment event (exception_type=%s)", type(exc).__name__
        )
        try:
            review_telegram_payment_event(
                charge_id=charge_id,
                user_id=user_id,
                reason="Telegram reused a charge ID with conflicting immutable event fields",
            )
        except Exception as review_exc:
            logging.error(
                "Could not safely park conflicting Telegram payment event (exception_type=%s)",
                type(review_exc).__name__,
            )
        await message.answer(
            "Telegram подтвердил платёж, но данные события некорректны или конфликтуют с ранее сохранённой записью. "
            "Автоматическая активация запрещена; обратись в /paysupport. Не оплачивай повторно."
        )
        return
    except Exception as exc:
        logging.error(
            "Could not persist Telegram-confirmed payment event (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Telegram подтвердил платёж, но база не смогла надёжно сохранить событие. "
            "Доступ пока не активирован. Не оплачивай повторно; обратись в /paysupport."
        )
        return

    # T2: authorization fence, payment lock, ledger, intent, subscription,
    # chain and inbox processed status are committed or rolled back together.
    try:
        result = settle_telegram_payment_event(charge_id=charge_id, user_id=user_id)
    except Exception as exc:
        log_exception_safely("Telegram payment receipt saved but fenced settlement failed")
        logging.error(
            "Payment settlement deferred (exception_type=%s)", type(exc).__name__
        )
        await message.answer(
            "Telegram подтвердил платёж, событие сохранено, но база временно недоступна "
            "или требует проверки доступа. Подписка пока не активирована. "
            "Не оплачивай повторно; обратись в /paysupport."
        )
        return

    if result.status is PaymentSettlementStatus.REVIEW_REQUIRED:
        await message.answer(
            "Telegram подтвердил платёж, но данные не позволяют безопасно включить доступ. "
            "Платёж сохранён для ручной сверки. Не оплачивай повторно; напиши /paysupport."
        )
        return

    if result.status is PaymentSettlementStatus.ALREADY_PROCESSED:
        try:
            subscription = get_subscription(user_id)
            if (
                isinstance(subscription, dict)
                and subscription.get("last_payment_charge_id") == charge_id
            ):
                _ensure_premium_plan_for_payment(user_id, charge_id)
        except Exception:
            log_exception_safely("Could not recover Premium plan creation after duplicate payment")
        await message.answer("Этот платёж уже обработан. Повторная активация не требуется.")
        return

    if (
        result.status is not PaymentSettlementStatus.ACTIVATED
        or result.plan not in PLANS
        or payment_expiry is None
    ):
        logging.error("Payment settlement returned an incomplete activation result")
        await message.answer(
            "Платёж сохранён, но подтверждения активации нет. Событие требует ручной сверки. "
            "Не оплачивай повторно; обратись в /paysupport."
        )
        return

    plan = result.plan
    if plan == "premium":
        try:
            _ensure_premium_plan_for_payment(user_id, charge_id)
        except Exception:
            log_exception_safely("Could not expand the action plan after premium purchase")

    await message.answer(
        f"Оплата подтверждена Telegram. Тариф «{plan}» активен до "
        f"{payment_expiry:%d.%m.%Y %H:%M} UTC. Добро пожаловать!"
    )


@router.message(Command("chain_cancel_pending"))
async def admin_chain_cancel_pending(message: Message):
    """Read-only active queue and history of operator-acknowledged cases."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        rows = list_chain_cancel_confirmations(limit=100)
        history = list_acknowledged_chain_cancel_confirmations(limit=100)
    except Exception as exc:
        logging.error(
            "Could not read chain cancellation confirmation queue (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось прочитать очередь. Данные не изменены.")
        return
    if not rows and not history:
        await message.answer("Активная очередь и история рассмотренных отмен пусты.")
        return
    lines = [
        "ПОДТВЕРЖДЕНИЯ ОТМЕНЫ TELEGRAM SUBSCRIPTION",
        "Только чтение. Команда не вызывает Telegram и не меняет статусы.",
    ]
    if rows:
        lines.append("АКТИВНАЯ ОЧЕРЕДЬ")
        lines.append(
            "processing означает неопределённый исход или незавершённую локальную синхронизацию."
        )
        for row in rows[:30]:
            lines.append(
                f"Исходный charge ID: {row['initial_charge_id']}\n"
                f"Пользователь: {row['user_id']} · администратор: {row['admin_id']}\n"
                f"Создано: {row['created_at']} · статус: {row['status']}"
            )
        if len(rows) > 30:
            lines.append("Показаны первые 30 записей из 100.")
    if history:
        lines.append("ИСТОРИЯ: РАССМОТРЕНО, РЕЗУЛЬТАТ ОСТАЛСЯ НЕРАЗРЕШЁННЫМ")
        for row in history[:30]:
            lines.append(
                f"Исходный charge ID: {row['initial_charge_id']}\n"
                f"Пользователь: {row['user_id']} · создано: {row['created_at']}\n"
                f"Проверил: {row['reviewed_by_admin_id']} · время: {row['reviewed_at']}"
            )
        if len(history) > 30:
            lines.append("Показаны первые 30 записей истории из 100.")
    if rows:
        lines.append(
            "Для processing сначала проверь состояние автопродления непосредственно в Telegram. "
            "Не запускай подтверждение повторно вслепую."
        )
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("ack_chain_cancel_review"))
async def admin_ack_chain_cancel_review(message: Message):
    """Close one reviewed queue row without resolving or redispatching its operation."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or parts[2].upper() != "UNRESOLVED":
        await message.answer(
            "Формат: /ack_chain_cancel_review ORIGINAL_CHARGE_ID UNRESOLVED"
        )
        return
    charge_id = parts[1].strip()
    try:
        result = acknowledge_chain_cancel_review(charge_id, message.from_user.id)
    except Exception as exc:
        logging.error(
            "Could not acknowledge cancellation review (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось закрыть запись очереди. Результат отмены не подтверждён; "
            "не повторяй запрос к Telegram."
        )
        return

    if result is CancellationReviewAcknowledgementStatus.ACKNOWLEDGED:
        await message.answer(
            "Запись очереди закрыта как рассмотренная. Результат внешней отмены "
            "остаётся неразрешённым. ExternalOperation не изменена; Telegram повторно "
            "не вызывался; подписка и оплаченный доступ не менялись."
        )
    elif result is CancellationReviewAcknowledgementStatus.ALREADY_ACKNOWLEDGED:
        await message.answer(
            "Эта запись уже закрыта как рассмотренная. Результат отмены остаётся "
            "неразрешённым; дополнительных действий не выполнялось."
        )
    elif result is CancellationReviewAcknowledgementStatus.NOT_FOUND:
        await message.answer("Запись подтверждения не найдена. Никакие данные не изменены.")
    elif result is CancellationReviewAcknowledgementStatus.FENCE_BLOCKED:
        await message.answer(
            "Действие заблокировано защитой учётной записи. Никакие данные не изменены."
        )
    else:
        await message.answer(
            "Запись не соответствует условиям ручного закрытия. Она оставлена без изменений."
        )


@router.message(Command("cancel_chain"))
async def admin_prepare_chain_cancellation(message: Message):
    """First step: select one exact chain and request a separate confirmation."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer(
            "Формат: /cancel_chain ORIGINAL_CHARGE_ID\n"
            "Команда только подготавливает отмену. Для выполнения потребуется отдельное подтверждение."
        )
        return
    charge_id = parts[1].strip()
    try:
        chain = get_telegram_subscription_chain(charge_id)
        if chain is None:
            await message.answer("Цепочка с таким исходным charge ID не найдена.")
            return
        if chain["auto_renew"] != "enabled":
            await message.answer(
                "Автопродление этой цепочки не отмечено как включённое. "
                "Автоматическая отмена запрещена; сначала сверь состояние в Telegram."
            )
            return
        prepared = prepare_chain_cancel_confirmation(
            charge_id, chain["user_id"], message.from_user.id
        )
    except Exception as exc:
        logging.error(
            "Could not prepare chain cancellation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось подготовить отмену. Telegram не вызывался.")
        return
    if not prepared:
        await message.answer(
            "Не удалось создать подтверждение. Возможно, отмена уже выполняется."
        )
        return
    await message.answer(
        "ПОДТВЕРЖДЕНИЕ ОТМЕНЫ АВТОПРОДЛЕНИЯ\n"
        f"Пользователь: {chain['user_id']}\n"
        f"Исходный charge ID: {charge_id}\n"
        f"Срок доступа: {chain['expires_at'] or 'не подтверждён'}\n"
        "Проверь эту цепочку в Telegram. Если всё верно, в течение 10 минут отправь:\n"
        f"/confirm_cancel_chain {charge_id}\n"
        "До второй команды Telegram не вызывается."
    )


@router.message(Command("confirm_cancel_chain"))
async def admin_confirm_chain_cancellation(message: Message):
    """Second step: consume the exact admin confirmation and use the shared service."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("Формат: /confirm_cancel_chain ORIGINAL_CHARGE_ID")
        return
    charge_id = parts[1].strip()
    admin_id = message.from_user.id
    try:
        claimed = claim_chain_cancel_confirmation(charge_id, admin_id)
    except Exception as exc:
        logging.error(
            "Could not claim chain cancellation confirmation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось проверить подтверждение. Telegram не вызывался.")
        return
    if not claimed:
        await message.answer(
            "Подтверждение отсутствует, истекло, уже использовано или принадлежит другому администратору."
        )
        return

    try:
        chain = get_telegram_subscription_chain(charge_id)
        if chain is None:
            finish_chain_cancel_confirmation(charge_id, admin_id)
            await message.answer("Подписочная цепочка больше не найдена. Telegram не вызывался.")
            return
        from subscription_cancellation_service import (
            CancellationActorKind,
            CancellationRequest,
            CancellationResultStatus,
            execute_subscription_cancellation,
        )
        result = await execute_subscription_cancellation(
            CancellationRequest(
                user_id=chain["user_id"],
                initial_charge_id=charge_id,
                actor_id=admin_id,
                actor_kind=CancellationActorKind.ADMIN,
            ),
            telegram_call=lambda uid, cid: message.bot.edit_user_star_subscription(
                user_id=uid,
                telegram_payment_charge_id=cid,
                is_canceled=True,
            ),
        )
        if result.status in {
            CancellationResultStatus.SUCCEEDED,
            CancellationResultStatus.ALREADY_DISABLED,
            CancellationResultStatus.NOT_FOUND,
        }:
            finish_chain_cancel_confirmation(charge_id, admin_id)
    except Exception as exc:
        # Keep the processing confirmation visible for manual reconciliation.
        # The durable ExternalOperation is the no-redispatch fence.
        logging.error(
            "Admin subscription cancellation did not reach a confirmed terminal result "
            "(exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось подтвердить результат отмены. Не повторяй команду вслепую; "
            "сначала требуется сверка состояния подписки."
        )
        return

    if result.status is CancellationResultStatus.SUCCEEDED:
        await message.answer(
            "Telegram подтвердил отключение автопродления именно этой цепочки. "
            f"Оплаченный доступ сохраняется до {result.expires_at or chain['expires_at']}. "
            "Другие цепочки пользователя не затронуты."
        )
    elif result.status is CancellationResultStatus.ALREADY_DISABLED:
        await message.answer(
            "Автопродление этой цепочки уже отключено. Оплаченный доступ не изменён."
        )
    elif result.status is CancellationResultStatus.UNKNOWN:
        await message.answer(
            "Результат запроса Telegram неизвестен. Повторный вызов заблокирован. "
            "Нужна отдельная сверка состояния подписки."
        )
    elif result.status is CancellationResultStatus.IN_PROGRESS:
        await message.answer(
            "Операция отмены уже выполняется или ожидает завершения. Повторный вызов не отправлялся."
        )
    else:
        await message.answer(
            "Не удалось безопасно подтвердить точную подписочную цепочку. "
            "Автоматическая отмена не выполнена; нужна проверка."
        )


@router.message(Command("cancel_subscription"))
async def cancel_subscription(message: Message):
    user_id = message.from_user.id
    try:
        subscription = get_subscription_for_cancellation(user_id)
        current_access = get_subscription(user_id) if subscription is None else None
    except Exception as exc:
        logging.error(
            "Could not read subscription before cancellation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось проверить состояние подписки в базе. "
            "Автопродление не менялось; попробуй позже."
        )
        return

    if subscription is None:
        if current_access is not None and not current_access["auto_renew"]:
            await message.answer(
                "Автопродление уже отключено. Доступ сохранится до "
                f"{current_access['expires_at']} UTC."
            )
        else:
            await message.answer("Подписки с включённым автопродлением нет.")
        return

    try:
        from subscription_cancellation_service import (
            CancellationActorKind,
            CancellationRequest,
            CancellationResultStatus,
            execute_subscription_cancellation,
        )
        result = await execute_subscription_cancellation(
            CancellationRequest(
                user_id=user_id,
                initial_charge_id=subscription["telegram_charge_id"],
                actor_id=user_id,
                actor_kind=CancellationActorKind.USER,
            ),
            telegram_call=lambda uid, cid: message.bot.edit_user_star_subscription(
                user_id=uid,
                telegram_payment_charge_id=cid,
                is_canceled=True,
            ),
        )
    except Exception as exc:
        logging.error(
            "Subscription cancellation did not reach a confirmed terminal result "
            "(exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось подтвердить результат отмены. Не повторяй команду вслепую; "
            "сначала требуется сверка состояния подписки."
        )
        return

    if result.status is CancellationResultStatus.SUCCEEDED:
        await message.answer(
            "Автопродление отключено. Текущий оплаченный доступ сохранится до "
            f"{result.expires_at or subscription['expires_at']} UTC."
        )
    elif result.status is CancellationResultStatus.ALREADY_DISABLED:
        await message.answer(
            "Автопродление уже отключено. Оплаченный доступ не изменён."
        )
    elif result.status is CancellationResultStatus.UNKNOWN:
        await message.answer(
            "Telegram не дал однозначного подтверждения. Повторный запрос не отправляется. "
            "Сначала требуется сверка состояния подписки."
        )
    elif result.status is CancellationResultStatus.IN_PROGRESS:
        await message.answer(
            "Операция отмены уже выполняется. Повторный запрос не отправлялся."
        )
    else:
        await message.answer(
            "Не удалось безопасно подтвердить точную подписку. "
            "Автоматическая отмена не выполнена; попробуй позже."
        )


async def _find_telegram_invoice_payment_for_refund(
    bot, user_id: int, charge_id: str, *, max_pages: int = 100
):
    """Find an exact incoming Stars invoice payment without inferring entitlement."""
    offset = 0
    seen = set()
    for _ in range(max_pages):
        history = await bot.get_star_transactions(offset=offset, limit=100)
        transactions = list(getattr(history, "transactions", []) or [])
        if not transactions:
            return None
        for transaction in transactions:
            transaction_id = getattr(transaction, "id", None)
            if not transaction_id or transaction_id in seen:
                continue
            seen.add(transaction_id)
            if transaction_id != charge_id:
                continue
            source = getattr(transaction, "source", None)
            source_user = getattr(source, "user", None)
            payload = getattr(source, "invoice_payload", None)
            amount = getattr(transaction, "amount", None)
            if (
                getattr(source, "type", None) == "user"
                and getattr(source, "transaction_type", None) == "invoice_payment"
                and getattr(source_user, "id", None) == user_id
                and isinstance(payload, str)
                and payload
                and type(amount) is int
                and amount > 0
            ):
                return {
                    "charge_id": charge_id,
                    "user_id": user_id,
                    "payload": payload,
                    "amount": amount,
                }
            return None
        offset += len(transactions)
        if len(transactions) < 100:
            return None
    raise RuntimeError("Telegram Stars payment history reached its safety page limit")


async def _telegram_refund_effect_evidence(
    bot, user_id: int, charge_id: str, *, max_pages: int = 100
) -> dict | None:
    """Return exact positive refund evidence; absence is never a no-effect proof."""
    offset = 0
    seen = set()
    matched_transaction_id = None
    for page_number in range(1, max_pages + 1):
        history = await bot.get_star_transactions(offset=offset, limit=100)
        transactions = list(getattr(history, "transactions", []) or [])
        if not transactions:
            if matched_transaction_id is None:
                return None
            return {
                "transaction_id": matched_transaction_id,
                "receiver_user_id": user_id,
                "pages_fetched": page_number,
                "query_complete": True,
            }
        for transaction in transactions:
            transaction_id = getattr(transaction, "id", None)
            if not transaction_id or transaction_id in seen:
                continue
            seen.add(transaction_id)
            receiver = getattr(transaction, "receiver", None)
            receiver_user = getattr(receiver, "user", None)
            if (
                transaction_id == charge_id
                and getattr(receiver, "type", None) == "user"
                and getattr(receiver_user, "id", None) == user_id
            ):
                matched_transaction_id = transaction_id
        offset += len(transactions)
        if len(transactions) < 100:
            if matched_transaction_id is None:
                return None
            return {
                "transaction_id": matched_transaction_id,
                "receiver_user_id": user_id,
                "pages_fetched": page_number,
                "query_complete": True,
            }
    raise RuntimeError("Telegram Stars refund history reached its safety page limit")


@router.message(Command("refund"))
async def admin_refund(message: Message):
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) != 3 or not parts[1].isdigit():
        await message.answer("Формат: /refund TELEGRAM_USER_ID TELEGRAM_CHARGE_ID")
        return
    user_id = int(parts[1])
    charge_id = parts[2].strip()
    try:
        payment = get_payment_by_charge_id(charge_id)
    except Exception:
        log_exception_safely("Could not read payment before refund")
        await message.answer("База временно недоступна. Возврат не запускался; повтори позже.")
        return
    if payment is None:
        try:
            orphan = await _find_telegram_invoice_payment_for_refund(
                message.bot, user_id, charge_id
            )
            if orphan is None:
                await message.answer(
                    "Платёж не найден ни в локальном журнале, ни в проверенной истории Telegram Stars."
                )
                return
            record_orphan_star_payment_for_refund(
                charge_id, user_id, orphan["payload"], orphan["amount"]
            )
            payment = get_payment_by_charge_id(charge_id)
        except Exception as exc:
            logging.error(
                "Could not recover orphan Stars payment for refund (exception_type=%s)",
                type(exc).__name__,
            )
            await message.answer(
                "Не удалось безопасно сверить платёж в Telegram и сохранить refund-only запись. "
                "Возврат не запускался; обратись к оператору для ручной проверки."
            )
            return
    if payment is None or payment["user_id"] != user_id:
        await message.answer("Оплаченная транзакция с такими данными не найдена.")
        return
    if payment["status"] not in {"paid", "refund_pending", "refunded"}:
        await message.answer("Платёж находится в неподдерживаемом состоянии. Нужна ручная проверка.")
        return

    if payment["status"] == "paid":
        linked_subscription_charge = (
            payment["subscription_status"] == "active"
            and charge_id in {
                payment["last_payment_charge_id"],
                payment["telegram_charge_id"],
            }
        )
        if linked_subscription_charge and payment["auto_renew"]:
            try:
                from subscription_cancellation_service import (
                    CancellationActorKind,
                    CancellationRequest,
                    CancellationResultStatus,
                    execute_subscription_cancellation,
                )
                cancellation = await execute_subscription_cancellation(
                    CancellationRequest(
                        user_id=user_id,
                        initial_charge_id=payment["telegram_charge_id"],
                        actor_id=message.from_user.id,
                        actor_kind=CancellationActorKind.ADMIN,
                    ),
                    telegram_call=lambda uid, cid: message.bot.edit_user_star_subscription(
                        user_id=uid,
                        telegram_payment_charge_id=cid,
                        is_canceled=True,
                    ),
                )
            except Exception as exc:
                logging.error(
                    "Could not safely cancel subscription before refund (exception_type=%s)",
                    type(exc).__name__,
                )
                await message.answer(
                    "Не удалось безопасно завершить отмену автопродления. Возврат не запускался."
                )
                return
            if cancellation.status not in {
                CancellationResultStatus.SUCCEEDED,
                CancellationResultStatus.ALREADY_DISABLED,
            }:
                await message.answer(
                    "Отмена автопродления не получила подтверждённый результат. "
                    "Возврат не запускался; сначала требуется сверка подписки."
                )
                return

    try:
        from payment_refund_service import (
            RefundRequest,
            RefundResultStatus,
            execute_payment_refund,
            reconcile_confirmed_payment_refund,
        )

        request = RefundRequest(
            user_id=user_id,
            charge_id=charge_id,
            actor_id=message.from_user.id,
        )
        if payment["status"] == "refunded":
            async def no_provider_call(_uid, _charge):
                raise RuntimeError("provider call forbidden for an already-refunded payment")
            result = await execute_payment_refund(request, telegram_call=no_provider_call)
        else:
            result = await execute_payment_refund(
                request,
                telegram_call=lambda uid, cid: message.bot.refund_star_payment(
                    user_id=uid,
                    telegram_payment_charge_id=cid,
                ),
            )

        if result.status in {
            RefundResultStatus.UNKNOWN,
            RefundResultStatus.NEEDS_REVIEW,
            RefundResultStatus.IN_PROGRESS,
        }:
            try:
                evidence = await _telegram_refund_effect_evidence(
                    message.bot, user_id, charge_id
                )
            except Exception:
                log_exception_safely(
                    "Could not verify uncertain refund against Telegram Stars history"
                )
                evidence = None
            if evidence is not None:
                result = reconcile_confirmed_payment_refund(request, **evidence)

        if result.status is RefundResultStatus.SUCCEEDED:
            try:
                await message.bot.send_message(
                    user_id,
                    "Возврат подтверждён Telegram Stars. Если платёж относился к текущему "
                    "периоду, доступ по нему прекращён; более поздняя активная подписка сохранена.",
                )
            except Exception:
                log_exception_safely("Could not notify user about refund")
            await message.answer(
                "Возврат подтверждён и записан в единый журнал внешних операций."
            )
            return
        if result.status is RefundResultStatus.ALREADY_REFUNDED:
            await message.answer(
                "Этот платёж уже возвращён. Связанные review/inbox записи сверены; "
                "новый запрос к Telegram не отправлялся."
            )
            return
        if result.status is RefundResultStatus.UNKNOWN:
            await message.answer(
                "Telegram пока не дал подтверждённого результата. Операция сохранена "
                "для сверки. Повторный запрос возврата не отправлялся."
            )
            return
        if result.status is RefundResultStatus.IN_PROGRESS:
            await message.answer(
                "По этому возврату уже есть выполняющаяся операция. Второй запрос не отправлялся; "
                "требуется дождаться сверки."
            )
            return
        if result.status is RefundResultStatus.NOT_FOUND:
            await message.answer("Платёж не найден в локальном журнале. Возврат не запускался.")
            return
        await message.answer(
            "Операция требует ручной проверки. Повторный запрос возврата не отправлялся."
        )
    except Exception as exc:
        logging.error(
            "Payment refund workflow failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer(
            "Не удалось безопасно завершить возврат. Повторный запрос к Telegram не отправлялся; "
            "проверь операцию вручную."
        )


@router.message(Command("ops_status"))
async def admin_ops_status(message: Message):
    """Read-only summary of operational queues; never mutates business records."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        rows = get_operational_queue_summary()
    except Exception as exc:
        logging.error(
            "Could not read operational queue summary (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось прочитать операционные очереди. Данные не изменены.")
        return

    now = utc_now()
    labels = {
        "payment_events": "События Telegram Payments",
        "payment_reviews": "Платежи на ручной проверке",
        "refunds_pending": "Возвраты с неопределённым исходом",
        "payment_recovery": "Восстановление платежей",
        "subscription_cancellation": "Отмена подписочных цепочек",
        "ai_requests": "AI-запросы с удержанным резервом",
        "ai_reconciliation": "Подтверждения сверки AI",
        "subscription_chains_review": "Подписочные цепочки на проверке",
        "payment_intents": "Незавершённые checkout intents",
        "expired_payment_intents": "Истёкшие checkout intents (контроль хранения)",
    }
    lines = [
        "ОПЕРАЦИОННЫЙ СТАТУС — ТОЛЬКО ЧТЕНИЕ",
        "Команда не вызывает Telegram/AI API, не выдаёт доступ и не меняет статусы.",
    ]
    total = 0
    attention = 0
    for row in rows:
        count = int(row["count"])
        total += count
        oldest = row["oldest_at"]
        if count and oldest:
            try:
                created = datetime.fromisoformat(str(oldest).replace("Z", "+00:00"))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                age_seconds = max(0, int((now - created.astimezone(timezone.utc)).total_seconds()))
                if age_seconds >= 86400:
                    age_text = f"{age_seconds // 86400} дн. {age_seconds % 86400 // 3600} ч."
                elif age_seconds >= 3600:
                    age_text = f"{age_seconds // 3600} ч. {age_seconds % 3600 // 60} мин."
                else:
                    age_text = f"{age_seconds // 60} мин."
                lines.append(f"{labels[row['queue']]}: {count}; старейшая запись — {age_text}")
                attention += 1
            except (TypeError, ValueError, KeyError):
                lines.append(f"{labels.get(row['queue'], row['queue'])}: {count}; возраст не удалось определить")
                attention += 1
        else:
            lines.append(f"{labels.get(row['queue'], row['queue'])}: {count}")
    lines.append(f"Всего записей во всех контрольных очередях: {total}.")
    lines.append(
        f"Очередей с записями: {attention}. Это сигнал для проверки, а не доказательство ошибки: "
        "некоторые статусы требуют ручного подтверждения по данным Telegram или провайдера."
    )
    lines.append("Для детализации используй профильные команды: /payment_events, /payment_review, /payment_recovery_pending, /chain_cancel_pending, /ai_requests_pending, /ops_external_pending.")
    await message.answer("\n".join(lines)[:3900])

@router.message(Command("ops_external_pending"))
async def admin_external_operations_pending(message: Message):
    """Read-only bounded view of uncertain external operations."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        result = list_unresolved_external_operations(limit=50)
    except Exception as exc:
        logging.error(
            "Could not read unresolved ExternalOperation queue (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось безопасно прочитать очередь ExternalOperation. "
            "Состояния операций не изменены."
        )
        return
    items = result["items"]
    lines = [
        "EXTERNAL OPERATIONS — UNKNOWN / NEEDS_REVIEW",
        "Только чтение. Команда не вызывает провайдеров и не меняет статусы.",
        f"Всего неопределённых операций: {result['count']}.",
    ]
    for item in items[:12]:
        operation_id = str(item["operation_id"])
        lines.append(
            f"ID: {operation_id}\n"
            f"Домен: {item['domain']} · операция: {item['operation_type']}\n"
            f"Провайдер: {item['provider']} · статус: {item['status']}\n"
            f"Создана: {item['created_at']} · обновлена: {item['updated_at']}"
        )
    if result["count"] > min(len(items), 12):
        lines.append(
            f"Показано {min(len(items), 12)} из {result['count']} записей; "
            "увеличивать лимит этой команды нельзя."
        )
    lines.append(
        "Не повторяй внешнее действие по одной этой записи. "
        "Сначала проверь исход у соответствующего провайдера и используй профильную сверку."
    )
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("ai_requests_pending"))
async def admin_ai_requests_pending(message: Message):
    """Read-only admin queue for AI requests awaiting provider reconciliation."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        requests = list_pending_ai_requests(limit=100)
    except Exception as exc:
        logging.error(
            "Could not read pending AI request queue (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось прочитать очередь запросов ИИ для сверки. Данные не изменены."
        )
        return
    if not requests:
        await message.answer("Очередь запросов ИИ для сверки пуста.")
        return
    lines = [
        "ЗАПРОСЫ ИИ, ОЖИДАЮЩИЕ СВЕРКИ",
        "Список только для чтения. Резервы и лимиты не изменены.",
    ]
    for item in requests[:20]:
        reserve = Decimal(int(item["reserve_kopecks"])) / Decimal(100)
        lines.append(
            f"ID: {item['request_id']}\n"
            f"Пользователь: {item['user_id']} · период: {item['period']}\n"
            f"Резерв: {reserve:.2f} ₽ · создан: {item['created_at']}"
        )
    lines.append(f"Всего в очереди (первые 100): {len(requests)}.")
    if len(requests) > 20:
        lines.append("Показаны первые 20 записей.")
    lines.append(
        "Не освобождай резерв только по факту тайм-аута: сначала проверь статус и списание у ИИ-провайдера."
    )
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("ai_request_review"))
async def admin_prepare_ai_request_review(message: Message):
    """First step: prepare a short-lived review for one pending AI request."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("Формат: /ai_request_review REQUEST_ID")
        return
    request_id = parts[1].strip()
    try:
        request = prepare_ai_request_reconciliation(request_id, message.from_user.id)
    except Exception as exc:
        logging.error(
            "Could not prepare AI request reconciliation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось подготовить сверку. Учёт и лимиты не изменены.")
        return
    if request is None:
        await message.answer(
            "Запрос не найден, уже обработан или уже находится в активной процедуре сверки."
        )
        return
    reserve = Decimal(int(request["reserve_kopecks"])) / Decimal(100)
    await message.answer(
        f"Подготовлена сверка запроса {request_id}. Пользователь: {request['user_id']}; "
        f"период: {request['period']}; резерв: {reserve:.2f} ₽.\n"
        "ВАЖНО: это операторское подтверждение по данным кабинета провайдера, "
        "а не независимое подтверждение или автоматическая квитанция провайдера.\n"
        "После ручной проверки введи ровно один результат:\n"
        "/confirm_ai_request REQUEST_ID settled INPUT_TOKENS OUTPUT_TOKENS COST_KOPECKS\n"
        "или /confirm_ai_request REQUEST_ID failed — только если в кабинете провайдера "
        "подтверждено, что запрос не тарифицирован. Подтверждение действует 10 минут."
    )


@router.message(Command("confirm_ai_request"))
async def admin_confirm_ai_request_review(message: Message):
    """Second step: apply the exact result entered as an operator attestation."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) == 3 and parts[2].lower() == "failed":
        outcome, input_tokens, output_tokens, actual_cost = "failed", 0, 0, 0
    elif len(parts) == 6 and parts[2].lower() == "settled":
        try:
            input_tokens, output_tokens, actual_cost = map(int, parts[3:6])
        except ValueError:
            await message.answer("Количество токенов и стоимость должны быть целыми неотрицательными числами.")
            return
        if any(value < 0 for value in (input_tokens, output_tokens, actual_cost)):
            await message.answer("Значения не могут быть отрицательными.")
            return
        outcome = "settled"
    else:
        await message.answer(
            "Формат: /confirm_ai_request REQUEST_ID settled INPUT_TOKENS OUTPUT_TOKENS COST_KOPECKS "
            "или /confirm_ai_request REQUEST_ID failed"
        )
        return
    request_id = parts[1].strip()
    admin_id = message.from_user.id
    try:
        claimed = claim_ai_request_reconciliation(
            request_id, admin_id, outcome, input_tokens, output_tokens, actual_cost
        )
    except Exception as exc:
        logging.error(
            "Could not claim AI request reconciliation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось проверить подтверждение. Учёт не изменён.")
        return
    if not claimed:
        await message.answer(
            "Подтверждение отсутствует, истекло, уже использовано или принадлежит другому администратору."
        )
        return
    try:
        reconciled = reconcile_ai_request(
            request_id, admin_id, outcome, input_tokens, output_tokens, actual_cost
        )
    except Exception as exc:
        logging.error(
            "AI request reconciliation failed (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Сверка не завершена. Резерв не освобождён повторно; проверь /ai_requests_pending "
            "и начни новую процедуру после выяснения состояния операции."
        )
        return
    if not reconciled:
        await message.answer(
            "Сверка не выполнена: данные не совпали с подтверждением. Резерв не изменён."
        )
        return
    if outcome == "failed":
        await message.answer(
            "Операторское подтверждение отсутствия тарификации принято. "
            "Запрос закрыт; резерв освобождён ровно один раз."
        )
    else:
        cost = Decimal(actual_cost) / Decimal(100)
        await message.answer(
            f"Операторская сверка учтена: {input_tokens} входных и {output_tokens} выходных токенов; "
            f"указанная стоимость {cost:.2f} ₽. Эти данные введены администратором и не являются "
            "независимой квитанцией провайдера. Повторное изменение невозможно."
        )


@router.message(Command("payment_reconcile"))
async def admin_payment_reconcile(message: Message):
    """Read-only operator report for Telegram-confirmed payments missing locally."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        candidates, complete = await _scan_unrecorded_paid_invoices(message.bot)
    except Exception as exc:
        logging.error(
            "Could not scan Telegram Stars history for reconciliation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось выполнить сверку истории Telegram Stars. "
            "Никакие платежи не активированы и данные не изменены."
        )
        return
    if not candidates:
        if complete:
            await message.answer(
                "Сверка истории Telegram Stars завершена: платежей, требующих ручного "
                "сопоставления с локальным журналом, не найдено."
            )
        else:
            await message.answer(
                "Сверка не завершена: достигнут защитный предел страниц. "
                "Результат неполный; повтори позже или проверь историю вручную."
            )
        return
    lines = [
        "НАЙДЕНЫ ПЛАТЕЖИ ДЛЯ РУЧНОЙ СВЕРКИ",
        "Автоматическая активация не выполнялась.",
    ]
    for item in candidates[:20]:
        paid_at = item["date"].strftime("%Y-%m-%d %H:%M UTC") if item["date"] else "дата не указана"
        lines.append(
            f"Платёж: {item['charge_id']}\n"
            f"Пользователь: {item['user_id']} · тариф: {item['plan']}\n"
            f"Сумма: {item['amount']} XTR · {paid_at}"
        )
    lines.append(f"Всего найдено: {len(candidates)}.")
    if len(candidates) > 20:
        lines.append("Показаны первые 20 записей.")
    if not complete:
        lines.append("ВНИМАНИЕ: история просмотрена не полностью — достигнут предел страниц.")
    lines.append("Сверь дату окончания подписки по подтверждённому событию Telegram; не вычисляй её по истории Stars.")
    await message.answer("\n\n".join(lines)[:3900])


def _payment_review_reason_label(reason: object) -> str:
    """Return a bounded operator-facing category, never persisted audit text."""
    if not isinstance(reason, str) or not reason or len(reason) > 500:
        return "Требуется ручная проверка"
    if reason.startswith("Admin payment event review;"):
        return "Платёж направлен на ручную проверку"
    labels = {
        "Authorization fence blocks automatic entitlement activation": "Защита учётной записи блокирует автоматическую выдачу доступа",
        "Telegram payment event or invoice intent did not match": "Не удалось однозначно связать платёж с заказом",
        "Late Telegram event conflicts with an already refunded charge": "Требуется сверка события после возврата",
        "Payment event already requires manual review": "Платёж уже требует ручной проверки",
        "Telegram reused a charge ID with conflicting immutable event fields": "Обнаружено противоречие в данных платежа",
    }
    return labels.get(reason, "Требуется ручная проверка")

@router.message(Command("payment_review"))
async def admin_payment_review(message: Message):
    """Read-only queue of Telegram-confirmed payments requiring manual review."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        reviews = list_confirmed_payment_reviews(limit=100)
    except Exception as exc:
        logging.error(
            "Could not read confirmed payment review queue (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось прочитать очередь проверки платежей. Данные не изменены.")
        return
    if not reviews:
        await message.answer("Очередь подтверждённых платежей на ручную проверку пуста.")
        return
    lines = [
        "ПОДТВЕРЖДЁННЫЕ TELEGRAM ПЛАТЕЖИ: НУЖНА ПРОВЕРКА",
        "Команда только читает очередь. Доступ и статусы платежей не изменяются.",
    ]
    for item in reviews[:20]:
        expiry = item["expires_at"] or "Telegram не передал срок"
        first = (
            "первичный"
            if item["is_first_recurring"] == 1
            else "продление"
            if item["is_first_recurring"] == 0
            else "не определён"
        )
        lines.append(
            f"Charge ID: {item['charge_id']}\n"
            f"Telegram user ID: {item['user_id']} · {first}\n"
            f"Сумма: {item['amount']} {item['currency']} · срок: {expiry}\n"
            f"Причина: {_payment_review_reason_label(item.get('reason'))}"
        )
    if len(reviews) > 20:
        lines.append("Показаны первые 20 записей из 100.")
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("payment_recovery_pending"))
async def admin_payment_recovery_pending(message: Message):
    """Read-only queue of pending or interrupted manual payment recovery confirmations."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        rows = list_payment_recovery_confirmations(limit=100)
    except Exception as exc:
        logging.error(
            "Could not read payment recovery confirmation queue (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось прочитать очередь подтверждений восстановления.")
        return
    if not rows:
        await message.answer("Очередь подтверждений восстановления платежей пуста.")
        return
    lines = [
        "ОЧЕРЕДЬ РУЧНОГО ВОССТАНОВЛЕНИЯ ПЛАТЕЖЕЙ",
        "Только чтение. Команда не активирует доступ и не меняет статусы.",
        "processing — подтверждение было захвачено, но операция могла прерваться; перед повтором проверь review и subscription в реестрах.",
    ]
    for row in rows[:20]:
        renew = (
            "enabled"
            if row["auto_renew"] == 1
            else "disabled"
            if row["auto_renew"] == 0
            else "не подтверждено"
        )
        lines.append(
            f"Charge ID: {row['charge_id']} · пользователь: {row['user_id']}\n"
            f"Администратор: {row['admin_id']} · состояние автопродления: {renew}\n"
            f"Статус: {row['status']} · обновлено: {row['created_at']}"
        )
    if len(rows) > 20:
        lines.append("Показаны первые 20 записей из 100.")
    await message.answer("\n".join(lines)[:3900])


@router.message(Command("payment_recover"))
async def admin_prepare_payment_recovery(message: Message):
    """First step: validate an exact first recurring payment and request confirmation."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer(
            "Формат: /payment_recover TELEGRAM_CHARGE_ID\n"
            "Команда только проверяет доказательства и готовит восстановление. "
            "Для выдачи доступа потребуется отдельное подтверждение."
        )
        return
    charge_id = parts[1].strip()
    try:
        payment_record = get_payment_by_charge_id(charge_id)
        if payment_record is None:
            event = get_telegram_payment_event(charge_id)
            if not await _telegram_history_confirms_orphan_first_payment(message.bot, event):
                await message.answer(
                    "Платёжная запись отсутствует. Восстановление не подготовлено: "
                    "полная история Telegram Stars не подтвердила единственное точное совпадение "
                    "charge ID, пользователя, invoice payload и суммы. Доступ не изменён."
                )
                return
        candidate = prepare_payment_recovery_confirmation(charge_id, message.from_user.id)
    except Exception as exc:
        logging.error(
            "Could not prepare confirmed payment recovery (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось подготовить восстановление. Доступ не изменён.")
        return
    if candidate is None:
        await message.answer(
            "Платёж не подходит для безопасного автоматизированного восстановления. "
            "Если событие ещё не перенесено в ручную проверку, сначала используй "
            "/payment_event_review CHARGE_ID. Доступ не изменён."
        )
        return
    if candidate.get("recovery_mode") == "missing_payment_record":
        payment_record_note = (
            "Платёжная запись в локальном журнале отсутствует. После второго подтверждения "
            "она будет создана в одной транзакции с подпиской и цепочкой."
        )
    else:
        payment_record_note = "Существующая платёжная запись сверена с событием и счётом."
    await message.answer(
        "ПРОВЕРКА ПЛАТЕЖА ДЛЯ ВОССТАНОВЛЕНИЯ\n"
        f"Charge ID: {candidate['charge_id']}\n"
        f"Telegram user ID: {candidate['user_id']}\n"
        f"Тариф из локального счёта: {candidate['intent_plan']}\n"
        f"Сумма: {candidate['amount']} {candidate['currency']}\n"
        f"Подтверждённый Telegram срок: {candidate['expires_at']}\n"
        f"{payment_record_note}\n"
        "Проверки пройдены: первичный recurring-платёж, совпадение Telegram event и invoice intent; "
        "для отсутствующей записи дополнительно проверена полная история Telegram Stars.\n\n"
        "Перед продолжением самостоятельно сверь в Telegram исходный charge ID, "
        "пользователя, сумму, срок подписки и текущее состояние автопродления. "
        "Если всё совпадает, в течение 10 минут отправь:\n"
        f"/confirm_payment_recover {charge_id} enabled|disabled\n"
        "Во второй команде обязательно укажи фактическое состояние автопродления в Telegram: enabled или disabled. "
        "Бот не будет угадывать его. Первая команда доступ не меняет."
    )


@router.message(Command("confirm_payment_recover"))
async def admin_confirm_payment_recovery(message: Message):
    """Second step: restore only the exact, still-valid first recurring payment."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or parts[2].lower() not in {"enabled", "disabled"}:
        await message.answer(
            "Формат: /confirm_payment_recover TELEGRAM_CHARGE_ID enabled|disabled\n"
            "Укажи фактическое состояние автопродления, предварительно проверив его в Telegram."
        )
        return
    charge_id = parts[1].strip()
    auto_renew = parts[2].lower() == "enabled"
    admin_id = message.from_user.id
    try:
        payment_record = get_payment_by_charge_id(charge_id)
        if payment_record is None:
            event = get_telegram_payment_event(charge_id)
            if not await _telegram_history_confirms_orphan_first_payment(message.bot, event):
                await message.answer(
                    "Повторная проверка Telegram Stars не подтвердила точный неоплаченный локально "
                    "платёж. Подтверждение не принято; доступ и записи не изменены."
                )
                return
        bot_identity = str(message.bot.id)
        claimed = claim_payment_recovery_confirmation(
            charge_id, admin_id, auto_renew, bot_identity=bot_identity
        )
    except Exception as exc:
        logging.error(
            "Could not claim payment recovery confirmation (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось проверить подтверждение. Доступ не изменён.")
        return
    if not claimed:
        failure_message = (
            "Подтверждение отсутствует, истекло, уже использовано или принадлежит другому администратору."
        )
        if auto_renew:
            failure_message += (
                " Автопродление нельзя включить без отдельного подтверждённого согласия пользователя."
            )
        await message.answer(failure_message)
        return
    try:
        recovered = recover_confirmed_first_payment(
            charge_id, admin_id, bot_identity=bot_identity
        )
    except Exception as exc:
        logging.error(
            "Confirmed payment recovery failed (exception_type=%s)",
            type(exc).__name__,
        )
        try:
            release_payment_recovery_confirmation(charge_id, admin_id)
        except Exception:
            log_exception_safely("Could not release failed payment recovery confirmation")
        await message.answer(
            "Восстановление не завершено: доступ не подтверждён. "
            "Если причина временная, процедуру можно начать заново; "
            "если данные противоречивы — нужна ручная сверка."
        )
        return
    if not recovered:
        await message.answer(
            "Восстановление не выполнено. Проверь очередь платежей; доступ не изменён."
        )
        return
    await message.answer(
        "Платёж повторно сверён. Доступ восстановлен до срока, который Telegram "
        "передал в исходном successful_payment. Повторное списание не выполнялось."
    )


@router.message(Command("payment_events"))
async def admin_payment_events(message: Message):
    """Read-only inbox of Telegram-confirmed payment events awaiting processing/review."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        rows = list_pending_telegram_payment_events(limit=100)
    except Exception as exc:
        logging.error(
            "Could not read Telegram payment event inbox (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось прочитать журнал событий платежей. Данные не изменены.")
        return
    if not rows:
        await message.answer("Очередь необработанных событий Telegram-платежей пуста.")
        return
    lines = [
        "TELEGRAM PAYMENT EVENT INBOX",
        "Только чтение. Команда не активирует доступ и не меняет статусы.",
        "received — событие сохранено, но обработка не завершена; needs_review — нужна ручная сверка.",
    ]
    for row in rows[:20]:
        first = (
            "первичный"
            if row["is_first_recurring"] == 1
            else "продление"
            if row["is_first_recurring"] == 0
            else "не определён"
        )
        lines.append(
            f"Charge ID: {row['charge_id']} · пользователь: {row['user_id']}\n"
            f"Сумма: {row['amount']} {row['currency']} · {first}\n"
            f"Срок из Telegram: {row['expires_at'] or 'не получен'}\n"
            f"Статус: {row['status']} · причина: "
            f"{_payment_review_reason_label(row['failure_reason'])}\n"
            f"Получено: {row['received_at']}"
        )
    if len(rows) > 20:
        lines.append("Показаны первые 20 записей из 100.")
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("payment_event_review"))
async def admin_payment_event_review(message: Message):
    """Promote one durable inbox event through the typed, fenced review service."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip():
        await message.answer("Формат: /payment_event_review CHARGE_ID")
        return
    charge_id = parts[1].strip()
    try:
        outcome = promote_payment_event_to_review(
            charge_id=charge_id,
            actor_id=message.from_user.id,
            request_chat_id=message.chat.id,
            request_message_id=message.message_id,
        )
    except Exception as exc:
        logging.error(
            "Could not promote Telegram payment event to fenced review (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось подтвердить результат переноса. Доступ не активирован. "
            "Проверь /payment_events; если событие уже в очереди, повторно переносить его не нужно."
        )
        return

    if outcome is PaymentEventReviewStatus.NOT_FOUND:
        await message.answer("Событие с таким charge_id не найдено. Данные не изменены.")
        return
    if outcome is PaymentEventReviewStatus.ALREADY_REFUNDED:
        await message.answer(
            "Этот платёж уже возвращён. Событие не перенесено в ручную проверку "
            "и не изменено."
        )
        return
    if outcome is PaymentEventReviewStatus.ALREADY_PROCESSED:
        await message.answer("Событие уже обработано. Повторная сверка не требуется.")
        return
    if outcome is PaymentEventReviewStatus.ALREADY_IN_REVIEW:
        await message.answer(
            "Событие уже находится в очереди ручной проверки. Доступ не активирован."
        )
        return
    if outcome is not PaymentEventReviewStatus.REVIEW_RECORDED:
        await message.answer(
            "Не удалось атомарно перевести событие в ручную проверку. "
            "Данные не изменены; проверь /payment_events."
        )
        return
    await message.answer(
        "Событие перенесено в журнал ручной сверки. Подписка не активирована, "
        "срок доступа не изменён и запросов к Telegram API не выполнялось. "
        "Для проверки используй /payment_review."
    )


@router.message(Command("subscription_chains"))
async def admin_subscription_chains(message: Message):
    """Read-only operator view of the local Telegram subscription chain ledger."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        chains = list_telegram_subscription_chains(limit=100)
    except Exception as exc:
        logging.error(
            "Could not read Telegram subscription chain ledger (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось прочитать реестр подписок. Данные не изменены.")
        return
    if not chains:
        await message.answer("В локальном реестре пока нет Telegram subscription chains.")
        return
    lines = [
        "ЛОКАЛЬНЫЙ РЕЕСТР TELEGRAM SUBSCRIPTION CHAINS",
        "Только чтение. Эта таблица пока не управляет доступом и не отменяет подписки.",
    ]
    for chain in chains[:20]:
        lines.append(
            f"Пользователь: {chain['user_id']} · тариф: {chain['plan']}\n"
            f"Исходный charge: {chain['initial_charge_id']}\n"
            f"Последний charge: {chain['last_charge_id']}\n"
            f"Срок: {chain['expires_at'] or 'не подтверждён'} · "
            f"автопродление: {chain['auto_renew']} · состояние: {chain['state']}"
        )
    if len(chains) > 20:
        lines.append("Показаны первые 20 записей из 100.")
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("subscription_audit"))
async def admin_subscription_audit(message: Message):
    """Read-only report of users with multiple distinct paid invoice payloads."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    try:
        findings, complete = await _scan_multiple_paid_invoice_payloads(message.bot)
    except Exception as exc:
        logging.error(
            "Could not audit Telegram Stars subscription payloads (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось выполнить аудит истории Telegram Stars. "
            "Никакие подписки и платежи не изменены."
        )
        return
    if not findings:
        result = (
            "В просмотренной истории не найдено пользователей с несколькими "
            "разными оплаченными invoice payload."
        )
        if not complete:
            result = "Аудит неполный: достигнут защитный предел страниц. " + result
        await message.answer(
            result
            + " Это не доказывает отсутствие нескольких подписок: повторное "
            "использование одного payload может скрыть отдельные цепочки."
        )
        return

    lines = [
        "ПОДОЗРЕНИЕ НА НЕСКОЛЬКО ПЛАТЁЖНЫХ ЦЕПОЧЕК",
        "Отчёт только для чтения. Автоотмена и изменение доступа не выполнялись.",
    ]
    for finding in findings[:10]:
        lines.append(f"\nПользователь Telegram ID: {finding['user_id']}")
        for chain in finding["chains"][:5]:
            latest = (
                chain["latest_date"].strftime("%Y-%m-%d %H:%M UTC")
                if chain["latest_date"] else "дата не указана"
            )
            lines.append(
                f"• {chain['plan']}: {chain['amount']} XTR; "
                f"платежей в цепочке: {chain['payment_count']}\n"
                f"  последняя дата в просмотренной истории: {latest}"
            )
        if len(finding["chains"]) > 5:
            lines.append("  Показаны первые 5 разных payload.")
    lines.append(f"Пользователей-кандидатов: {len(findings)}.")
    if len(findings) > 10:
        lines.append("Показаны первые 10 пользователей.")
    if not complete:
        lines.append("ВНИМАНИЕ: история просмотрена не полностью — достигнут предел страниц.")
    lines.append(
        "Наличие разных payload означает несколько отдельных оплаченных invoice-цепочек, "
        "но не подтверждает, что все подписки сейчас активны или продлеваются. "
        "Сверь каждую цепочку в Telegram вручную; один payload может соответствовать "
        "нескольким подпискам и тогда этот аудит их не различит."
    )
    await message.answer("\n\n".join(lines)[:3900])


@router.message(Command("paysupport"))
async def payment_support(message: Message):
    contact = os.getenv("SUPPORT_CONTACT", "").strip()
    contact_text = f"Контакт поддержки владельца: {contact}." if contact else (
        "Контакт поддержки владельца ещё не настроен; коммерческий запуск заблокирован."
    )
    await message.answer(
        "Поддержка по оплате «Антибедность». "
        + contact_text
        + " Опиши проблему и приложи дату, сумму в Stars и идентификатор платежа. "
        "Не отправляй данные карты, пароли или коды. "
        "Автоматические возвраты через эту команду пока не реализованы."
    )


async def _require_paid_followup(message: Message, feature: str) -> bool:
    """Require current privacy consent and active paid entitlement."""
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception as exc:
        logging.error(
            "Paid follow-up consent check failed (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось проверить согласие на обработку данных. "
            "Платная функция временно недоступна; попробуй позже."
        )
        return False
    if not consented:
        await message.answer(
            "Для доступа к платным финансовым функциям необходимо действующее согласие. "
            "Открой /privacy и при необходимости /accept_privacy."
        )
        return False

    try:
        subscription = get_subscription(message.from_user.id)
    except Exception as exc:
        logging.error(
            "Paid entitlement check failed (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось проверить подписку. Платная функция временно недоступна; "
            "попробуй позже. Доступ не изменён."
        )
        return False
    if subscription is None:
        await message.answer(
            f"{feature} доступно в платных тарифах. Посмотреть условия: /plans."
        )
        return False
    return True


async def _require_expense_privacy_consent(message: Message, state: FSMContext) -> bool:
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception as exc:
        logging.error(
            "Expense analysis consent check failed (exception_type=%s)",
            type(exc).__name__,
        )
        await state.clear()
        await message.answer(
            "Не удалось проверить согласие. Ввод расходов остановлен; "
            "данные не обрабатываются. Попробуй позже."
        )
        return False
    if not consented:
        await state.clear()
        await message.answer(
            "Для финансового анализа сначала ознакомься с /privacy и дай отдельное согласие. "
            "Разбивка расходов не будет собираться без согласия."
        )
        return False
    return True


@router.message(Command("expenses"))
async def start_expense_analysis(message: Message, state: FSMContext):
    """Start a paid expense breakdown; only completed reports are persisted."""
    if not await _require_expense_privacy_consent(message, state):
        return
    if not await _require_paid_followup(message, "Детальный анализ расходов"):
        await state.clear()
        return
    await state.clear()
    await state.set_state(ExpenseAnalysisForm.entering)
    await state.update_data(expense_items=[])
    await message.answer(
        "ДЕТАЛЬНЫЙ АНАЛИЗ РАСХОДОВ\n\n"
        "Отправляй по одной категории в формате:\n"
        "Продукты — 12000\n"
        "Транспорт — 3500\n"
        "Жильё — 20000\n\n"
        "Можно указать до 12 категорий. Суммы — за месяц, в рублях; "
        "копейки можно указать через точку или запятую. "
        "Когда закончишь, отправь /expenses_done. Для отмены — /expenses_cancel или общая команда /cancel.\n\n"
        "Незавершённый ввод хранится только во временной памяти диалога и теряется при перезапуске. "
        "После завершения результат сохраняется в базе максимум на 30 дней. Просмотр: /expenses_view; "
        "удаление: /expenses_delete."
    )


@router.message(Command("expenses_cancel"))
async def cancel_expense_analysis(message: Message, state: FSMContext):
    if await state.get_state() != ExpenseAnalysisForm.entering.state:
        await message.answer("Активного анализа расходов нет.")
        return
    await state.clear()
    await message.answer("Ввод категорий расходов отменён. Черновые данные удалены из памяти диалога.")



@router.message(Command("expenses_view"))
async def view_expense_analysis(message: Message, state: FSMContext):
    if not await _require_expense_privacy_consent(message, state):
        return
    try:
        saved = get_expense_breakdown_uow(message.from_user.id)
        if saved is None:
            await message.answer("Сохранённой разбивки нет или срок её хранения истёк. Начни новый анализ: /expenses.")
            return
        items = [ExpenseItem(item["category"], item["amount_kopecks"]) for item in saved["items"]]
        result = analyze_expenses(items)
    except Exception as exc:
        logging.error("Saved expense breakdown could not be loaded (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось безопасно загрузить сохранённую разбивку. Данные не изменены; попробуй позже.")
        return
    lines = ["СОХРАНЁННАЯ СТРУКТУРА РАСХОДОВ"]
    total = (Decimal(result.total_kopecks) / Decimal(100)).quantize(Decimal("0.01"))
    lines.append("Всего: " + f"{total:,.2f}".replace(",", " ").replace(".", ",") + " ₽")
    for item in result.categories:
        amount = (Decimal(item.amount_kopecks) / Decimal(100)).quantize(Decimal("0.01"))
        amount_text = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
        share = f"{item.share_percent}%" if item.share_percent is not None else "доля не рассчитывается"
        lines.append(f"• {item.category}: {amount_text} ₽ — {share}")
    lines.append(f"Срок хранения до: {saved['expires_at']}. Удалить: /expenses_delete.")
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Expense breakdown delivery authorization failed")
        return
    await message.answer("\n".join(lines))


@router.message(Command("expenses_delete"))
async def delete_saved_expense_analysis(message: Message):
    try:
        deleted = delete_expense_breakdown_uow(message.from_user.id)
    except Exception as exc:
        logging.error("Saved expense breakdown deletion failed (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось подтвердить удаление. Попробуй позже; не считай данные удалёнными.")
        return
    await message.answer(
        "Сохранённая разбивка расходов удалена из прикладной базы."
        if deleted else "Сохранённой разбивки расходов нет."
    )


@router.message(Command("expenses_done"))
async def finish_expense_analysis(message: Message, state: FSMContext):
    if await state.get_state() != ExpenseAnalysisForm.entering.state:
        await message.answer("Сначала начни анализ командой /expenses.")
        return
    if not await _require_expense_privacy_consent(message, state):
        return
    if not await _require_paid_followup(message, "Детальный анализ расходов"):
        await state.clear()
        return
    data = await state.get_data()
    items = data.get("expense_items", [])
    if not items:
        await message.answer("Пока нет ни одной категории. Добавь хотя бы одну или отправь /cancel.")
        return
    try:
        result = analyze_expenses(items)
        saved = save_expense_breakdown_uow(
            message.from_user.id,
            [{"category": item.category, "amount_kopecks": item.amount_kopecks} for item in items],
        )
        if saved is None:
            await state.clear()
            await message.answer(
                "Согласие или платный доступ изменились. Разбивка не сохранена; проверь /privacy и /plans."
            )
            return
    except Exception as exc:
        log_exception_safely("Expense analysis could not be calculated or saved")
        await state.clear()
        await message.answer("Не удалось рассчитать разбивку. Начни заново командой /expenses.")
        return

    lines = [
        "СТРУКТУРА РАСХОДОВ ЗА МЕСЯЦ",
        f"Всего по введённым категориям: {(Decimal(result.total_kopecks) / Decimal(100)):,.2f}".replace(",", " ").replace(".", ",") + " ₽",
        "",
    ]
    for item in result.categories:
        amount = (Decimal(item.amount_kopecks) / Decimal(100)).quantize(Decimal("0.01"))
        amount_text = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
        share = f"{item.share_percent}%" if item.share_percent is not None else "доля не рассчитывается"
        lines.append(f"• {item.category}: {amount_text} ₽ — {share}")
    if result.largest_category:
        lines.extend(["", f"Самая крупная категория: {result.largest_category}."])
    lines.extend([
        "",
        "Это описание введённых сумм, а не оценка того, какие расходы можно безопасно сократить. "
        "Проверь, что обязательные платежи, жильё, питание и лекарства учтены полностью.",
        "Результат сохранён в прикладной базе на срок до 30 дней. Его можно открыть через /expenses_view или удалить через /expenses_delete.",
    ])
    await state.clear()
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Expense analysis delivery authorization failed")
        return
    await message.answer("\n".join(lines))


@router.message(ExpenseAnalysisForm.entering)
async def collect_expense_category(message: Message, state: FSMContext):
    if not await _require_expense_privacy_consent(message, state):
        return
    if not await _require_paid_followup(message, "Детальный анализ расходов"):
        await state.clear()
        return
    try:
        item = parse_expense_line(message.text or "")
    except ValueError as exc:
        await message.answer(
            f"{exc}. Пример: Продукты — 12000. Завершить ввод: /expenses_done."
        )
        return
    data = await state.get_data()
    items = list(data.get("expense_items", []))
    if len(items) >= 12:
        await message.answer("Достигнут лимит 12 категорий. Отправь /expenses_done для расчёта.")
        return
    if any(existing.category.casefold() == item.category.casefold() for existing in items):
        await message.answer("Такая категория уже есть. Используй уникальное название категории.")
        return
    items.append(item)
    await state.update_data(expense_items=items)
    await message.answer(
        f"Добавлено: {item.category} — {Decimal(item.amount_kopecks) / Decimal(100):.2f} ₽. "
        f"Категорий: {len(items)}/12. Добавь следующую или отправь /expenses_done."
    )


async def _require_savings_plan_access(message: Message, state: FSMContext) -> bool:
    """Require the current privacy consent and paid entitlement at every wizard step."""
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception as exc:
        logging.error("Savings plan consent check failed (exception_type=%s)", type(exc).__name__)
        await state.clear()
        await message.answer(
            "Не удалось проверить согласие. Ввод цели накоплений остановлен; данные не обрабатываются. Попробуй позже."
        )
        return False
    if not consented:
        await state.clear()
        await message.answer(
            "Согласие отсутствует или устарело. Ввод цели накоплений остановлен. Прочитай /privacy "
            "и дай отдельное согласие, затем начни заново."
        )
        return False
    allowed = await _require_paid_followup(message, "Сценарий планирования накоплений")
    if not allowed:
        await state.clear()
    return allowed


def _parse_savings_horizon(value: str) -> int | None:
    raw = (value or "").strip().casefold()
    if raw in {"нет", "-", "не знаю", "без срока"}:
        return None
    if not re.fullmatch(r"\d{1,4}", raw):
        raise ValueError("Укажи срок целым числом месяцев от 1 до 1200 или отправь «нет»")
    months = int(raw)
    if not 1 <= months <= 1200:
        raise ValueError("Срок должен быть от 1 до 1200 месяцев")
    return months


@router.message(Command("savings_plan"))
async def start_savings_plan(message: Message, state: FSMContext):
    if not await _require_savings_plan_access(message, state):
        return
    await state.clear()
    await state.set_state(SavingsPlanForm.target)
    await message.answer(
        "ПЛАН НАКОПЛЕНИЙ\n\n"
        "Ввод временный: цель, текущие накопления и взнос не записываются в базу. "
        "Черновик очищается после расчёта или отмены и теряется при перезапуске бота. "
        "Не указывай номера счетов и другие идентификаторы.\n\n"
        "Шаг 1/4. Какую сумму хочешь накопить? Укажи цель в рублях. "
        "Для отмены: /savings_plan_cancel."
    )


@router.message(Command("savings_plan_cancel"))
async def cancel_savings_plan(message: Message, state: FSMContext):
    if await state.get_state() not in {
        SavingsPlanForm.target.state, SavingsPlanForm.current.state,
        SavingsPlanForm.monthly_contribution.state, SavingsPlanForm.horizon.state,
    }:
        await message.answer("Активного расчёта накоплений нет.")
        return
    await state.clear()
    await message.answer("Расчёт накоплений отменён. Черновые данные удалены из временной памяти диалога.")


@router.message(SavingsPlanForm.target)
async def collect_savings_target(message: Message, state: FSMContext):
    if not await _require_savings_plan_access(message, state):
        return
    try:
        amount = _parse_ruble_amount(message.text or "")
        if amount <= 0:
            raise ValueError("Цель накоплений должна быть больше нуля")
    except ValueError as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /savings_plan_cancel.")
        return
    await state.update_data(target_kopecks=amount)
    await state.set_state(SavingsPlanForm.current)
    await message.answer("Шаг 2/4. Сколько уже накоплено для этой цели? Если пока ничего — укажи 0 ₽.")


@router.message(SavingsPlanForm.current)
async def collect_savings_current(message: Message, state: FSMContext):
    if not await _require_savings_plan_access(message, state):
        return
    try:
        amount = _parse_ruble_amount(message.text or "")
    except ValueError as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /savings_plan_cancel.")
        return
    await state.update_data(current_kopecks=amount)
    await state.set_state(SavingsPlanForm.monthly_contribution)
    await message.answer("Шаг 3/4. Сколько реально можешь откладывать каждый месяц? Если пока 0 ₽ — так и укажи.")


@router.message(SavingsPlanForm.monthly_contribution)
async def collect_savings_contribution(message: Message, state: FSMContext):
    if not await _require_savings_plan_access(message, state):
        return
    try:
        amount = _parse_ruble_amount(message.text or "")
    except ValueError as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /savings_plan_cancel.")
        return
    await state.update_data(monthly_contribution_kopecks=amount)
    await state.set_state(SavingsPlanForm.horizon)
    await message.answer(
        "Шаг 4/4. Есть желаемый срок достижения цели? Укажи число месяцев от 1 до 1200. "
        "Если срока пока нет — отправь «нет»."
    )


@router.message(SavingsPlanForm.horizon)
async def finish_savings_plan(message: Message, state: FSMContext):
    if not await _require_savings_plan_access(message, state):
        return
    try:
        horizon = _parse_savings_horizon(message.text or "")
        data = await state.get_data()
        result = calculate_savings_scenario(
            target_kopecks=data["target_kopecks"],
            current_kopecks=data["current_kopecks"],
            monthly_contribution_kopecks=data["monthly_contribution_kopecks"],
            horizon_months=horizon,
        )
    except (ValueError, KeyError) as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /savings_plan_cancel.")
        return

    lines = [
        "РАСЧЁТ НАКОПЛЕНИЙ",
        f"Цель: {_format_financial_money(result.target_kopecks)}",
        f"Уже накоплено: {_format_financial_money(result.current_kopecks)}",
        f"Осталось до цели: {_format_financial_money(result.remaining_kopecks)}",
    ]
    if result.months_to_goal == 0:
        lines.append("Цель уже достигнута по указанным данным.")
    elif result.months_to_goal is None:
        lines.append("Срок пока нельзя рассчитать: ежемесячный взнос равен 0 ₽.")
    else:
        lines.append(
            f"При взносе {_format_financial_money(result.monthly_contribution_kopecks)} в месяц "
            f"ориентировочный срок — {result.months_to_goal} мес. без учёта доходности и инфляции."
        )
    if result.required_monthly_kopecks is not None:
        lines.append(
            f"Чтобы достичь цели за {horizon} мес., математически потребуется в среднем "
            f"{_format_financial_money(result.required_monthly_kopecks)} в месяц."
        )
    lines.extend([
        "Это арифметический сценарий, а не рекомендация откладывать сумму любой ценой. "
        "Сначала учитывай обязательные расходы, минимальные платежи по долгам и резерв.",
        "Доходность, проценты, комиссии и инфляция не учитываются; фактический результат может отличаться.",
    ])
    await state.clear()
    await message.answer("\n".join(lines))


async def _require_debt_plan_access(message: Message, state: FSMContext) -> bool:
    """Require current privacy consent and paid entitlement at every wizard step."""
    try:
        consented = has_privacy_consent(message.from_user.id)
    except Exception as exc:
        logging.error("Debt plan consent check failed (exception_type=%s)", type(exc).__name__)
        await state.clear()
        await message.answer(
            "Не удалось проверить согласие. Ввод долгов остановлен; данные не обрабатываются. Попробуй позже."
        )
        return False
    if not consented:
        await state.clear()
        await message.answer(
            "Согласие отсутствует или устарело. Ввод долгов остановлен. Прочитай /privacy "
            "и дай отдельное согласие, затем начни заново."
        )
        return False
    allowed = await _require_paid_followup(message, "Сценарий расчёта долгов")
    if not allowed:
        await state.clear()
    return allowed


def _format_financial_money(kopecks: int) -> str:
    amount = (Decimal(kopecks) / Decimal(100)).quantize(Decimal("0.01"))
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


@router.message(Command("debt_plan"))
async def start_debt_plan(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    await state.clear()
    await state.set_state(DebtPlanForm.monthly_income)
    await state.update_data(debts=[])
    await message.answer(
        "РАСЧЁТ ПЛАНА ПО ДОЛГАМ\n\n"
        "Ввод временный: данные не записываются в базу и удаляются после расчёта, "
        "отмены или перезапуска бота. Не указывай номера договоров и другие идентификаторы.\n\n"
        "Шаг 1/6. Укажи среднемесячный доход в рублях. Для отмены: /debt_plan_cancel."
    )


@router.message(Command("debt_plan_cancel"))
async def cancel_debt_plan(message: Message, state: FSMContext):
    if await state.get_state() not in {item.state for item in (
        DebtPlanForm.monthly_income, DebtPlanForm.essential_expenses,
        DebtPlanForm.other_fixed_expenses, DebtPlanForm.debts,
        DebtPlanForm.strategy, DebtPlanForm.extra_payment,
    )}:
        await message.answer("Активного расчёта долгов нет.")
        return
    await state.clear()
    await message.answer("Расчёт долгов отменён. Черновые данные удалены из временной памяти диалога.")


@router.message(DebtPlanForm.monthly_income)
async def collect_debt_income(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    try:
        amount = _parse_ruble_amount(message.text or "")
    except ValueError as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /debt_plan_cancel.")
        return
    await state.update_data(monthly_income_kopecks=amount)
    await state.set_state(DebtPlanForm.essential_expenses)
    await message.answer("Шаг 2/6. Укажи обязательные расходы в месяц: жильё, питание, транспорт, лекарства и другие необходимые траты.")


@router.message(DebtPlanForm.essential_expenses)
async def collect_debt_essential(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    try:
        amount = _parse_ruble_amount(message.text or "")
    except ValueError as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /debt_plan_cancel.")
        return
    await state.update_data(essential_expenses_kopecks=amount)
    await state.set_state(DebtPlanForm.other_fixed_expenses)
    await message.answer("Шаг 3/6. Укажи прочие фиксированные расходы в месяц (например, связь, страховки, обязательные подписки). Если их нет — 0.")


@router.message(DebtPlanForm.other_fixed_expenses)
async def collect_debt_fixed_expenses(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    try:
        amount = _parse_ruble_amount(message.text or "")
    except ValueError as exc:
        await message.answer(f"{exc}. Повтори ввод или отправь /debt_plan_cancel.")
        return
    await state.update_data(other_fixed_expenses_kopecks=amount, debts=[])
    await state.set_state(DebtPlanForm.debts)
    await message.answer(
        "Шаг 4/6. Добавь долги по одному в формате:\n"
        "Кредитка | 85000 | 5000 | 29,9 | Да\n"
        "Поля: название | остаток ₽ | минимальный платёж ₽ | годовая ставка % (или -) | просрочка Да/Нет.\n"
        "Можно добавить до 12 долгов. Когда закончишь, отправь /debt_done."
    )


@router.message(Command("debt_done"))
async def finish_debt_entries(message: Message, state: FSMContext):
    if await state.get_state() != DebtPlanForm.debts.state:
        await message.answer("Сначала начни расчёт командой /debt_plan.")
        return
    if not await _require_debt_plan_access(message, state):
        return
    data = await state.get_data()
    if not data.get("debts"):
        await message.answer("Добавь хотя бы один долг перед продолжением.")
        return
    await state.set_state(DebtPlanForm.strategy)
    await message.answer(
        "Шаг 5/6. Выбери порядок приоритетов: отправь avalanche (сначала просрочки, затем максимальная известная ставка) "
        "или snowball (сначала просрочки, затем наименьший остаток)."
    )


@router.message(DebtPlanForm.debts)
async def collect_debt_item(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    try:
        item = parse_debt_line(message.text or "")
    except ValueError as exc:
        await message.answer(f"{exc}\nПример: Кредитка | 85000 | 5000 | 29,9 | Да")
        return
    data = await state.get_data()
    debts = list(data.get("debts", []))
    if len(debts) >= 12:
        await message.answer("Достигнут лимит 12 долгов. Отправь /debt_done для расчёта.")
        return
    if any(existing.name.casefold() == item.name.casefold() for existing in debts):
        await message.answer("Название уже использовано. Укажи уникальное название долга.")
        return
    debts.append(item)
    await state.update_data(debts=debts)
    await message.answer(f"Добавлено: {item.name}. Долгов: {len(debts)}/12. Добавь следующий или отправь /debt_done.")


@router.message(DebtPlanForm.strategy)
async def collect_debt_strategy(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    value = (message.text or "").strip().casefold()
    aliases = {
        "avalanche": "avalanche", "лавина": "avalanche",
        "snowball": "snowball", "снежный ком": "snowball",
    }
    strategy = aliases.get(value)
    if strategy is None:
        await message.answer("Отправь avalanche (лавина) или snowball (снежный ком).")
        return
    await state.update_data(strategy=strategy)
    await state.set_state(DebtPlanForm.extra_payment)
    await message.answer(
        "Шаг 6/6. Какой дополнительный платёж сверх всех минимальных платежей ты хочешь рассмотреть в месяц? "
        "Укажи сумму в рублях; если не планируешь дополнительный платёж — отправь 0."
    )


@router.message(DebtPlanForm.extra_payment)
async def finish_debt_plan(message: Message, state: FSMContext):
    if not await _require_debt_plan_access(message, state):
        return
    try:
        requested = _parse_ruble_amount(message.text or "")
        data = await state.get_data()
        result = plan_debt_repayment(
            monthly_income_kopecks=data["monthly_income_kopecks"],
            essential_expenses_kopecks=data["essential_expenses_kopecks"],
            other_fixed_expenses_kopecks=data["other_fixed_expenses_kopecks"],
            debts=data["debts"],
            strategy=data["strategy"],
            requested_extra_payment_kopecks=requested,
        )
    except (ValueError, KeyError) as exc:
        logging.error("Debt plan calculation rejected input (exception_type=%s)", type(exc).__name__)
        await state.clear()
        await message.answer("Не удалось безопасно рассчитать план из введённых данных. Начни заново: /debt_plan.")
        return

    lines = [
        "РАСЧЁТ ДОЛГОВ",
        f"Общий остаток долгов: {_format_financial_money(result.total_debt_kopecks)}",
        f"Сумма минимальных платежей: {_format_financial_money(result.total_minimum_payments_kopecks)} в месяц",
        f"Стратегия приоритета: {data['strategy']}.",
        f"Остаток после обязательных расходов и минимальных платежей: {_format_financial_money(result.monthly_surplus_after_minimums_kopecks)}",
    ]
    if result.status == "cash_flow_deficit":
        lines.extend([
            "Денежный дефицит: дополнительный платёж сверх минимумов равен 0 ₽.",
            "Приоритет сейчас — устойчивость денежного потока и обязательные расходы. Не увеличивай платежи за счёт необходимых расходов.",
        ])
    elif result.status == "no_surplus":
        lines.append("Свободного остатка нет: дополнительный платёж сверх минимумов равен 0 ₽.")
    else:
        lines.append(
            f"Запрошенный дополнительный платёж: {_format_financial_money(result.requested_extra_payment_kopecks or 0)}."
        )
        lines.append(
            f"Безопасный предел дополнительного платежа по введённым данным: {_format_financial_money(result.safe_extra_payment_limit_kopecks)}."
        )
        lines.append(
            f"После такого дополнительного платежа останется: {_format_financial_money(result.monthly_surplus_after_minimums_kopecks - result.safe_extra_payment_limit_kopecks)}."
        )
    lines.append("Очередность приоритетов:")
    lines.extend(f"{index}. {name}" for index, name in enumerate(result.priority_order, 1))
    lines.append(
        "Просроченные долги выводятся первыми. Avalanche далее сортирует по известной ставке от высокой к низкой; "
        "Snowball — по наименьшему остатку. Это порядок внимания, а не указание пропускать минимальные платежи."
    )
    lines.append(
        "Расчёт не определяет дату полного погашения и сумму будущей переплаты; он не учитывает изменение ставок, "
        "штрафы и условия договоров. Проверь введённые суммы и условия кредиторов."
    )
    await state.clear()
    await message.answer("\n".join(lines))


def _paginate_telegram_blocks(blocks: list[str], limit: int = 3900) -> list[str]:
    """Split complete logical blocks into Telegram-safe messages without truncation."""
    if type(limit) is not int or limit < 100:
        raise ValueError("Telegram message limit must be at least 100 characters")
    pages: list[str] = []
    current = ""
    for raw_block in blocks:
        block = str(raw_block)
        fragments = (
            [block[index:index + limit] for index in range(0, len(block), limit)]
            if len(block) > limit else [block]
        )
        for fragment in fragments:
            candidate = fragment if not current else current + "\n\n" + fragment
            if len(candidate) <= limit:
                current = candidate
            else:
                if current:
                    pages.append(current)
                current = fragment
    if current:
        pages.append(current)
    return pages


async def _answer_telegram_blocks(message: Message, blocks: list[str]) -> None:
    for page in _paginate_telegram_blocks(blocks):
        await message.answer(page)


@router.message(Command("plan"))
async def show_plan(message: Message):
    try:
        tasks = get_tasks_with_consent(message.from_user.id)
    except Exception as exc:
        logging.error("Plan read failed (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось загрузить план. Данные не изменены; попробуй позже.")
        return
    if tasks is None:
        await message.answer(
            "Для просмотра плана нужно действующее согласие. Открой /privacy и при необходимости /accept_privacy."
        )
        return
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Plan delivery authorization failed")
        return
    if not tasks:
        await message.answer("План пока не сформирован. Сначала пройди диагностику.")
        return
    blocks = ["ТВОЙ ПЛАН ДЕЙСТВИЙ:"]
    for index, task in enumerate(tasks, 1):
        marker = "✅" if task.status == "done" else "▫️"
        blocks.append(
            f"{marker} {index}. {task.title}\n"
            f"ID: {task.task_id} · срок: {datetime.fromisoformat(task.due_at).strftime('%d.%m.%Y')}"
        )
    blocks.append("Чтобы отметить задачу: /done ID_ЗАДАЧИ")
    await _answer_telegram_blocks(message, blocks)

@router.message(Command("calendar"))
async def show_plan_calendar(message: Message):
    if not await _require_paid_followup(message, "Календарь сопровождения"):
        return
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            adjusted = uow.paid_followup.rebalance_overdue_tasks(
                user_id=message.from_user.id,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
            if adjusted is None:
                tasks = None
            else:
                tasks = uow.paid_followup.get_plan_calendar(
                    user_id=message.from_user.id,
                    privacy_version=PRIVACY_NOTICE_VERSION,
                    now=utc_now(),
                )
        if adjusted is None or tasks is None:
            await message.answer(
                "Доступ к календарю изменился: проверь действующее согласие и платную подписку."
            )
            return
    except Exception as exc:
        logging.error(
            "Plan calendar read/adaptation failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer("Не удалось обновить или загрузить календарь. Повтори команду позже.")
        return
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Plan calendar delivery authorization failed")
        return
    if not tasks:
        await message.answer("Активного календаря пока нет. Сначала пройди диагностику и открой /plan.")
        return

    now = utc_now()
    start = datetime.fromisoformat(tasks[0].created_at)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    weeks = {}
    overdue = 0
    completed = 0
    max_day = 1
    for task in tasks:
        due = datetime.fromisoformat(task.due_at)
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        day = max(1, (due.date() - start.date()).days)
        week = (day - 1) // 7 + 1
        max_day = max(max_day, day)
        weeks.setdefault(week, []).append((task, due, day))
        if task.status == "done":
            completed += 1
        elif due < now:
            overdue += 1

    total = len(tasks)
    blocks = [
        "КАЛЕНДАРЬ ФИНАНСОВОГО СОПРОВОЖДЕНИЯ",
        f"Горизонт: до {max_day} дней · задач: {total} · выполнено: {completed} · просрочено: {overdue}",
        f"Прогресс: {round(completed * 100 / total)}%.",
    ]
    if adjusted:
        blocks.append(f"Автоматически скорректированы сроки {adjusted} просроченных/последующих задач; контрольные точки и вручную перенесённые даты сохранены.")
    for week in sorted(weeks):
        first_day = (week - 1) * 7 + 1
        last_day = min(week * 7, max_day)
        blocks.append(f"НЕДЕЛЯ {week} · дни {first_day}–{last_day}")
        for task, due, day in weeks[week]:
            if task.status == "done":
                marker = "✅"
            elif due < now:
                marker = "⚠️"
            else:
                marker = "▫️"
            blocks.append(
                f"{marker} День {day} · {due:%d.%m.%Y}: {task.title}\n"
                f"ID: {task.task_id}"
            )
    blocks.append(
        "Отметить выполнение: /done ID_ЗАДАЧИ · Перенести срок: "
        "/reschedule ID_ЗАДАЧИ 7 · История планов: /plan_history"
    )
    await _answer_telegram_blocks(message, blocks)

@router.message(Command("plan_history"))
async def show_plan_history(message: Message):
    if not await _require_paid_followup(message, "История планов"):
        return
    try:
        history = get_plan_history_with_consent(message.from_user.id, 5)
    except Exception as exc:
        logging.error(
            "Plan history read failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer("Не удалось загрузить историю планов. Данные не изменены; попробуй позже.")
        return
    if history is None:
        await message.answer(
            "Доступ к истории планов изменился: проверь действующее согласие и платную подписку."
        )
        return
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Plan history delivery authorization failed")
        return
    if not history:
        await message.answer("Предыдущих планов пока нет. После повторной диагностики здесь появится история.")
        return
    lines = ["ИСТОРИЯ ПЛАНОВ СОПРОВОЖДЕНИЯ"]
    for index, plan in enumerate(history, 1):
        created = datetime.fromisoformat(plan.created_at)
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        lines.append(
            f"{index}. План от {created:%d.%m.%Y %H:%M} UTC\n"
            f"   Выполнено до пересмотра: {plan.completed}/{plan.total}."
        )
        if plan.diagnostic_income_kopecks is not None:
            income = Decimal(plan.diagnostic_income_kopecks) / Decimal(100)
            balance = Decimal(plan.diagnostic_balance_kopecks or 0) / Decimal(100)
            recorded = plan.diagnostic_recorded_at
            lines.append(
                f"   Исходная диагностика ({recorded}): доход {income:,.2f} ₽/мес., "
                f"баланс {balance:,.2f} ₽/мес."
            )
            if plan.diagnostic_debt_ratio is not None:
                ratio = Decimal(str(plan.diagnostic_debt_ratio)) * Decimal(100)
                lines.append(f"   Долговая нагрузка: {ratio:.1f}%.")
            if plan.diagnostic_reserve_months is not None:
                reserve = Decimal(str(plan.diagnostic_reserve_months))
                lines.append(f"   Финансовый резерв: {reserve:.1f} мес.")
            if plan.diagnostic_risk_level is not None:
                lines.append(f"   Уровень риска: {plan.diagnostic_risk_level}.")
        if plan.next_revision_source:
            reason = {
                "diagnostic_refresh": "новая финансовая диагностика",
                "premium_purchase": "покупка тарифа Премиум",
            }.get(plan.next_revision_source, "ручное обновление плана")
            open_before = int(plan.previous_open_count or 0)
            done_before = int(plan.previous_done_count or 0)
            new_count = int(plan.new_task_count or 0)
            lines.append(
                f"   Пересмотрен: {reason}. На момент пересмотра: "
                f"{open_before} открытых, {done_before} выполненных задач; "
                f"в новой версии создано {new_count} задач."
            )
            if open_before:
                lines.append(
                    "   Незавершённые задачи сохранены в архиве предыдущей версии; "
                    "они не перенесены автоматически без проверки актуальности."
                )
    lines.append("Повторная диагностика создаёт новый план, а предыдущий сохраняется в истории. Незавершённые задачи можно проверить через /plan_archive и перенести выборочно командой /carry_task.")
    await message.answer("\n".join(lines))

@router.message(Command("plan_archive"))
async def show_archived_plan_tasks(message: Message):
    if not await _require_paid_followup(message, "Архив незавершённых задач"):
        return
    try:
        tasks = get_archived_open_tasks_with_consent(message.from_user.id, limit=30)
    except Exception as exc:
        logging.error(
            "Archived plan tasks read failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer("Не удалось загрузить архив задач. Данные не изменены; попробуй позже.")
        return
    if tasks is None:
        await message.answer(
            "Доступ к архиву изменился: проверь действующее согласие и платную подписку."
        )
        return
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Archived task delivery authorization failed")
        return
    if not tasks:
        await message.answer(
            "Незавершённых задач для переноса нет. Выполненные задачи доступны в /plan_history."
        )
        return
    blocks = [
        "АРХИВ НЕЗАВЕРШЁННЫХ ЗАДАЧ",
        "Выбери только те задачи, которые всё ещё актуальны. Перенос выполняется "
        "в текущий план с новым сроком от сегодняшнего дня.",
    ]
    for index, task in enumerate(tasks, 1):
        try:
            due = datetime.fromisoformat(task.due_at)
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            due_label = f"{due:%d.%m.%Y}"
        except (TypeError, ValueError, OverflowError):
            due_label = "дата не распознана"
            logging.warning("Archived task has invalid due_at")
        blocks.append(
            f"{index}. {task.title}\\n"
            f"Старый срок: {due_label} · ID: {task.task_id}\\n"
            f"Перенос: /carry_task {task.task_id} 7"
        )
    await _answer_telegram_blocks(message, blocks)

@router.message(Command("carry_task"))
async def carry_archived_task(message: Message):
    if not await _require_paid_followup(message, "Перенос незавершённой задачи"):
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[2].isdigit():
        await message.answer(
            "Формат: /carry_task ID_ЗАДАЧИ ДНЕЙ. Пример: /carry_task 0123456789abcdef0123456789abcdef 7. "
            "Срок задаётся от сегодняшнего дня, от 1 до 30 дней."
        )
        return
    days = int(parts[2])
    if not 1 <= days <= 30:
        await message.answer("Новый срок должен быть от 1 до 30 дней.")
        return
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            new_task_id = uow.paid_followup.carry_forward_archived_task(
                user_id=message.from_user.id,
                task_id=parts[1],
                days_from_today=days,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
    except Exception as exc:
        logging.error(
            "Archived task carry-forward failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer(
            "Не удалось перенести задачу. Данные не изменены; попробуй позже."
        )
        return
    if new_task_id is None:
        await message.answer(
            "Задача не перенесена: возможно, изменился доступ или согласие, либо задача "
            "недоступна для переноса. Проверь ID в /plan_archive, активный план и отсутствие "
            "такой же задачи. Повторный перенос одной задачи запрещён."
        )
        return
    due_at = utc_now() + timedelta(days=days)
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Archived task carry-forward delivery authorization failed")
        return
    await message.answer(
        "Задача добавлена в текущий план. Старую запись сохранил в архиве; "
        "новый срок зафиксирован и не будет автоматически сдвигаться.\\n"
        f"Новый ID: {new_task_id} · срок: {due_at:%d.%m.%Y}.\\n"
        "Проверить: /plan или /calendar."
    )


@router.message(Command("task_history"))
async def show_task_schedule_history(message: Message):
    if not await _require_paid_followup(message, "История изменения сроков задач"):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer(
            "Формат: /task_history ID_ЗАДАЧИ. ID можно взять из /plan или /calendar."
        )
        return
    task_id = parts[1].strip()
    try:
        history = get_task_schedule_history_with_consent(message.from_user.id, task_id)
    except ValueError:
        await message.answer("Некорректный ID задачи. Скопируй его из /plan или /calendar.")
        return
    except Exception as exc:
        logging.error(
            "Task schedule history failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer("Не удалось загрузить историю сроков. Попробуй позже.")
        return
    if history is None:
        await message.answer(
            "Задача не найдена или доступ к истории изменился. Проверь ID и действующую подписку."
        )
        return

    lines = [
        f"История сроков: {history.title}",
        f"Текущий статус: {history.status}; текущий срок: "
        f"{datetime.fromisoformat(history.due_at).strftime('%d.%m.%Y')}.",
    ]
    if not history.events:
        lines.append("Переносов срока ещё не было.")
    else:
        lines.append(f"Всего изменений срока: {len(history.events)}.")
        for event in history.events:
            source = {
                "manual": "перенос по просьбе пользователя",
                "adaptive": "автоматическая адаптация календаря",
            }.get(event.source, "изменение срока")
            lines.append(
                f"• {datetime.fromisoformat(event.created_at).strftime('%d.%m.%Y')} — {source}: "
                f"{datetime.fromisoformat(event.old_due_at).strftime('%d.%m.%Y')} → "
                f"{datetime.fromisoformat(event.new_due_at).strftime('%d.%m.%Y')}."
            )
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Task history delivery authorization failed")
        return
    await _answer_telegram_blocks(message, ["\n".join(lines)])

@router.message(Command("done"))
async def mark_task_done(message: Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Укажи ID задачи из команды /plan. Пример: /done a1b2c3d4")
        return
    task_id = parts[1].strip()
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            result = uow.paid_followup.complete_task_and_rebalance(
                user_id=message.from_user.id,
                task_id=task_id,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
        if result is None:
            await message.answer(
                "Платная функция недоступна: проверь действующее согласие на обработку данных "
                "и активность подписки. При необходимости открой /privacy."
            )
            return
        if result.task_title is None:
            await message.answer("Открытая задача с таким ID не найдена. Проверь /plan.")
            return
        task_title = result.task_title
        done, total, adjusted = result.done, result.total, result.adjusted_count
    except Exception as exc:
        logging.error("Atomic task completion failed (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось подтвердить изменение. Проверь /plan перед повторной попыткой.")
        return

    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Task completion delivery authorization failed")
        return

    title = task_title.strip().casefold()
    if title.startswith("контрольная точка 90 дней:"):
        await message.answer(
            f"Контрольная точка 90 дней завершена. Прогресс плана: {done}/{total}.\n\n"
            "Следующий этап — повторная финансовая диагностика: отправь /start и выбери "
            "«Начать диагностику». По её результатам будет сформирован новый план, "
            "а предыдущий останется в /plan_history."
        )
    elif title.startswith("контрольная точка 60 дней:"):
        await message.answer(
            f"Контрольная точка 60 дней завершена. Прогресс плана: {done}/{total}.\n\n"
            "Сверь динамику долгов, обязательных платежей и финансового резерва в /progress; "
            "при изменении обстоятельств обнови данные повторной диагностикой."
        )
    elif title.startswith("контрольная точка 30 дней:"):
        await message.answer(
            f"Контрольная точка 30 дней завершена. Прогресс плана: {done}/{total}.\n\n"
            "Пересмотри бюджет и расходы, затем проверь изменения в /progress. "
            "Если финансовая ситуация существенно изменилась, пройди диагностику повторно."
        )
    else:
        await message.answer(f"Отлично! Задача выполнена. Прогресс: {done}/{total}.")

    if adjusted:
        try:
            if not authorize_sensitive_data_delivery(message.from_user.id):
                return
        except Exception:
            log_exception_safely("Task calendar adjustment delivery authorization failed")
            return
        await message.answer(
            f"Я также адаптировал календарь: скорректировано сроков — {adjusted}. "
            "Контрольные точки и вручную перенесённые задачи сохранены."
        )


@router.message(Command("reschedule"))
async def reschedule_plan_task(message: Message):
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[2].isdigit():
        await message.answer(
            "Формат: /reschedule ID_ЗАДАЧИ КОЛИЧЕСТВО_ДНЕЙ. "
            "Например: /reschedule a1b2c3d4 7. Срок будет перенесён на указанное число дней от сегодня."
        )
        return
    days = int(parts[2])
    if not 1 <= days <= 30:
        await message.answer("Можно перенести задачу на срок от 1 до 30 дней от сегодняшней даты.")
        return
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            updated = uow.paid_followup.reschedule_task(
                user_id=message.from_user.id,
                task_id=parts[1],
                days_from_today=days,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
    except Exception as exc:
        logging.error(
            "Atomic plan task reschedule failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer("Не удалось подтвердить перенос. Проверь /calendar перед повторной попыткой.")
        return
    if updated is None:
        await message.answer(
            "Платная функция недоступна: проверь действующее согласие на обработку данных "
            "и активность подписки. При необходимости открой /privacy."
        )
        return
    if not updated:
        await message.answer("Открытая задача с таким ID не найдена. Проверь /calendar.")
        return
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Task reschedule delivery authorization failed")
        return
    await message.answer(
        f"Срок задачи перенесён на {days} дн. от сегодняшней даты. "
        "Новый срок и неделю можно посмотреть в /calendar."
    )


def _format_financial_snapshot_comparison(latest: dict, previous: dict) -> list[str]:
    """Describe changes between two user-reported diagnostic snapshots without inferring causes."""
    def value(snapshot, key):
        try:
            return snapshot[key]
        except (KeyError, IndexError, TypeError):
            return None

    lines = []
    adverse_changes = []
    money_fields = (
        ("income_kopecks", "Доход"),
        ("balance_kopecks", "Месячный баланс"),
    )
    for field, label in money_fields:
        current = value(latest, field)
        prior = value(previous, field)
        if current is None or prior is None:
            continue
        try:
            delta = (Decimal(str(current)) - Decimal(str(prior))) / Decimal(100)
        except (ArithmeticError, TypeError, ValueError):
            continue
        if not delta.is_finite():
            continue
        if delta == 0:
            lines.append(f"{label}: без изменений.")
            continue
        direction = "увеличился" if delta > 0 else "уменьшился"
        lines.append(f"{label}: {direction} на {abs(delta):,.2f} ₽/мес.")
        if field == "balance_kopecks" and delta < 0:
            adverse_changes.append("месячный баланс")

    current_ratio = value(latest, "debt_ratio")
    prior_ratio = value(previous, "debt_ratio")
    if current_ratio is not None and prior_ratio is not None:
        try:
            delta_pp = (Decimal(str(current_ratio)) - Decimal(str(prior_ratio))) * 100
        except (ArithmeticError, TypeError, ValueError):
            delta_pp = None
        if delta_pp is not None and delta_pp.is_finite():
            if delta_pp == 0:
                lines.append("Долговая нагрузка: без изменений.")
            else:
                direction = "увеличилась" if delta_pp > 0 else "снизилась"
                lines.append(f"Долговая нагрузка {direction} на {abs(delta_pp):.1f} п.п.")
                if delta_pp > 0:
                    adverse_changes.append("долговая нагрузка")

    current_reserve = value(latest, "reserve_months")
    prior_reserve = value(previous, "reserve_months")
    if current_reserve is not None and prior_reserve is not None:
        try:
            delta_reserve = Decimal(str(current_reserve)) - Decimal(str(prior_reserve))
        except (ArithmeticError, TypeError, ValueError):
            delta_reserve = None
        if delta_reserve is not None and delta_reserve.is_finite():
            if delta_reserve == 0:
                lines.append("Финансовый резерв: без изменений.")
            else:
                direction = "увеличился" if delta_reserve > 0 else "сократился"
                lines.append(f"Финансовый резерв {direction} на {abs(delta_reserve):.1f} мес.")
                if delta_reserve < 0:
                    adverse_changes.append("финансовый резерв")

    current_risk = value(latest, "risk_level")
    prior_risk = value(previous, "risk_level")
    if current_risk and prior_risk and current_risk != prior_risk:
        lines.append(f"Уровень риска по диагностике изменился: {prior_risk} → {current_risk}.")
        risk_order = {"low": 0, "medium": 1, "high": 2}
        if current_risk in risk_order and prior_risk in risk_order and risk_order[current_risk] > risk_order[prior_risk]:
            adverse_changes.append("уровень риска")
    if adverse_changes:
        lines.append(
            "В неблагоприятную сторону изменились: " + ", ".join(adverse_changes) + ". "
            "Если введённые данные актуальны, пройди повторную диагностику через /start. "
            "Действующий план автоматически не меняется."
        )
    lines.append("Сравнение основано на ответах пользователя и само по себе не устанавливает причины изменений.")
    return lines


@router.message(Command("progress"))
async def show_progress(message: Message):
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            snapshot = uow.paid_followup.get_progress_snapshot(
                user_id=message.from_user.id,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
    except Exception as exc:
        logging.error(
            "Atomic paid progress read failed (exception_type=%s)", type(exc).__name__
        )
        await message.answer(
            "Не удалось безопасно проверить доступ и загрузить прогресс. "
            "Данные не изменены; попробуй позже."
        )
        return
    if snapshot is None:
        await message.answer(
            "Для просмотра прогресса нужны действующее согласие на обработку данных "
            "и активная платная подписка. Проверь /privacy, /accept_privacy и /plans."
        )
        return
    done, total = snapshot.done, snapshot.total
    snapshots = snapshot.financial_snapshots
    if not total and not snapshots:
        await message.answer("Прогресс появится после прохождения диагностики.")
        return
    lines = []
    if total:
        percent = round(done * 100 / total)
        lines.append(f"Выполнение плана: {done} из {total} задач ({percent}%).")
        lines.append(
            "Соблюдение сроков: "
            f"вовремя — {snapshot.completed_on_time}, "
            f"с опозданием — {snapshot.completed_late}; "
            f"просрочено открытых — {snapshot.open_overdue}."
        )
        repeated = snapshot.repeated_tasks
        if repeated:
            lines.append(
                "Есть задачи с повторными переносами срока. Проверь, не изменились ли "
                "обстоятельства и не слишком ли велик объём:"
            )
            for task_id, title, change_count in repeated:
                lines.append(
                    f"• {title} — переносов: {change_count}.\n"
                    f"ID: {task_id}."
                )
            lines.append(
                "Я не менял эти задачи автоматически. История: /task_history ID."
            )
        if snapshot.completed_late:
            lines.append(
                "Среднее опоздание среди завершённых с опозданием задач: "
                f"{snapshot.average_late_days} дн."
            )
    if snapshots:
        latest = snapshots[0]
        recorded_at, income, balance_kopecks, debt_ratio, reserve_months, risk_level = latest
        balance = Decimal(balance_kopecks) / Decimal(100)
        lines.append(
            f"Последняя проверка ({recorded_at[:10]}): "
            f"месячный баланс {balance:,.2f} ₽; уровень риска: {risk_level}."
        )
        if len(snapshots) > 1:
            previous = snapshots[1]
            def _snapshot_dict(item):
                return {
                    "recorded_at": item[0],
                    "income_kopecks": item[1],
                    "balance_kopecks": item[2],
                    "debt_ratio": item[3],
                    "reserve_months": item[4],
                    "risk_level": item[5],
                }
            lines.extend(
                _format_financial_snapshot_comparison(
                    _snapshot_dict(latest), _snapshot_dict(previous)
                )
            )
        else:
            lines.append("Для сравнения динамики пройди повторную диагностику позже.")
    lines.append("Подробный список шагов: /plan.")
    try:
        if not authorize_sensitive_data_delivery(message.from_user.id):
            return
    except Exception:
        log_exception_safely("Paid progress delivery authorization failed")
        return
    await message.answer("\n".join(lines))


@router.message(Command("reminders"))
async def reminders(message: Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2:
        setting = parts[1].strip().split(maxsplit=1)
        key = setting[0].lower() if setting else ""
        if key in {"interval", "time", "timezone"}:
            if len(setting) != 2 or not setting[1].strip():
                await message.answer(
                    "Укажи значение: /reminders interval 24, /reminders time 09:00 "
                    "или /reminders timezone Europe/Moscow."
                )
                return
            if not await _require_paid_followup(message, "Настройка расписания напоминаний"):
                return
            value = setting[1].strip()
            try:
                if key == "interval":
                    if not value.isdigit():
                        raise ValueError("interval")
                    interval_hours = int(value)
                    if interval_hours not in {24, 48, 72, 168}:
                        raise ValueError("interval")
                    updated = update_reminder_settings_uow(
                        message.from_user.id, interval_hours=interval_hours
                    )
                    if updated is None:
                        await message.answer(
                            "Не удалось подтвердить действующее согласие и платный доступ. Настройки не изменены."
                        )
                        return
                    result = f"Повторы: раз в {interval_hours} ч."
                elif key == "time":
                    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                        raise ValueError("time")
                    updated = update_reminder_settings_uow(
                        message.from_user.id, daily_time=value
                    )
                    if updated is None:
                        await message.answer(
                            "Не удалось подтвердить действующее согласие и платный доступ. Настройки не изменены."
                        )
                        return
                    result = f"Ежедневное время: {value}."
                else:
                    updated = update_reminder_settings_uow(
                        message.from_user.id, timezone_name=value
                    )
                    if updated is None:
                        await message.answer(
                            "Не удалось подтвердить действующее согласие и платный доступ. Настройки не изменены."
                        )
                        return
                    result = f"Часовой пояс: {value}."
            except ValueError:
                await message.answer(
                    "Проверь значение. Частота: 24, 48, 72 или 168 часов; "
                    "время: HH:MM (24-часовой формат); часовой пояс: название IANA, "
                    "например Europe/Moscow или Europe/Riga."
                )
                return
            except Exception as exc:
                logging.error(
                    "Reminder schedule update failed (exception_type=%s)",
                    type(exc).__name__,
                )
                await message.answer(
                    "Не удалось изменить расписание напоминаний. Настройки не изменены; попробуй позже."
                )
                return
            await message.answer(
                result + " Первые уведомления по задачам по-прежнему привязаны к срокам задач."
            )
            return

    if len(parts) != 2 or parts[1].strip().lower() not in {"on", "off", "вкл", "выкл"}:
        try:
            settings = get_reminder_settings_uow(message.from_user.id)
        except PermissionError:
            await message.answer(
                "Для просмотра настроек необходимо действующее согласие. Открой /privacy и при необходимости /accept_privacy."
            )
            return
        except Exception as exc:
            logging.error(
                "Reminder settings read failed (exception_type=%s)",
                type(exc).__name__,
            )
            await message.answer("Не удалось безопасно прочитать настройки напоминаний. Попробуй позже.")
            return
        await message.answer(
            "Напоминания: /reminders on или /reminders off. "
            "/reminders interval 24|48|72|168 — частота повторов в часах; "
            "/reminders time 09:00 — местное время ежедневного обзора; "
            "/reminders timezone Europe/Moscow — часовой пояс IANA. "
            f"Сейчас: каждые {settings['interval_hours']} ч, "
            f"{settings['daily_time']} ({settings['timezone_name']})."
        )
        return
    enabled = parts[1].strip().lower() in {"on", "вкл"}
    # Turning reminders off remains available after subscription expiry.
    if enabled and not await _require_paid_followup(message, "Напоминания"):
        return
    try:
        settings = update_reminder_settings_uow(
            message.from_user.id, enabled=enabled
        )
    except Exception as exc:
        logging.error(
            "Reminder toggle failed (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось изменить настройки напоминаний. Попробуй позже.")
        return
    if settings is None:
        await message.answer(
            "Не удалось подтвердить действующее согласие и платный доступ. Напоминания не включены."
        )
        return
    if not enabled:
        await message.answer("Напоминания выключены.")
        return
    await message.answer(
        f"Напоминания включены. Ежедневный обзор — {settings['daily_time']} "
        f"({settings['timezone_name']}), повторы — раз в {settings['interval_hours']} ч; "
        "первое уведомление по задаче придёт к её сроку."
    )

@router.message(Command("ai_consent"))
async def ai_consent(message: Message):
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            uow.ai_consent.set_ai_consent(
                user_id=message.from_user.id,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
    except PermissionError:
        await message.answer(
            "Сначала ознакомься с /privacy или отправь /accept_privacy, затем нажми кнопку согласия. "
            "Без этого согласия нельзя включить передачу данных внешнему ИИ."
        )
        return
    except Exception as exc:
        logging.error("AI consent update failed (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось сохранить согласие. Попробуй позже; ИИ не включён.")
        return
    await message.answer(
        "Согласие сохранено. При команде /ask в настроенный внешний ИИ-провайдер "
        "будут передаваться твой вопрос и обезличенные показатели бюджета "
        "(доход, расходы, баланс, долговая нагрузка, резерв и признаки риска). "
        "Telegram ID и имя не передаются. Переписка с ИИ в базе сервиса не хранится. "
        "Очевидные email, номера телефонов и длинные цифровые последовательности "
        "маскируются, но не отправляй ФИО, адреса, номера договоров и банковские "
        "реквизиты. Отозвать согласие можно командой /ai_revoke."
    )


@router.message(Command("ai_revoke"))
async def ai_revoke(message: Message):
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            uow.ai_consent.revoke_ai_consent(
                user_id=message.from_user.id, now=utc_now()
            )
    except Exception as exc:
        logging.error("AI consent revoke failed (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось подтвердить отзыв согласия. Попробуй ещё раз.")
        return
    await message.answer("Согласие на передачу данных ИИ отозвано. Новые запросы не будут отправляться.")


@router.message(Command("ask"))
async def ask_ai(message: Message):
    question = (message.text or "").partition(" ")[2].strip()
    if not question:
        await message.answer("Напиши вопрос после команды. Например: /ask Как увеличить резерв?")
        return

    privacy_consent = False
    ai_consent = False
    paid_snapshot = None
    profile = None
    try:
        # Read financial context only after privacy consent, AI consent and paid
        # entitlement have all been verified in this same USER_DATA transaction.
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            privacy_consent = uow.privacy_consent.authorize_sensitive_data_delivery(
                user_id=message.from_user.id,
                privacy_version=PRIVACY_NOTICE_VERSION,
            )
            ai_consent = uow.ai_consent.has_ai_consent(
                user_id=message.from_user.id
            )
            if privacy_consent and ai_consent:
                paid_snapshot = uow.paid_followup.get_progress_snapshot(
                    user_id=message.from_user.id,
                    privacy_version=PRIVACY_NOTICE_VERSION,
                    now=utc_now(),
                )
                if paid_snapshot is not None and paid_snapshot.plan in PLANS:
                    profile = uow.diagnostic_progress.get_completed_profile(
                        user_id=message.from_user.id,
                        privacy_version=PRIVACY_NOTICE_VERSION,
                    )
    except Exception as exc:
        logging.error(
            "AI context authorization/read failed (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Не удалось безопасно проверить доступ и загрузить финансовый контекст. "
            "ИИ-запрос не отправлен; попробуй позже."
        )
        return

    if not privacy_consent:
        await message.answer(
            "Для обработки финансовых данных сначала прочитай /privacy или отправь "
            "/accept_privacy, затем нажми кнопку согласия. Без согласия запрос "
            "не передаётся ИИ."
        )
        return
    if not ai_consent:
        await message.answer("Перед обращением к внешнему ИИ нужно согласие: /ai_consent.")
        return
    if paid_snapshot is None:
        await message.answer("ИИ-сопровождение доступно по платным тарифам. Посмотреть: /plans.")
        return
    plan = paid_snapshot.plan
    if plan not in PLANS:
        logging.error("AI assistant denied unknown subscription plan")
        await message.answer(
            "Не удалось подтвердить тариф подписки. ИИ-сопровождение временно недоступно; "
            "обратись в поддержку. Запрос не отправлен."
        )
        return
    if profile is None:
        await message.answer("Сначала пройди финансовую диагностику, чтобы ИИ видел актуальные показатели.")
        return

    limit = PLANS[plan]["quota"]
    try:
        global_ai_limit = int(os.getenv("AI_MONTHLY_GLOBAL_LIMIT", "0"))
    except ValueError:
        global_ai_limit = 0
    try:
        monthly_budget = float(os.getenv("AI_MONTHLY_BUDGET_RUB", "0"))
    except ValueError:
        monthly_budget = 0
    if global_ai_limit <= 0 or monthly_budget <= 0:
        await message.answer(
            "ИИ пока выключен: владелец не утвердил месячный бюджет и лимит запросов."
        )
        return
    if not ai_is_configured():
        await message.answer("ИИ-провайдер пока не подключён. Администратор завершает настройку.")
        return
    request_id = None
    reservation_period = utc_now().strftime("%Y-%m")
    try:
        result = diagnose(profile)
        summary = {
            "income_rub": round(profile.income_kopecks / 100, 2),
            "essential_expenses_rub": round(profile.essential_expenses_kopecks / 100, 2),
            "discretionary_expenses_rub": round(profile.discretionary_expenses_kopecks / 100, 2),
            "debt_payment_rub": round(profile.debt_payment_kopecks / 100, 2),
            "monthly_balance_rub": round(result.balance_kopecks / 100, 2),
            "debt_ratio": str(result.debt_ratio) if result.debt_ratio is not None else None,
            "reserve_months": str(result.reserve_months) if result.reserve_months is not None else None,
            "overdue": profile.has_overdue,
            "income_stability": profile.income_stability,
            "risk_level": result.level,
        }
        safe_question = _redact_question(question)[:800]
        reserve_kopecks = estimate_max_cost_kopecks(safe_question, summary)
        try:
            configured_global_limit = int(os.getenv("AI_MONTHLY_GLOBAL_LIMIT", "0"))
            configured_budget = Decimal(os.getenv("AI_MONTHLY_BUDGET_RUB", "0").strip())
            if not configured_budget.is_finite() or configured_budget <= 0:
                raise InvalidOperation
            budget_kopecks = int(
                (configured_budget * 100).to_integral_value(rounding=ROUND_FLOOR)
            )
        except (InvalidOperation, ValueError, OverflowError):
            configured_global_limit = 0
            budget_kopecks = 0
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            request_id = uow.ai_consent.reserve_ai_request(
                user_id=message.from_user.id,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
                user_limit=limit,
                global_limit=configured_global_limit,
                reserve_kopecks=reserve_kopecks,
                budget_kopecks=budget_kopecks,
                period=reservation_period,
            )
        if request_id is None:
            await message.answer(
                "Месячный бюджет ИИ или лимит запросов исчерпан либо недостаточен."
            )
            return
    except Exception as exc:
        logging.error("AI assistant preparation failed (exception_type=%s)", type(exc).__name__)
        await message.answer("Не удалось подготовить запрос к ИИ. Попробуй позже.")
        return

    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            dispatch_allowed = uow.ai_consent.authorize_ai_dispatch(
                user_id=message.from_user.id,
                request_id=request_id,
                privacy_version=PRIVACY_NOTICE_VERSION,
                now=utc_now(),
            )
        if not dispatch_allowed:
            if not fail_ai_request_by_id(request_id):
                logging.error("AI reservation release failed after dispatch denial")
            await message.answer(
                "Согласие на обработку или передачу данных ИИ изменилось. "
                "Запрос не отправлен; при необходимости проверь /ai_consent и /privacy."
            )
            return
        answer, input_tokens, output_tokens, cost_kopecks = await answer_financial_question(
            safe_question, summary
        )
    except Exception as exc:
        # A provider exception may be a timeout after the provider accepted the
        # request. Keep its reservation pending for manual reconciliation rather
        # than risking an undercount by releasing a potentially billable request.
        logging.error("AI assistant request failed (exception_type=%s)", type(exc).__name__)
        await message.answer(
            "ИИ не подтвердил завершение запроса. Зарезервированный лимит временно "
            "сохранён для сверки; повторять запрос сразу не нужно."
        )
        return

    try:
        # Once the provider succeeded, never release the reserve on a local
        # settlement failure: keep the conservative amount for reconciliation.
        if not settle_ai_request_by_id(
            request_id, input_tokens, output_tokens, cost_kopecks
        ):
            raise RuntimeError("AI request reservation was already finalized or missing")
    except Exception as exc:
        logging.error("AI usage settlement failed (exception_type=%s)", type(exc).__name__)
        await message.answer(
            "Ответ ИИ получен, но учёт расхода временно не завершён. "
            "Ответ не отправлен; данные учёта требуют сверки."
        )
        return
    try:
        with _user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(message.from_user.id)
            delivery_allowed = uow.ai_consent.authorize_ai_answer_delivery(
                user_id=message.from_user.id,
                request_id=request_id,
                privacy_version=PRIVACY_NOTICE_VERSION,
            )
        if not delivery_allowed:
            await message.answer(
                "Ответ ИИ получен и учтён, но согласие на обработку или передачу данных "
                "было отозвано. Ответ не отправлен."
            )
            return
    except Exception as exc:
        logging.error("AI answer delivery authorization failed (exception_type=%s)", type(exc).__name__)
        await message.answer(
            "Ответ ИИ получен и учтён, но не удалось подтвердить согласие перед отправкой. "
            "Ответ не отправлен; проверь /privacy и /ai_consent."
        )
        return
    await message.answer(answer)


async def _dispatch_one_reminder_v2(bot, transaction_manager, *, user_id, source_kind, source_id, owner_id):
    try:
        if not authorize_paid_followup_delivery(user_id):
            update_reminder_settings_uow(user_id, enabled=False)
            return
        claim = prepare_occurrence_claim(
            transaction_manager,
            user_id=user_id,
            source_kind=source_kind,
            source_id=source_id,
            privacy_version=PRIVACY_NOTICE_VERSION,
            now=utc_now(),
            owner_id=owner_id,
        )
        if claim is None:
            return
        snapshot = authorize_and_mark_running(
            transaction_manager,
            claim,
            privacy_version=PRIVACY_NOTICE_VERSION,
            now=utc_now(),
        )
        if snapshot is None:
            return

        if snapshot.source_kind is ReminderSourceKind.USER:
            message_text = (
                "Небольшая проверка финансового плана: открой /calendar, "
                "отметь выполненные шаги через /done и посмотри /progress. "
                "Отключить напоминания: /reminders off."
            )
        else:
            due_at = snapshot.due_at
            message_text = (
                "Напоминание о задаче финансового плана:\n"
                f"«{snapshot.title}»\n"
                f"Срок: {due_at:%d.%m.%Y}.\n"
                f"Отметить выполнение: /done {snapshot.source_id}\n"
                f"Перенести срок: /reschedule {snapshot.source_id} 7\n"
                "Отключить все напоминания: /reminders off."
            )

        try:
            await bot.send_message(user_id, message_text)
        except Exception as exc:
            try:
                finalize_reminder_unknown(
                    transaction_manager, claim, now=utc_now()
                )
            except Exception as finalize_exc:
                logging.error(
                    "Reminder UNKNOWN finalization failed (exception_type=%s)",
                    type(finalize_exc).__name__,
                )
            logging.error(
                "Reminder provider outcome is uncertain (exception_type=%s)",
                type(exc).__name__,
            )
            return

        try:
            advanced = finalize_reminder_success(
                transaction_manager, claim, now=utc_now()
            )
            if not advanced:
                logging.warning(
                    "Reminder sent, but source schedule changed before finalization"
                )
        except Exception as exc:
            # The Telegram call already returned successfully. A failed DB commit
            # is not permission to resend; recovery will inspect ExternalOperation.
            logging.error(
                "Reminder success finalization failed (exception_type=%s)",
                type(exc).__name__,
            )
    except Exception as exc:
        logging.error(
            "Reminder dispatch preparation failed (exception_type=%s)",
            type(exc).__name__,
        )


async def reminder_dispatch_worker(bot):
    """Opt-in v2 worker; all provider calls occur between committed UoWs."""
    owner_id = f"reminder-worker:{os.getpid()}"
    while True:
        try:
            try:
                cleanup_expired_expense_breakdowns()
            except Exception as exc:
                logging.error(
                    "Expired expense cleanup failed (exception_type=%s)",
                    type(exc).__name__,
                )
            transaction_manager = _user_data_transaction_manager()
            with transaction_manager.reminder_dispatch_unit_of_work() as uow:
                active_occurrences = uow.occurrences.list_due_occurrences(
                    now=utc_now(), limit=100,
                )
            for occurrence in active_occurrences:
                try:
                    recover_active_occurrence(
                        transaction_manager,
                        occurrence.occurrence_id,
                        privacy_version=PRIVACY_NOTICE_VERSION,
                        now=utc_now(),
                    )
                except Exception as exc:
                    logging.error(
                        "Reminder occurrence recovery failed (exception_type=%s)",
                        type(exc).__name__,
                    )
            for user_id in get_due_reminders():
                await _dispatch_one_reminder_v2(
                    bot, transaction_manager, user_id=user_id,
                    source_kind=ReminderSourceKind.USER, source_id=str(user_id),
                    owner_id=owner_id,
                )
            for reminder in get_due_task_reminder_candidates():
                user_id = int(reminder["user_id"])
                await _dispatch_one_reminder_v2(
                    bot, transaction_manager, user_id=user_id,
                    source_kind=ReminderSourceKind.TASK, source_id=str(reminder["task_id"]),
                    owner_id=owner_id,
                )
        except Exception as exc:
            logging.error(
                "Reminder v2 worker iteration failed (exception_type=%s)",
                type(exc).__name__,
            )
        await asyncio.sleep(60)


async def _legacy_reminder_worker(bot):
    """Existing worker retained until the v2 path passes rollout gates."""
    while True:
        try:
            try:
                cleanup_expired_expense_breakdowns()
            except Exception as exc:
                logging.error("Expired expense cleanup failed (exception_type=%s)", type(exc).__name__)
            for user_id in get_due_reminders():
                try:
                    # The UoW is authoritative for both current consent and paid access.
                    try:
                        if not authorize_paid_followup_delivery(user_id):
                            update_reminder_settings_uow(user_id, enabled=False)
                            continue
                    except Exception as exc:
                        logging.error(
                            "Reminder delivery authorization failed (exception_type=%s)",
                            type(exc).__name__,
                        )
                        continue
                    if not is_reminder_due(user_id):
                        continue
                    await bot.send_message(
                        user_id,
                        "Небольшая проверка финансового плана: открой /calendar, "
                        "отметь выполненные шаги через /done и посмотри /progress. "
                        "Отключить напоминания: /reminders off.",
                    )
                    advance_reminder(user_id)
                except Exception as exc:
                    logging.error(
                        "Reminder delivery failed (exception_type=%s)",
                        type(exc).__name__,
                    )
                    # Avoid tight retry loops for blocked or unreachable chats.
                    advance_reminder(user_id)
            for reminder in get_due_task_reminder_candidates():
                user_id = int(reminder["user_id"])
                task_id = reminder["task_id"]
                delivery_attempted = False
                try:
                    try:
                        if not authorize_paid_followup_delivery(user_id):
                            update_reminder_settings_uow(user_id, enabled=False)
                            continue
                        snapshot = get_task_reminder_delivery_snapshot(user_id, task_id)
                    except Exception as exc:
                        logging.error(
                            "Task reminder snapshot authorization failed (exception_type=%s)",
                            type(exc).__name__,
                        )
                        continue
                    if snapshot is None:
                        continue
                    due_at = datetime.fromisoformat(snapshot.due_at)
                    delivery_attempted = True
                    await bot.send_message(
                        user_id,
                        "Напоминание о задаче финансового плана:\n"
                        f"«{snapshot.title}»\n"
                        f"Срок: {due_at:%d.%m.%Y}.\n"
                        f"Отметить выполнение: /done {task_id}\n"
                        f"Перенести срок: /reschedule {task_id} 7\n"
                        "Отключить все напоминания: /reminders off.",
                    )
                    advance_task_reminder(user_id, task_id)
                except Exception as exc:
                    logging.error(
                        "Task reminder delivery failed (exception_type=%s)",
                        type(exc).__name__,
                    )
                    # Retry eligibility/storage failures on the next poll; after a
                    # Telegram send attempt, back off for 24 hours to avoid duplicates.
                    if delivery_attempted:
                        advance_task_reminder(user_id, task_id)
        except Exception as exc:
            logging.error(
                "Reminder worker iteration failed (exception_type=%s)",
                type(exc).__name__,
            )
        await asyncio.sleep(60)


async def reminder_worker(bot):
    """Select the reminder worker explicitly; v2 remains disabled by default."""
    if os.getenv("REMINDER_DISPATCH_V2_ENABLED", "").strip().casefold() == "true":
        await reminder_dispatch_worker(bot)
        return
    await _legacy_reminder_worker(bot)


@router.message(Command("payment_renewal_recover"))
async def admin_prepare_payment_renewal_recovery(message: Message):
    """First step: prepare a review of one exact, confirmed recurring renewal."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip():
        await message.answer("Формат: /payment_renewal_recover TELEGRAM_CHARGE_ID")
        return
    charge_id = parts[1].strip()
    try:
        candidate = prepare_payment_renewal_recovery_confirmation(
            charge_id, message.from_user.id
        )
    except Exception as exc:
        logging.error(
            "Could not prepare Telegram renewal recovery (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось проверить продление. Доступ не изменён.")
        return
    if candidate is None:
        await message.answer(
            "Продление не прошло строгую сверку. Нужна ручная проверка; доступ не изменён."
        )
        return
    expiry = candidate["expires_at"]
    await message.answer(
        "НАЙДЕНО ПОДТВЕРЖДЁННОЕ ПРОДЛЕНИЕ ДЛЯ РУЧНОЙ СВЕРКИ\n"
        f"Charge ID: {charge_id}\n"
        f"Пользователь: {candidate['user_id']}\n"
        f"Тариф: {candidate['intent_plan']} · сумма: {candidate['amount']} XTR\n"
        f"Новый срок из Telegram: {expiry}\n\n"
        "Перед вторым шагом проверь исходный charge ID, владельца, сумму, срок "
        "и фактическое автопродление непосредственно в Telegram. "
        "Текущий доступ пока не изменён.\n"
        f"/confirm_payment_renewal_recover {charge_id} enabled|disabled"
    )


@router.message(Command("confirm_payment_renewal_recover"))
async def admin_confirm_payment_renewal_recovery(message: Message):
    """Second step: apply one verified renewal without changing the original chain ID."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or parts[2].lower() not in {"enabled", "disabled"}:
        await message.answer(
            "Формат: /confirm_payment_renewal_recover TELEGRAM_CHARGE_ID enabled|disabled\n"
            "Укажи фактическое состояние автопродления после проверки в Telegram."
        )
        return
    charge_id = parts[1].strip()
    admin_id = message.from_user.id
    auto_renew = parts[2].lower() == "enabled"
    try:
        bot_identity = str(message.bot.id)
        claimed = claim_payment_recovery_confirmation(
            charge_id, admin_id, auto_renew, bot_identity=bot_identity
        )
    except Exception as exc:
        logging.error(
            "Could not claim Telegram renewal recovery (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer("Не удалось проверить подтверждение. Доступ не изменён.")
        return
    if not claimed:
        failure_message = (
            "Подтверждение отсутствует, истекло, уже использовано или принадлежит другому администратору."
        )
        if auto_renew:
            failure_message += (
                " Автопродление нельзя включить без отдельного подтверждённого согласия пользователя."
            )
        await message.answer(failure_message)
        return
    try:
        recovered = recover_confirmed_renewal_payment(
            charge_id, admin_id, bot_identity=bot_identity
        )
    except Exception as exc:
        logging.error(
            "Telegram renewal recovery failed (exception_type=%s)",
            type(exc).__name__,
        )
        try:
            release_payment_recovery_confirmation(charge_id, admin_id)
        except Exception:
            log_exception_safely("Could not release failed Telegram renewal recovery")
        await message.answer(
            "Продление не восстановлено: доступ не изменён. Проверь журнал платежей; "
            "при противоречии данных требуется ручная сверка."
        )
        return
    if not recovered:
        await message.answer("Продление не восстановлено. Доступ не изменён.")
        return
    await message.answer(
        "Продление подтверждено и применено. Срок доступа установлен ровно по "
        "subscription_expiration_date из Telegram. Исходный charge ID подписки сохранён; "
        "повторное списание или запрос к Telegram API не выполнялись."
    )


@router.message(Command("reconcile_chain_cancel"))
async def admin_reconcile_chain_cancellation(message: Message):
    """Reject manual assertions; only the durable canceled-update verifier may reconcile."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    await message.answer(
        "Ручное подтверждение статуса командой больше не принимается: оно не является "
        "проверяемым доказательством Telegram. Никакие записи не изменены. "
        "Подтверждённое событие Telegram со state=canceled будет обработано отдельным "
        "верификатором автоматически. До получения такого доказательства повторная отмена "
        "для операции UNKNOWN заблокирована."
    )


@router.message(Command("payment_event_reconcile"))
async def admin_reconcile_payment_event(message: Message):
    """Mark a stale inbox processed only after exact existing entitlement verification."""
    admin_raw = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not admin_raw or not admin_raw.isdigit() or message.from_user.id != int(admin_raw):
        await message.answer("Команда доступна только администратору.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip():
        await message.answer("Формат: /payment_event_reconcile TELEGRAM_CHARGE_ID")
        return
    charge_id = parts[1].strip()
    try:
        outcome = reconcile_telegram_payment_event_as_processed(
            charge_id=charge_id,
        )
    except Exception as exc:
        logging.error(
            "Could not reconcile Telegram payment event (exception_type=%s)",
            type(exc).__name__,
        )
        await message.answer(
            "Результат не подтверждён. Проверь /payment_events; не повторяй сверку, "
            "пока не убедишься в текущем статусе события."
        )
        return

    if outcome is PaymentEventReconciliationStatus.PROCESSED:
        await message.answer(
            "Событие обработано: найден точный оплаченный платёж и действующая подписка "
            "с совпадающими сроками и цепочкой. Новый доступ не выдавался."
        )
    elif outcome is PaymentEventReconciliationStatus.ALREADY_PROCESSED:
        await message.answer("Событие уже обработано. Повторных изменений не было.")
    elif outcome is PaymentEventReconciliationStatus.NOT_FOUND:
        await message.answer("Платёжное событие не найдено. Никакие записи не изменены.")
    elif outcome is PaymentEventReconciliationStatus.NOT_RECONCILABLE:
        await message.answer(
            "Недостаточно доказательств существующего оплаченного доступа. "
            "Событие оставлено без изменений; используй /payment_event_review."
        )
    elif outcome is PaymentEventReconciliationStatus.CONFLICT:
        await message.answer(
            "Обнаружено противоречие в платёжных записях. Ничего не изменено; "
            "проверь /payment_events и передай событие на ручную проверку."
        )
    elif outcome is PaymentEventReconciliationStatus.FENCE_BLOCKED:
        await message.answer(
            "Операция заблокирована защитой учётной записи. Ничего не изменено; "
            "сначала нужно разобраться с ограничением доступа."
        )
    else:
        await message.answer(
            "Неизвестный результат сверки. Ничего дополнительно не предпринимай; "
            "проверь /payment_events."
        )