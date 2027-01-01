import asyncio
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace

import commercial
import bot as bot_module
import pytest
import sys

import payment_refund_service as refund_service
import subscription_cancellation_service as cancellation_service

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey


def _install_paid_followup_uow(monkeypatch, **methods):
    calls = []

    def record_method(name, callback):
        def wrapped(**kwargs):
            calls.append((name, kwargs))
            return callback(**kwargs)
        return wrapped

    paid_followup = SimpleNamespace(**{
        name: record_method(name, callback)
        for name, callback in methods.items()
    })
    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(
            lock_authorization_fence=lambda user_id: None,
        ),
        paid_followup=paid_followup,
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda *_: True)
    return calls


def _install_paid_task_completion(monkeypatch, result):
    calls = []

    def complete_task_and_rebalance(**kwargs):
        calls.append(kwargs)
        return result

    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(
            lock_authorization_fence=lambda user_id: None,
        ),
        paid_followup=SimpleNamespace(
            complete_task_and_rebalance=complete_task_and_rebalance,
        ),
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda *_: True)
    return calls


def _install_paid_progress_snapshot(monkeypatch, snapshot):
    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(
            lock_authorization_fence=lambda user_id: None,
        ),
        paid_followup=SimpleNamespace(
            get_progress_snapshot=lambda **kwargs: snapshot,
        ),
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda *_: True)

class FakeBot:
    def __init__(self, *, cancellation_result=True, refund_result=True, transactions=None):
        self.id = 9000
        self.cancellation_result = cancellation_result
        self.refund_result = refund_result
        self.transactions = transactions or []
        self.cancellations = []
        self.refunds = []
        self.notifications = []

    async def edit_user_star_subscription(self, **kwargs):
        self.cancellations.append(kwargs)
        return self.cancellation_result

    async def refund_star_payment(self, **kwargs):
        self.refunds.append(kwargs)
        return self.refund_result

    async def get_star_transactions(self, **kwargs):
        offset = kwargs.get("offset") or 0
        limit = kwargs.get("limit") or 100
        return SimpleNamespace(transactions=self.transactions[offset:offset + limit])

    async def send_message(self, *args, **kwargs):
        self.notifications.append((args, kwargs))


class FakePreCheckoutQuery:
    def __init__(self, *, user_id=9001, payload="checkout-payload", query_id="query-1"):
        self.from_user = SimpleNamespace(id=user_id)
        self.invoice_payload = payload
        self.id = query_id
        self.currency = "XTR"
        self.total_amount = 300
        self.answers = []

    async def answer(self, **kwargs):
        self.answers.append(kwargs)


class FakeMessage:
    def __init__(self, text, bot, user_id=9001):
        self.text = text
        self.bot = bot
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(id=user_id)
        self.message_id = 1
        self.answers = []
        self.answer_kwargs = []

    async def answer(self, text, **kwargs):
        self.answers.append(text)
        self.answer_kwargs.append(kwargs)


def _payment(*, charge_id, last_charge, original_charge, auto_renew=True):
    return {
        "charge_id": charge_id,
        "user_id": 777,
        "plan": "helper",
        "status": "paid",
        "subscription_status": "active",
        "last_payment_charge_id": last_charge,
        "telegram_charge_id": original_charge,
        "auto_renew": int(auto_renew),
    }


def _stub_refund_service(
    monkeypatch, *, status=refund_service.RefundResultStatus.SUCCEEDED,
    reconcile_status=refund_service.RefundResultStatus.SUCCEEDED,
    call_provider=True,
):
    calls = {"execute": [], "reconcile": [], "provider": []}

    async def execute(request, *, telegram_call):
        calls["execute"].append(request)
        if call_provider:
            calls["provider"].append(
                await telegram_call(request.user_id, request.charge_id)
            )
        return refund_service.RefundResult(status)

    def reconcile(request, **evidence):
        calls["reconcile"].append((request, evidence))
        return refund_service.RefundResult(reconcile_status)

    fake = SimpleNamespace(
        RefundRequest=refund_service.RefundRequest,
        RefundResultStatus=refund_service.RefundResultStatus,
        execute_payment_refund=execute,
        reconcile_confirmed_payment_refund=reconcile,
    )
    monkeypatch.setitem(sys.modules, "payment_refund_service", fake)
    return calls


def _stub_cancellation_service(
    monkeypatch, *, status=cancellation_service.CancellationResultStatus.SUCCEEDED,
):
    calls = []

    async def execute(request, *, telegram_call):
        calls.append(request)
        provider_result = await telegram_call(request.user_id, request.initial_charge_id)
        return SimpleNamespace(status=status if provider_result else cancellation_service.CancellationResultStatus.UNKNOWN)

    fake = SimpleNamespace(
        CancellationActorKind=cancellation_service.CancellationActorKind,
        CancellationRequest=cancellation_service.CancellationRequest,
        CancellationResultStatus=cancellation_service.CancellationResultStatus,
        execute_subscription_cancellation=execute,
    )
    monkeypatch.setitem(sys.modules, "subscription_cancellation_service", fake)
    return calls


def test_refunding_original_subscription_charge_disables_renewal_but_keeps_newer_period(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="renewal-charge",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    cancellations = _stub_cancellation_service(monkeypatch)
    refunds = _stub_refund_service(monkeypatch)

    bot = FakeBot()
    message = FakeMessage("/refund 777 initial-charge", bot)
    asyncio.run(commercial.admin_refund(message))

    assert len(cancellations) == 1
    assert cancellations[0].initial_charge_id == "initial-charge"
    assert refunds["execute"][0].charge_id == "initial-charge"
    assert bot.cancellations == [{
        "user_id": 777,
        "telegram_payment_charge_id": "initial-charge",
        "is_canceled": True,
    }]
    assert bot.refunds == [{
        "user_id": 777,
        "telegram_payment_charge_id": "initial-charge",
    }]
    assert any("Возврат подтверждён" in answer for answer in message.answers)

def test_refunding_unlinked_old_charge_does_not_cancel_current_subscription(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="older-renewal",
        last_charge="latest-renewal",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    cancellations = _stub_cancellation_service(monkeypatch)
    refunds = _stub_refund_service(monkeypatch)

    bot = FakeBot()
    message = FakeMessage("/refund 777 older-renewal", bot)
    asyncio.run(commercial.admin_refund(message))

    assert cancellations == []
    assert refunds["execute"][0].charge_id == "older-renewal"
    assert bot.cancellations == []
    assert bot.refunds == [{
        "user_id": 777,
        "telegram_payment_charge_id": "older-renewal",
    }]

def test_refund_stops_if_telegram_cannot_disable_auto_renewal(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="initial-charge",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    cancellations = _stub_cancellation_service(
        monkeypatch, status=cancellation_service.CancellationResultStatus.UNKNOWN
    )
    refunds = _stub_refund_service(monkeypatch)

    bot = FakeBot()
    message = FakeMessage("/refund 777 initial-charge", bot)
    asyncio.run(commercial.admin_refund(message))

    assert len(cancellations) == 1
    assert refunds["execute"] == []
    assert bot.refunds == []
    assert any("Отмена автопродления" in answer for answer in message.answers)

def test_refund_retry_reconciles_telegram_history_without_second_refund(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="initial-charge",
        original_charge="initial-charge",
        auto_renew=False,
    )
    payment["status"] = "refund_pending"
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    refunds = _stub_refund_service(
        monkeypatch, status=refund_service.RefundResultStatus.UNKNOWN,
        call_provider=False,
    )
    transaction = SimpleNamespace(
        id="initial-charge",
        receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=777)),
    )
    bot = FakeBot(transactions=[transaction])
    message = FakeMessage("/refund 777 initial-charge", bot)

    asyncio.run(commercial.admin_refund(message))

    assert bot.refunds == []
    assert refunds["execute"][0].charge_id == "initial-charge"
    assert len(refunds["reconcile"]) == 1
    assert refunds["reconcile"][0][1] == {
        "transaction_id": "initial-charge",
        "receiver_user_id": 777,
        "pages_fetched": 1,
        "query_complete": True,
    }
    assert any("Возврат подтверждён" in answer for answer in message.answers)

@pytest.mark.parametrize(
    "initial_status",
    [
        refund_service.RefundResultStatus.NEEDS_REVIEW,
        refund_service.RefundResultStatus.IN_PROGRESS,
    ],
)
def test_admin_refund_reconciles_nonterminal_operation_from_exact_telegram_history(
    monkeypatch, initial_status,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="initial-charge",
        original_charge="initial-charge",
        auto_renew=False,
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    refunds = _stub_refund_service(
        monkeypatch,
        status=initial_status,
        reconcile_status=refund_service.RefundResultStatus.SUCCEEDED,
        call_provider=False,
    )
    transaction = SimpleNamespace(
        id="initial-charge",
        receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=777)),
    )
    bot = FakeBot(transactions=[transaction])
    message = FakeMessage("/refund 777 initial-charge", bot)

    asyncio.run(commercial.admin_refund(message))

    assert bot.refunds == []
    assert refunds["execute"][0].charge_id == "initial-charge"
    assert len(refunds["reconcile"]) == 1
    assert refunds["reconcile"][0][1] == {
        "transaction_id": "initial-charge",
        "receiver_user_id": 777,
        "pages_fetched": 1,
        "query_complete": True,
    }
    assert any("Возврат подтверждён" in answer for answer in message.answers)


def test_uncertain_refund_without_positive_history_is_never_retried(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="initial-charge",
        original_charge="initial-charge",
        auto_renew=False,
    )
    payment["status"] = "refund_pending"
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    refunds = _stub_refund_service(
        monkeypatch, status=refund_service.RefundResultStatus.UNKNOWN,
        call_provider=False,
    )
    bot = FakeBot(transactions=[])
    message = FakeMessage("/refund 777 initial-charge", bot)

    asyncio.run(commercial.admin_refund(message))
    asyncio.run(commercial.admin_refund(message))

    assert len(refunds["execute"]) == 2
    assert refunds["provider"] == []
    assert refunds["reconcile"] == []
    assert bot.refunds == []
    assert all("Повторный запрос" in answer or "не отправлялся" in answer for answer in message.answers)

def test_cancel_subscription_works_after_access_expired(monkeypatch):
    from subscription_cancellation_service import (
        CancellationActorKind,
        CancellationResult,
        CancellationResultStatus,
    )
    import subscription_cancellation_service as cancellation_service

    expired = {
        "plan": "helper",
        "expires_at": "2026-01-01T00:00:00+00:00",
        "telegram_charge_id": "original-charge",
        "auto_renew": 1,
    }
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda _: expired)
    calls = []

    async def execute(request, *, telegram_call):
        calls.append(request)
        assert await telegram_call(request.user_id, request.initial_charge_id) is True
        return CancellationResult(
            CancellationResultStatus.SUCCEEDED,
            expires_at="2026-01-01T00:00:00+00:00",
        )

    monkeypatch.setattr(
        cancellation_service, "execute_subscription_cancellation", execute
    )
    bot = FakeBot()
    message = FakeMessage("/cancel_subscription", bot, user_id=9001)

    asyncio.run(commercial.cancel_subscription(message))

    assert len(calls) == 1
    assert calls[0].user_id == 9001
    assert calls[0].initial_charge_id == "original-charge"
    assert calls[0].actor_id == 9001
    assert calls[0].actor_kind is CancellationActorKind.USER
    assert bot.cancellations == [{
        "user_id": 9001,
        "telegram_payment_charge_id": "original-charge",
        "is_canceled": True,
    }]
    assert any("Автопродление отключено" in answer for answer in message.answers)


def test_buy_is_blocked_if_expired_subscription_still_auto_renews(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    monkeypatch.setattr(
        commercial,
        "get_subscription_for_cancellation",
        lambda _: {
            "plan": "helper",
            "expires_at": "2026-01-01T00:00:00+00:00",
            "auto_renew": 1,
        },
    )
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    bot = FakeBot()
    message = FakeMessage("/buy_premium", bot, user_id=9001)

    asyncio.run(commercial._buy(message, "premium"))

    assert any("автопродление ещё включено" in answer for answer in message.answers)
    assert not hasattr(bot, "create_invoice_link")


def test_unrecorded_paid_stars_invoice_is_detected(monkeypatch):
    transaction = SimpleNamespace(
        id="orphan-charge",
        amount=300,
        source=SimpleNamespace(
            type="user",
            transaction_type="invoice_payment",
            user=SimpleNamespace(id=777),
            invoice_payload="orphan-payload",
        ),
    )
    monkeypatch.setattr(
        commercial,
        "get_payment_intent",
        lambda payload: {
            "user_id": 777,
            "currency": "XTR",
            "plan": "helper",
            "amount": 300,
            "status": "expired",
        },
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda charge: None)
    bot = FakeBot(transactions=[transaction])

    assert asyncio.run(commercial._has_unrecorded_paid_invoice(bot, 777))


def test_unrecorded_paid_stars_invoice_is_found_after_first_history_page(monkeypatch):
    noise = [
        SimpleNamespace(
            id=f"noise-{index}",
            amount=1,
            source=SimpleNamespace(
                type="user",
                transaction_type="other",
                user=SimpleNamespace(id=777),
                invoice_payload="unrelated",
            ),
        )
        for index in range(100)
    ]
    orphan = SimpleNamespace(
        id="orphan-on-page-two",
        amount=300,
        date=1797897600,
        source=SimpleNamespace(
            type="user",
            transaction_type="invoice_payment",
            user=SimpleNamespace(id=777),
            invoice_payload="orphan-payload",
        ),
    )
    monkeypatch.setattr(
        commercial,
        "get_payment_intent",
        lambda payload: {
            "user_id": 777,
            "currency": "XTR",
            "amount": 300,
            "plan": "helper",
            "status": "expired",
        },
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda *_: None)
    bot = FakeBot(transactions=noise + [orphan])

    candidates, complete = asyncio.run(commercial._scan_unrecorded_paid_invoices(bot))

    assert complete is True
    assert [item["charge_id"] for item in candidates] == ["orphan-on-page-two"]


def test_unrecorded_paid_stars_scan_reports_incomplete_at_page_limit():
    bot = FakeBot(transactions=[
        SimpleNamespace(id=f"tx-{index}", amount=1, source=None)
        for index in range(100)
    ])

    candidates, complete = asyncio.run(
        commercial._scan_unrecorded_paid_invoices(bot, max_pages=1)
    )

    assert candidates == []
    assert complete is False


def test_admin_payment_reconcile_reports_orphan_without_activating(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")

    async def scan_history(_bot):
        return ([{
            "charge_id": "admin-orphan-charge",
            "user_id": 777,
            "plan": "helper",
            "amount": 300,
            "date": datetime(2026, 12, 21, tzinfo=timezone.utc),
            "payload": "admin-orphan-payload",
        }], True)

    monkeypatch.setattr(commercial, "_scan_unrecorded_paid_invoices", scan_history)
    message = FakeMessage("/payment_reconcile", FakeBot(), user_id=9001)

    asyncio.run(commercial.admin_payment_reconcile(message))

    assert any("admin-orphan-charge" in answer for answer in message.answers)
    assert any("Автоматическая активация не выполнялась" in answer for answer in message.answers)

def test_successful_payment_activation_conflict_is_saved_for_review(monkeypatch):
    recorded = []
    settlements = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: recorded.append(kwargs) or True,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: settlements.append(kwargs) or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.REVIEW_REQUIRED,
            plan=None,
        ),
    )
    payment = SimpleNamespace(
        invoice_payload="confirmed-conflict-payload",
        telegram_payment_charge_id="confirmed-conflict-charge",
        currency="XTR",
        total_amount=300,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert len(recorded) == 1
    assert recorded[0]["charge_id"] == "confirmed-conflict-charge"
    assert recorded[0]["is_first_recurring"] is True
    assert settlements == [{"charge_id": "confirmed-conflict-charge", "user_id": 9001}]
    assert "для ручной сверки" in message.answers[-1].lower()
    assert "не оплачивай повторно" in message.answers[-1].lower()


def test_payment_review_queue_is_admin_only_and_read_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [{
        "charge_id": "review-charge-1",
        "user_id": 777,
        "is_first_recurring": 1,
        "amount": 500,
        "currency": "XTR",
        "expires_at": "2027-01-21T00:00:00+00:00",
        "reason": "Admin payment event review; actor_ref=hmac-sha256:v1:actor-secret-digest; request_ref=hmac-sha256:v1:request-secret-digest",
    }]
    calls = []
    monkeypatch.setattr(
        commercial, "list_confirmed_payment_reviews",
        lambda **kwargs: calls.append(kwargs) or rows,
    )
    bot = FakeBot()
    admin = FakeMessage("/payment_review", bot, user_id=9001)
    asyncio.run(commercial.admin_payment_review(admin))
    assert calls == [{"limit": 100}]
    assert any("review-charge-1" in answer for answer in admin.answers)
    assert any("Команда только читает очередь" in answer for answer in admin.answers)
    response = "\n".join(admin.answers)
    assert "actor-secret-digest" not in response
    assert "request-secret-digest" not in response
    assert "Платёж направлен на ручную проверку" in response

    denied = FakeMessage("/payment_review", bot, user_id=9002)
    asyncio.run(commercial.admin_payment_review(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == [{"limit": 100}]


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("Authorization fence blocks automatic entitlement activation", "Защита учётной записи блокирует автоматическую выдачу доступа"),
        ("Telegram payment event or invoice intent did not match", "Не удалось однозначно связать платёж с заказом"),
        ("unrecognized legacy reason with private data", "Требуется ручная проверка"),
        ("x" * 501, "Требуется ручная проверка"),
        (None, "Требуется ручная проверка"),
    ],
)
def test_payment_review_reason_uses_safe_operator_label(reason, expected):
    assert commercial._payment_review_reason_label(reason) == expected

def test_successful_payment_persists_event_before_fenced_settlement(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append(("inbox", kwargs)) or True,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append(("settle", kwargs)) or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ACTIVATED,
            plan="helper",
        ),
    )
    payment = SimpleNamespace(
        invoice_payload="durable-payload",
        telegram_payment_charge_id="durable-charge",
        currency="XTR",
        total_amount=300,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert [item[0] for item in calls] == ["inbox", "settle"]
    assert calls[0][1]["charge_id"] == "durable-charge"
    assert calls[1][1] == {"charge_id": "durable-charge", "user_id": 9001}
    assert "активен до" in message.answers[-1]


def test_successful_payment_keeps_durable_event_when_settlement_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append(("inbox", kwargs)) or True,
    )

    def fail_settlement(**kwargs):
        calls.append(("settle", kwargs))
        raise RuntimeError("database temporarily unavailable")

    monkeypatch.setattr(commercial, "settle_telegram_payment_event", fail_settlement)
    payment = SimpleNamespace(
        invoice_payload="pending-payload",
        telegram_payment_charge_id="pending-charge",
        currency="XTR",
        total_amount=300,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert [item[0] for item in calls] == ["inbox", "settle"]
    assert calls[0][1]["charge_id"] == "pending-charge"
    assert "событие сохранено" in message.answers[-1].lower()
    assert "не оплачивай повторно" in message.answers[-1].lower()


def test_duplicate_payment_already_in_review_is_not_activated(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append(("inbox", kwargs)) or False,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append(("settle", kwargs)) or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.REVIEW_REQUIRED,
            plan=None,
        ),
    )
    payment = SimpleNamespace(
        invoice_payload="review-duplicate-payload",
        telegram_payment_charge_id="review-duplicate-charge",
        currency="XTR",
        total_amount=300,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert [item[0] for item in calls] == ["inbox", "settle"]
    assert "для ручной сверки" in message.answers[-1].lower()
    assert "не оплачивай повторно" in message.answers[-1].lower()


def test_duplicate_processed_payment_is_reported_as_processed(monkeypatch):
    calls = []
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: None)
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append(("inbox", kwargs)) or False,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append(("settle", kwargs)) or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ALREADY_PROCESSED,
            plan=None,
        ),
    )
    payment = SimpleNamespace(
        invoice_payload="processed-duplicate-payload",
        telegram_payment_charge_id="processed-duplicate-charge",
        currency="XTR",
        total_amount=300,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert [item[0] for item in calls] == ["inbox", "settle"]
    assert "уже обработан" in message.answers[-1].lower()



def test_premium_payment_plan_creation_uses_charge_id_as_idempotency_key(monkeypatch):
    charge_id = "premium-first-charge"
    monkeypatch.setattr(commercial, "record_durable_telegram_payment_event", lambda **_: True)
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **_: SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ACTIVATED,
            plan="premium",
        ),
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: {
        "user_id": 9001, "plan": "premium", "status": "paid",
    })
    monkeypatch.setattr(commercial, "get_subscription", lambda _: {
        "last_payment_charge_id": charge_id,
    })
    plan_attempts = []
    monkeypatch.setattr(
        commercial,
        "_ensure_premium_plan_for_payment",
        lambda user_id, payment_charge_id: plan_attempts.append((user_id, payment_charge_id)),
    )
    payment = SimpleNamespace(
        invoice_payload="premium-first-payload",
        telegram_payment_charge_id=charge_id,
        currency="XTR",
        total_amount=500,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert plan_attempts == [(9001, charge_id)]


def test_duplicate_processed_premium_payment_retries_missing_plan_creation(monkeypatch):
    charge_id = "premium-duplicate-charge"
    monkeypatch.setattr(commercial, "record_durable_telegram_payment_event", lambda **_: False)
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **_: SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ALREADY_PROCESSED,
            plan=None,
        ),
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: {
        "user_id": 9001, "plan": "premium", "status": "paid",
    })
    monkeypatch.setattr(commercial, "get_subscription", lambda _: {
        "last_payment_charge_id": charge_id,
    })
    plan_attempts = []
    monkeypatch.setattr(
        commercial,
        "_ensure_premium_plan_for_payment",
        lambda user_id, payment_charge_id: plan_attempts.append((user_id, payment_charge_id)),
    )
    payment = SimpleNamespace(
        invoice_payload="premium-duplicate-payload",
        telegram_payment_charge_id=charge_id,
        currency="XTR",
        total_amount=500,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert plan_attempts == [(9001, charge_id)]
    assert "уже обработан" in message.answers[-1].lower()


def test_duplicate_old_premium_payment_does_not_replace_newer_plan(monkeypatch):
    old_charge_id = "premium-old-charge"
    monkeypatch.setattr(commercial, "record_durable_telegram_payment_event", lambda **_: False)
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **_: SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ALREADY_PROCESSED,
            plan=None,
        ),
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: {
        "user_id": 9001, "plan": "premium", "status": "paid",
    })
    monkeypatch.setattr(commercial, "get_subscription", lambda _: {
        "last_payment_charge_id": "premium-newer-charge",
    })
    plan_attempts = []
    monkeypatch.setattr(
        commercial,
        "_ensure_premium_plan_for_payment",
        lambda user_id, payment_charge_id: plan_attempts.append((user_id, payment_charge_id)),
    )
    payment = SimpleNamespace(
        invoice_payload="premium-old-payload",
        telegram_payment_charge_id=old_charge_id,
        currency="XTR",
        total_amount=500,
        is_recurring=True,
        is_first_recurring=True,
        subscription_expiration_date=1800000000,
    )
    message = FakeMessage("payment", FakeBot(), user_id=9001)
    message.successful_payment = payment

    asyncio.run(commercial.successful_payment(message))

    assert plan_attempts == []

def test_payment_recovery_pending_command_is_admin_only_and_read_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [{
        "charge_id": "pending-recovery-charge",
        "user_id": 777,
        "admin_id": 9001,
        "auto_renew": None,
        "created_at": "2026-12-22T09:00:00+00:00",
        "status": "processing",
    }]
    calls = []
    monkeypatch.setattr(
        commercial, "list_payment_recovery_confirmations",
        lambda **kwargs: calls.append(kwargs) or rows,
    )
    bot = FakeBot()
    denied = FakeMessage("/payment_recovery_pending", bot, user_id=9002)
    asyncio.run(commercial.admin_payment_recovery_pending(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    admin = FakeMessage("/payment_recovery_pending", bot, user_id=9001)
    asyncio.run(commercial.admin_payment_recovery_pending(admin))
    assert calls == [{"limit": 100}]
    assert "pending-recovery-charge" in admin.answers[0]
    assert "Только чтение" in admin.answers[0]
    assert bot.cancellations == [] and bot.refunds == []


def test_payment_recovery_pending_command_bounds_telegram_output(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [
        {
            "charge_id": f"charge-{index}-" + ("x" * 300),
            "user_id": 777 + index,
            "admin_id": 9001,
            "auto_renew": None,
            "created_at": "2026-12-22T09:00:00+00:00",
            "status": "processing",
        }
        for index in range(20)
    ]
    monkeypatch.setattr(
        commercial, "list_payment_recovery_confirmations",
        lambda **kwargs: rows,
    )
    message = FakeMessage("/payment_recovery_pending", FakeBot(), user_id=9001)

    asyncio.run(commercial.admin_payment_recovery_pending(message))

    assert len(message.answers) == 1
    assert len(message.answers[0]) <= 3900


def test_orphan_payment_recovery_requires_complete_exact_telegram_history(monkeypatch):
    event = {
        "charge_id": "orphan-history-charge",
        "user_id": 777,
        "payload": "orphan-history-payload",
        "currency": "XTR",
        "amount": 300,
        "is_recurring": 1,
        "is_first_recurring": 1,
        "expires_at": "2027-01-21T00:00:00+00:00",
    }
    candidate = {
        "charge_id": event["charge_id"],
        "user_id": event["user_id"],
        "payload": event["payload"],
        "plan": "helper",
        "amount": event["amount"],
    }

    async def exact_scan(bot, *, user_id=None):
        assert user_id == event["user_id"]
        return [candidate], True

    monkeypatch.setattr(commercial, "_scan_unrecorded_paid_invoices", exact_scan)
    assert asyncio.run(
        commercial._telegram_history_confirms_orphan_first_payment(FakeBot(), event)
    ) is True

    async def incomplete_scan(bot, *, user_id=None):
        return [candidate], False

    monkeypatch.setattr(commercial, "_scan_unrecorded_paid_invoices", incomplete_scan)
    assert asyncio.run(
        commercial._telegram_history_confirms_orphan_first_payment(FakeBot(), event)
    ) is False

    async def duplicate_payload_scan(bot, *, user_id=None):
        return [candidate, {**candidate, "charge_id": "second-orphan-charge"}], True

    monkeypatch.setattr(commercial, "_scan_unrecorded_paid_invoices", duplicate_payload_scan)
    assert asyncio.run(
        commercial._telegram_history_confirms_orphan_first_payment(FakeBot(), event)
    ) is False


def test_payment_recovery_requires_admin_and_two_separate_commands(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = "manual-recovery-charge"
    candidate = {
        "charge_id": charge,
        "user_id": 777,
        "intent_plan": "helper",
        "amount": 300,
        "currency": "XTR",
        "expires_at": "2027-01-21T00:00:00+00:00",
    }
    prepared, claimed, recovered = [], [], []
    monkeypatch.setattr(
        commercial, "get_payment_by_charge_id",
        lambda *args: {"charge_id": charge},
    )
    monkeypatch.setattr(
        commercial, "prepare_payment_recovery_confirmation",
        lambda *args: prepared.append(args) or candidate,
    )
    monkeypatch.setattr(
        commercial, "claim_payment_recovery_confirmation",
        lambda *args, **kwargs: claimed.append(args) or True,
    )
    monkeypatch.setattr(
        commercial, "recover_confirmed_first_payment",
        lambda *args, **kwargs: recovered.append(args) or True,
    )
    monkeypatch.setattr(
        commercial, "release_payment_recovery_confirmation",
        lambda *args: (_ for _ in ()).throw(AssertionError("successful recovery must not release")),
    )
    bot = FakeBot()
    denied = FakeMessage(f"/payment_recover {charge}", bot, user_id=9002)
    asyncio.run(commercial.admin_prepare_payment_recovery(denied))
    assert "только администратору" in denied.answers[0]
    assert prepared == []

    prepare = FakeMessage(f"/payment_recover {charge}", bot, user_id=9001)
    asyncio.run(commercial.admin_prepare_payment_recovery(prepare))
    assert prepared == [(charge, 9001)]
    assert "не меняет" in prepare.answers[0].lower()
    assert f"/confirm_payment_recover {charge} enabled|disabled" in prepare.answers[0]
    assert claimed == [] and recovered == []

    confirm = FakeMessage(f"/confirm_payment_recover {charge} enabled", bot, user_id=9001)
    asyncio.run(commercial.admin_confirm_payment_recovery(confirm))
    assert claimed == [(charge, 9001, True)]
    assert recovered == [(charge, 9001)]
    assert "доступ восстановлен" in confirm.answers[0].lower()
    assert bot.cancellations == [] and bot.refunds == []


def test_payment_recovery_requires_explicit_auto_renew_state(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    claimed = []
    monkeypatch.setattr(
        commercial, "claim_payment_recovery_confirmation",
        lambda *args, **kwargs: claimed.append(args) or True,
    )
    message = FakeMessage(
        "/confirm_payment_recover missing-state",
        FakeBot(),
        user_id=9001,
    )
    asyncio.run(commercial.admin_confirm_payment_recovery(message))
    assert "enabled|disabled" in message.answers[0]
    assert claimed == []

def test_payment_recovery_failure_releases_only_unresolved_confirmation(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = "manual-recovery-failure"
    monkeypatch.setattr(
        commercial, "get_payment_by_charge_id",
        lambda *args: {"charge_id": charge},
    )
    claim_calls = []
    monkeypatch.setattr(
        commercial, "claim_payment_recovery_confirmation",
        lambda *args, **kwargs: claim_calls.append((args, kwargs)) or True,
    )
    monkeypatch.setattr(
        commercial, "recover_confirmed_first_payment",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("temporary storage failure")),
    )
    released = []
    monkeypatch.setattr(
        commercial, "release_payment_recovery_confirmation",
        lambda *args: released.append(args) or True,
    )
    message = FakeMessage(f"/confirm_payment_recover {charge} disabled", FakeBot(), user_id=9001)
    asyncio.run(commercial.admin_confirm_payment_recovery(message))
    assert claim_calls == [((charge, 9001, False), {"bot_identity": "9000"})]
    assert released == [(charge, 9001)]
    assert "доступ не подтверждён" in message.answers[-1].lower()


def test_payment_events_command_is_admin_only_and_read_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [{
        "charge_id": "inbox-admin-charge",
        "user_id": 777,
        "payload": "inbox-admin-payload",
        "currency": "XTR",
        "amount": 300,
        "is_first_recurring": 1,
        "expires_at": "2027-01-21T00:00:00+00:00",
        "status": "needs_review",
        "failure_reason": (
            "Admin payment event review; actor_ref=hmac-sha256-v1:V1:private-actor-fingerprint; "
            "request_ref=hmac-sha256-v1:V1:private-request-fingerprint"
        ),
        "received_at": "2026-12-22T09:00:00+00:00",
    }]
    calls = []
    monkeypatch.setattr(
        commercial, "list_pending_telegram_payment_events",
        lambda **kwargs: calls.append(kwargs) or rows,
    )
    bot = FakeBot()
    denied = FakeMessage("/payment_events", bot, user_id=9002)
    asyncio.run(commercial.admin_payment_events(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    admin = FakeMessage("/payment_events", bot, user_id=9001)
    asyncio.run(commercial.admin_payment_events(admin))
    assert calls == [{"limit": 100}]
    assert "inbox-admin-charge" in admin.answers[0]
    assert "inbox-admin-payload" not in admin.answers[0]
    assert "Payload:" not in admin.answers[0]
    assert "Платёж направлен на ручную проверку" in admin.answers[0]
    assert "actor_ref=" not in admin.answers[0]
    assert "request_ref=" not in admin.answers[0]
    assert "private-actor-fingerprint" not in admin.answers[0]
    assert "private-request-fingerprint" not in admin.answers[0]
    assert "Только чтение" in admin.answers[0]
    assert bot.cancellations == []
    assert bot.refunds == []


def test_payment_event_review_command_uses_typed_service_without_granting_access(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "promote_payment_event_to_review",
        lambda **kwargs: calls.append(kwargs) or commercial.PaymentEventReviewStatus.REVIEW_RECORDED,
    )
    bot = FakeBot()
    denied = FakeMessage("/payment_event_review event-review-charge", bot, user_id=9002)
    asyncio.run(commercial.admin_payment_event_review(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    admin = FakeMessage("/payment_event_review event-review-charge", bot, user_id=9001)
    asyncio.run(commercial.admin_payment_event_review(admin))
    assert calls == [{
        "charge_id": "event-review-charge",
        "actor_id": 9001,
        "request_chat_id": 9001,
        "request_message_id": 1,
    }]
    assert "не активирована" in admin.answers[-1].lower()
    assert bot.cancellations == []
    assert bot.refunds == []


def test_payment_event_review_reports_already_processed_without_mutation(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "promote_payment_event_to_review",
        lambda **kwargs: calls.append(kwargs) or commercial.PaymentEventReviewStatus.ALREADY_PROCESSED,
    )
    message = FakeMessage("/payment_event_review already-done", FakeBot(), user_id=9001)
    asyncio.run(commercial.admin_payment_event_review(message))
    assert "уже обработано" in message.answers[-1].lower()
    assert len(calls) == 1


def test_payment_event_review_reports_refunded_terminal_event_truthfully(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "promote_payment_event_to_review",
        lambda **kwargs: calls.append(kwargs) or commercial.PaymentEventReviewStatus.ALREADY_REFUNDED,
    )
    message = FakeMessage("/payment_event_review refunded-charge", FakeBot(), user_id=9001)
    asyncio.run(commercial.admin_payment_event_review(message))
    assert "уже возвращён" in message.answers[-1].lower()
    assert "не изменено" in message.answers[-1].lower()
    assert "перенесено в журнал" not in message.answers[-1].lower()
    assert len(calls) == 1


def test_payment_event_review_does_not_claim_success_when_service_refuses(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "promote_payment_event_to_review",
        lambda **kwargs: calls.append(kwargs) or commercial.PaymentEventReviewStatus.NOT_REVIEWABLE,
    )
    message = FakeMessage("/payment_event_review event-review-race", FakeBot(), user_id=9001)
    asyncio.run(commercial.admin_payment_event_review(message))
    assert "не изменены" in message.answers[-1].lower()
    assert len(calls) == 1


def test_chain_cancel_pending_command_is_admin_only_and_read_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [{
        "initial_charge_id": "pending-chain-id",
        "user_id": 777,
        "admin_id": 9001,
        "created_at": "2026-12-22T07:00:00+00:00",
        "status": "processing",
    }]
    calls = []
    monkeypatch.setattr(
        commercial, "list_chain_cancel_confirmations",
        lambda **kwargs: calls.append(kwargs) or rows,
    )
    history_calls = []
    monkeypatch.setattr(
        commercial, "list_acknowledged_chain_cancel_confirmations",
        lambda **kwargs: history_calls.append(kwargs) or [],
    )
    bot = FakeBot()
    denied = FakeMessage("/chain_cancel_pending", bot, user_id=9002)
    asyncio.run(commercial.admin_chain_cancel_pending(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []
    assert bot.cancellations == []

    admin = FakeMessage("/chain_cancel_pending", bot, user_id=9001)
    asyncio.run(commercial.admin_chain_cancel_pending(admin))
    assert calls == [{"limit": 100}]
    assert history_calls == [{"limit": 100}]
    assert "pending-chain-id" in admin.answers[0]
    assert "processing" in admin.answers[0]
    assert "не вызывает Telegram" in admin.answers[0]
    assert bot.cancellations == []



def test_chain_cancel_pending_displays_acknowledged_unresolved_history(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "list_chain_cancel_confirmations", lambda **_: [])
    monkeypatch.setattr(
        commercial,
        "list_acknowledged_chain_cancel_confirmations",
        lambda **_: [{
            "initial_charge_id": "reviewed-chain-id",
            "user_id": 777,
            "admin_id": 9001,
            "created_at": "2026-12-22T07:00:00+00:00",
            "status": "acknowledged_unresolved",
            "reviewed_by_admin_id": 9001,
            "reviewed_at": "2026-12-29T12:00:00+00:00",
        }],
    )
    message = FakeMessage("/chain_cancel_pending", FakeBot(), user_id=9001)

    asyncio.run(commercial.admin_chain_cancel_pending(message))

    output = message.answers[-1]
    assert "ИСТОРИЯ" in output
    assert "reviewed-chain-id" in output
    assert "acknowledged_unresolved" not in output
    assert "Проверил: 9001" in output
    assert message.bot.cancellations == [] and message.bot.refunds == []


def test_admin_chain_cancellation_requires_two_commands_and_targets_exact_charge(monkeypatch):
    import subscription_cancellation_service as cancellation_service

    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = "exact-chain-original-charge"
    chain = {
        "user_id": 777,
        "auto_renew": "enabled",
        "expires_at": "2027-01-21T00:00:00+00:00",
    }
    prepared, claimed, finished, service_calls = [], [], [], []
    monkeypatch.setattr(
        commercial, "get_telegram_subscription_chain",
        lambda value: chain if value == charge else None,
    )
    monkeypatch.setattr(
        commercial, "prepare_chain_cancel_confirmation",
        lambda *args: prepared.append(args) or True,
    )
    monkeypatch.setattr(
        commercial, "claim_chain_cancel_confirmation",
        lambda *args, **kwargs: claimed.append(args) or True,
    )
    monkeypatch.setattr(
        commercial, "finish_chain_cancel_confirmation",
        lambda *args: finished.append(args) or True,
    )

    async def execute(request, *, telegram_call):
        service_calls.append(request)
        provider_result = await telegram_call(request.user_id, request.initial_charge_id)
        assert provider_result is True
        return cancellation_service.CancellationResult(
            cancellation_service.CancellationResultStatus.SUCCEEDED,
            datetime.fromisoformat(chain["expires_at"]),
        )

    monkeypatch.setattr(cancellation_service, "execute_subscription_cancellation", execute)
    bot = FakeBot(cancellation_result=True)
    first = FakeMessage(f"/cancel_chain {charge}", bot, user_id=9001)
    asyncio.run(commercial.admin_prepare_chain_cancellation(first))
    assert prepared == [(charge, 777, 9001)]
    assert bot.cancellations == []
    assert f"/confirm_cancel_chain {charge}" in first.answers[0]

    second = FakeMessage(f"/confirm_cancel_chain {charge}", bot, user_id=9001)
    asyncio.run(commercial.admin_confirm_chain_cancellation(second))
    assert claimed == [(charge, 9001)]
    assert len(service_calls) == 1
    assert service_calls[0].user_id == 777
    assert service_calls[0].initial_charge_id == charge
    assert service_calls[0].actor_id == 9001
    assert service_calls[0].actor_kind is cancellation_service.CancellationActorKind.ADMIN
    assert bot.cancellations == [{
        "user_id": 777,
        "telegram_payment_charge_id": charge,
        "is_canceled": True,
    }]
    assert finished == [(charge, 9001)]
    assert "Другие цепочки пользователя не затронуты" in second.answers[-1]


def test_admin_chain_cancellation_uncertain_api_result_is_not_retried(monkeypatch):
    import subscription_cancellation_service as cancellation_service

    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = "uncertain-chain-charge"
    monkeypatch.setattr(commercial, "claim_chain_cancel_confirmation", lambda *args: True)
    monkeypatch.setattr(
        commercial, "get_telegram_subscription_chain",
        lambda value: {"user_id": 777, "auto_renew": "enabled", "expires_at": None},
    )
    finished = []
    monkeypatch.setattr(
        commercial, "finish_chain_cancel_confirmation",
        lambda *args: finished.append(args) or True,
    )
    provider_calls = []

    async def uncertain(**kwargs):
        provider_calls.append(kwargs)
        raise TimeoutError("network timeout")

    async def execute(request, *, telegram_call):
        try:
            await telegram_call(request.user_id, request.initial_charge_id)
        except TimeoutError:
            return cancellation_service.CancellationResult(
                cancellation_service.CancellationResultStatus.UNKNOWN
            )
        raise AssertionError("provider timeout was expected")

    monkeypatch.setattr(cancellation_service, "execute_subscription_cancellation", execute)
    bot = FakeBot()
    bot.edit_user_star_subscription = uncertain
    message = FakeMessage(f"/confirm_cancel_chain {charge}", bot, user_id=9001)

    asyncio.run(commercial.admin_confirm_chain_cancellation(message))

    assert len(provider_calls) == 1
    assert finished == []
    assert "Повторный вызов заблокирован" in message.answers[-1]


@pytest.mark.parametrize(
    "status",
    [
        "unknown",
        "in_progress",
        "needs_review",
    ],
)
def test_admin_chain_cancellation_keeps_confirmation_for_nonterminal_result(monkeypatch, status):
    import subscription_cancellation_service as cancellation_service

    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = f"nonterminal-chain-{status}"
    monkeypatch.setattr(commercial, "claim_chain_cancel_confirmation", lambda *args: True)
    monkeypatch.setattr(
        commercial, "get_telegram_subscription_chain",
        lambda value: {"user_id": 777, "auto_renew": "enabled", "expires_at": None},
    )
    finished = []
    monkeypatch.setattr(
        commercial, "finish_chain_cancel_confirmation",
        lambda *args: finished.append(args) or True,
    )
    result_status = {
        "unknown": cancellation_service.CancellationResultStatus.UNKNOWN,
        "in_progress": cancellation_service.CancellationResultStatus.IN_PROGRESS,
        "needs_review": cancellation_service.CancellationResultStatus.NEEDS_REVIEW,
    }[status]

    async def execute(request, *, telegram_call):
        return cancellation_service.CancellationResult(result_status)

    monkeypatch.setattr(cancellation_service, "execute_subscription_cancellation", execute)
    message = FakeMessage(f"/confirm_cancel_chain {charge}", FakeBot(), user_id=9001)

    asyncio.run(commercial.admin_confirm_chain_cancellation(message))

    assert finished == []
    assert message.answers


def test_subscription_chain_view_is_admin_only_and_read_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [{
        "user_id": 777,
        "plan": "helper",
        "initial_charge_id": "chain-initial",
        "last_charge_id": "chain-renewal",
        "expires_at": "2027-01-21T00:00:00+00:00",
        "auto_renew": "enabled",
        "state": "active",
    }]
    calls = []
    monkeypatch.setattr(
        commercial, "list_telegram_subscription_chains",
        lambda **kwargs: calls.append(kwargs) or rows,
    )
    bot = FakeBot()
    admin = FakeMessage("/subscription_chains", bot, user_id=9001)
    asyncio.run(commercial.admin_subscription_chains(admin))
    assert calls == [{"limit": 100}]
    assert any("chain-initial" in answer for answer in admin.answers)
    assert any("пока не управляет доступом" in answer for answer in admin.answers)

    denied = FakeMessage("/subscription_chains", bot, user_id=9002)
    asyncio.run(commercial.admin_subscription_chains(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == [{"limit": 100}]


def test_subscription_audit_groups_distinct_paid_invoice_payloads_read_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    transactions = [
        SimpleNamespace(
            id="chain-one-first",
            amount=300,
            date=1797897600,
            source=SimpleNamespace(
                type="user",
                transaction_type="invoice_payment",
                user=SimpleNamespace(id=777),
                invoice_payload="audit-payload-one",
            ),
        ),
        SimpleNamespace(
            id="chain-one-renewal",
            amount=300,
            date=1800489600,
            source=SimpleNamespace(
                type="user",
                transaction_type="invoice_payment",
                user=SimpleNamespace(id=777),
                invoice_payload="audit-payload-one",
            ),
        ),
        SimpleNamespace(
            id="chain-two-first",
            amount=500,
            date=1797984000,
            source=SimpleNamespace(
                type="user",
                transaction_type="invoice_payment",
                user=SimpleNamespace(id=777),
                invoice_payload="audit-payload-two",
            ),
        ),
    ]

    def intent_for(payload):
        return {
            "user_id": 777,
            "currency": "XTR",
            "amount": 300 if payload == "audit-payload-one" else 500,
            "plan": "helper" if payload == "audit-payload-one" else "premium",
            "status": "paid",
        }

    monkeypatch.setattr(commercial, "get_payment_intent", intent_for)
    bot = FakeBot(transactions=transactions)
    message = FakeMessage("/subscription_audit", bot, user_id=9001)

    asyncio.run(commercial.admin_subscription_audit(message))

    report = "\n".join(message.answers)
    assert "ПОДОЗРЕНИЕ НА НЕСКОЛЬКО ПЛАТЁЖНЫХ ЦЕПОЧЕК" in report
    assert "audit-payload-one" not in report
    assert "audit-payload-two" not in report
    assert "примеры charge ID" not in report
    assert "chain-one-first" not in report
    assert "chain-one-renewal" not in report
    assert "chain-two-first" not in report
    assert "Автоотмена и изменение доступа не выполнялись" in report
    assert "не подтверждает" in report.lower()
    assert bot.cancellations == []
    assert bot.refunds == []


def test_subscription_audit_is_admin_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    bot = FakeBot()
    message = FakeMessage("/subscription_audit", bot, user_id=9002)

    asyncio.run(commercial.admin_subscription_audit(message))

    assert message.answers == ["Команда доступна только администратору."]
    assert bot.transactions == []


def test_buy_blocks_new_invoice_when_previous_telegram_payment_is_unrecorded(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda *_: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda *_: False)
    monkeypatch.setattr(commercial, "_plan_price", lambda _: 300)

    async def has_orphan(_, user_id):
        return True

    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", has_orphan)
    bot = FakeBot()
    message = FakeMessage("/buy_helper", bot)

    asyncio.run(commercial._buy(message, "helper"))

    assert not hasattr(bot, "create_invoice_link")
    assert any("Не оплачивай повторно" in answer for answer in message.answers)


def test_buy_fails_closed_when_telegram_payment_history_is_unavailable(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda *_: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda *_: False)
    monkeypatch.setattr(commercial, "_plan_price", lambda _: 300)

    async def unavailable(_, user_id):
        raise RuntimeError("Telegram history unavailable")

    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", unavailable)
    bot = FakeBot()
    message = FakeMessage("/buy_helper", bot)

    asyncio.run(commercial._buy(message, "helper"))

    assert not hasattr(bot, "create_invoice_link")
    assert any("новый счёт пока не создан" in answer for answer in message.answers)

def test_precheckout_requires_atomic_checkout_claim(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(
        commercial, "get_payment_intent",
        lambda _payload: {"user_id": 9001, "plan": "helper", "amount": 300},
    )
    monkeypatch.setattr(commercial, "_plan_price", lambda _plan: 300)
    claims = []
    monkeypatch.setattr(
        commercial,
        "claim_payment_intent_checkout",
        lambda **kwargs: claims.append(kwargs) or False,
    )
    query = FakePreCheckoutQuery()
    asyncio.run(commercial.validate_pre_checkout(query))

    disclosure = commercial._recurring_consent_disclosure("helper", 300)
    assert claims == [{
        "payload": "checkout-payload",
        "user_id": 9001,
        "currency": "XTR",
        "amount": 300,
        "query_id": "query-1",
        "allowed_plans": tuple(commercial.PLANS),
        "subscription_period_days": 30,
        "expected_recurring_consent_version": commercial.RECURRING_CONSENT_VERSION,
        "expected_recurring_consent_text_hash": commercial.hashlib.sha256(
            disclosure.encode("utf-8")
        ).hexdigest(),
        "expected_recurring_consent_period_days": 30,
    }]
    assert query.answers == [{
        "ok": False,
        "error_message": "Счёт недействителен или уже использован.",
    }]


def test_precheckout_uses_atomic_claim_for_every_provider_query(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(
        commercial, "get_payment_intent",
        lambda _payload: {"user_id": 9001, "plan": "helper", "amount": 300},
    )
    monkeypatch.setattr(commercial, "_plan_price", lambda _plan: 300)
    claims = []

    def claim(**kwargs):
        claims.append(kwargs)
        return len(claims) == 1

    monkeypatch.setattr(commercial, "claim_payment_intent_checkout", claim)
    queries = [
        FakePreCheckoutQuery(payload="payload-one"),
        FakePreCheckoutQuery(payload="payload-two"),
    ]
    for query in queries:
        asyncio.run(commercial.validate_pre_checkout(query))

    assert [item["payload"] for item in claims] == ["payload-one", "payload-two"]
    assert [query.answers[0]["ok"] for query in queries] == [True, False]


def test_telegram_subscription_update_handler_persists_then_applies_supported_states(monkeypatch):
    calls = []

    def record_update(**kwargs):
        calls.append(("record", kwargs))
        return "inserted"

    def apply_update(**kwargs):
        calls.append(("apply", kwargs))
        return "processed"

    def reconcile_canceled(**kwargs):
        calls.append(("reconcile", kwargs))
        return "reconciled"

    monkeypatch.setattr(commercial, "record_subscription_update", record_update)
    monkeypatch.setattr(commercial, "apply_subscription_update", apply_update)
    monkeypatch.setattr(
        commercial,
        "reconcile_canceled_subscription_operation",
        reconcile_canceled,
    )

    bot = SimpleNamespace(id=123456)
    for update_id, state in enumerate(("canceled", "failed", "active"), start=501):
        event = SimpleNamespace(
            state=state,
            invoice_payload="invoice-123",
            user=SimpleNamespace(id=9001),
        )
        event_update = SimpleNamespace(update_id=update_id)
        asyncio.run(commercial.subscription_updated(event, event_update, bot))

    expected_identity = {"bot_identity": "123456"}
    assert calls == [
        ("record", {
            **expected_identity,
            "update_id": 501,
            "user_id": 9001,
            "invoice_payload": "invoice-123",
            "state": "canceled",
        }),
        ("apply", {
            **expected_identity,
            "update_id": 501,
            "user_id": 9001,
        }),
        ("reconcile", {
            **expected_identity,
            "update_id": 501,
            "user_id": 9001,
        }),
        ("record", {
            **expected_identity,
            "update_id": 502,
            "user_id": 9001,
            "invoice_payload": "invoice-123",
            "state": "failed",
        }),
        ("apply", {
            **expected_identity,
            "update_id": 502,
            "user_id": 9001,
        }),
        ("record", {
            **expected_identity,
            "update_id": 503,
            "user_id": 9001,
            "invoice_payload": "invoice-123",
            "state": "active",
        }),
        ("apply", {
            **expected_identity,
            "update_id": 503,
            "user_id": 9001,
        }),
    ]


def test_reminder_worker_skips_stale_due_item_after_consent_revoked(monkeypatch):
    import asyncio

    disabled = []
    monkeypatch.setattr(commercial, "cleanup_expired_expense_breakdowns", lambda: None)
    monkeypatch.setattr(commercial, "get_due_reminders", lambda: [9001])
    monkeypatch.setattr(commercial, "authorize_paid_followup_delivery", lambda user_id: False)
    monkeypatch.setattr(commercial, "is_reminder_due", lambda user_id: True)
    monkeypatch.setattr(commercial, "update_reminder_settings_uow", lambda user_id, *, enabled: disabled.append((user_id, enabled)))

    async def stop_worker(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(commercial.asyncio, "sleep", stop_worker)
    bot = FakeBot()

    try:
        asyncio.run(commercial.reminder_worker(bot))
    except asyncio.CancelledError:
        pass

    assert bot.notifications == []
    assert disabled == [(9001, False)]


def test_payment_renewal_recovery_commands_are_two_step_admin_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = "renewal-recovery-charge"
    candidate = {
        "user_id": 777,
        "intent_plan": "helper",
        "amount": 300,
        "expires_at": "2027-02-20T00:00:00+00:00",
    }
    prepared = []
    claims = []
    recovered = []
    monkeypatch.setattr(
        commercial,
        "prepare_payment_renewal_recovery_confirmation",
        lambda *args: prepared.append(args) or candidate,
    )
    monkeypatch.setattr(
        commercial,
        "claim_payment_recovery_confirmation",
        lambda *args, **kwargs: claims.append(args) or True,
    )
    monkeypatch.setattr(
        commercial,
        "recover_confirmed_renewal_payment",
        lambda *args, **kwargs: recovered.append(args) or True,
    )
    monkeypatch.setattr(
        commercial,
        "release_payment_recovery_confirmation",
        lambda *args: True,
    )
    bot = FakeBot()

    denied = FakeMessage(f"/payment_renewal_recover {charge}", bot, user_id=9002)
    asyncio.run(commercial.admin_prepare_payment_renewal_recovery(denied))
    assert "только администратору" in denied.answers[0]
    assert prepared == []

    admin = FakeMessage(f"/payment_renewal_recover {charge}", bot, user_id=9001)
    asyncio.run(commercial.admin_prepare_payment_renewal_recovery(admin))
    assert prepared == [(charge, 9001)]
    assert "текущий доступ пока не изменён" in admin.answers[0].lower()
    assert f"/confirm_payment_renewal_recover {charge}" in admin.answers[0]

    confirm_denied = FakeMessage(
        f"/confirm_payment_renewal_recover {charge} disabled", bot, user_id=9002
    )
    asyncio.run(commercial.admin_confirm_payment_renewal_recovery(confirm_denied))
    assert "только администратору" in confirm_denied.answers[0]
    assert claims == []

    confirm = FakeMessage(
        f"/confirm_payment_renewal_recover {charge} disabled", bot, user_id=9001
    )
    asyncio.run(commercial.admin_confirm_payment_renewal_recovery(confirm))
    assert claims == [(charge, 9001, False)]
    assert recovered == [(charge, 9001)]
    assert "повторное списание" in confirm.answers[0].lower()
    assert bot.cancellations == []
    assert bot.refunds == []


def test_payment_renewal_recovery_requires_explicit_auto_renew(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    claims = []
    monkeypatch.setattr(
        commercial, "claim_payment_recovery_confirmation",
        lambda *args, **kwargs: claims.append(args) or True,
    )
    message = FakeMessage(
        "/confirm_payment_renewal_recover renewal-recovery-charge",
        FakeBot(),
        user_id=9001,
    )
    asyncio.run(commercial.admin_confirm_payment_renewal_recovery(message))
    assert "enabled|disabled" in message.answers[0]
    assert claims == []


def test_uncertain_refund_reconciliation_scans_second_telegram_history_page():
    noise = [
        SimpleNamespace(
            id=f"unrelated-{index}",
            receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=1)),
        )
        for index in range(100)
    ]
    target = SimpleNamespace(
        id="refund-on-page-two",
        receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=777)),
    )
    bot = FakeBot(transactions=noise + [target])
    evidence = asyncio.run(
        commercial._telegram_refund_effect_evidence(bot, 777, "refund-on-page-two")
    )
    assert evidence == {
        "transaction_id": "refund-on-page-two",
        "receiver_user_id": 777,
        "pages_fetched": 2,
        "query_complete": True,
    }


def test_refund_effect_on_full_page_waits_for_terminal_page_before_complete_evidence():
    target = SimpleNamespace(
        id="refund-on-full-page",
        receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=777)),
    )
    first_page = [
        SimpleNamespace(
            id=f"unrelated-{index}",
            receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=1)),
        )
        for index in range(99)
    ] + [target]
    terminal_page = [
        SimpleNamespace(
            id="unrelated-terminal",
            receiver=SimpleNamespace(type="user", user=SimpleNamespace(id=1)),
        )
    ]
    bot = FakeBot(transactions=first_page + terminal_page)
    evidence = asyncio.run(
        commercial._telegram_refund_effect_evidence(bot, 777, "refund-on-full-page")
    )
    assert evidence == {
        "transaction_id": "refund-on-full-page",
        "receiver_user_id": 777,
        "pages_fetched": 2,
        "query_complete": True,
    }


def test_refund_history_absence_never_becomes_no_effect_evidence():
    bot = FakeBot(transactions=[])
    evidence = asyncio.run(
        commercial._telegram_refund_effect_evidence(bot, 777, "missing-refund")
    )
    assert evidence is None


def test_refund_pending_without_operation_stays_manual_when_history_is_unavailable(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="uncertain-refund",
        last_charge="uncertain-refund",
        original_charge="uncertain-refund",
        auto_renew=False,
    )
    payment["status"] = "refund_pending"
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    refunds = _stub_refund_service(
        monkeypatch, status=refund_service.RefundResultStatus.NEEDS_REVIEW,
        call_provider=False,
    )

    class UnavailableHistoryBot(FakeBot):
        async def get_star_transactions(self, **kwargs):
            raise AssertionError("legacy pending rows must not be reconciled automatically")

    bot = UnavailableHistoryBot()
    message = FakeMessage("/refund 777 uncertain-refund", bot, user_id=9001)
    asyncio.run(commercial.admin_refund(message))

    assert refunds["execute"][0].charge_id == "uncertain-refund"
    assert refunds["provider"] == []
    assert bot.refunds == []
    assert "ручной проверки" in message.answers[-1].lower()

def test_refund_pending_with_empty_history_is_not_adopted_or_retried(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="uncertain-refund-empty-history",
        last_charge="uncertain-refund-empty-history",
        original_charge="uncertain-refund-empty-history",
        auto_renew=False,
    )
    payment["status"] = "refund_pending"
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    refunds = _stub_refund_service(
        monkeypatch, status=refund_service.RefundResultStatus.NEEDS_REVIEW,
        call_provider=False,
    )
    bot = FakeBot(transactions=[])
    message = FakeMessage(
        "/refund 777 uncertain-refund-empty-history", bot, user_id=9001
    )

    asyncio.run(commercial.admin_refund(message))

    assert refunds["provider"] == []
    assert bot.refunds == []
    assert "ручной проверки" in message.answers[-1].lower()

def test_buy_blocks_checkout_while_payment_review_is_unresolved(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda *_: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(commercial, "_plan_price", lambda _: 300)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda _: True)
    history_scans = []
    async def scan(*args, **kwargs):
        history_scans.append((args, kwargs))
        return False
    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", scan)

    bot = FakeBot()
    message = FakeMessage("/buy_helper", bot)
    asyncio.run(commercial._buy(message, "helper"))

    assert history_scans == []
    assert not hasattr(bot, "create_invoice_link")
    assert "новый счёт пока не создаётся" in message.answers[-1].lower()


def test_chain_cancel_reconciliation_rejects_manual_assertions(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    bot = FakeBot()

    denied = FakeMessage(
        "/reconcile_chain_cancel uncertain-chain-cancel disabled",
        bot,
        user_id=9002,
    )
    asyncio.run(commercial.admin_reconcile_chain_cancellation(denied))
    assert "только администратору" in denied.answers[0]
    assert bot.cancellations == []

    admin = FakeMessage(
        "/reconcile_chain_cancel uncertain-chain-cancel disabled",
        bot,
        user_id=9001,
    )
    asyncio.run(commercial.admin_reconcile_chain_cancellation(admin))
    assert "ручное подтверждение статуса" in admin.answers[0].lower()
    assert "никакие записи не изменены" in admin.answers[0].lower()
    assert bot.cancellations == []


def test_ack_chain_cancel_review_is_admin_only_and_requires_explicit_unresolved_token(
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "acknowledge_chain_cancel_review",
        lambda *args: calls.append(args)
        or commercial.CancellationReviewAcknowledgementStatus.ACKNOWLEDGED,
    )
    bot = FakeBot()
    denied = FakeMessage(
        "/ack_chain_cancel_review exact-charge UNRESOLVED", bot, user_id=9002
    )
    asyncio.run(commercial.admin_ack_chain_cancel_review(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    malformed = FakeMessage(
        "/ack_chain_cancel_review exact-charge", bot, user_id=9001
    )
    asyncio.run(commercial.admin_ack_chain_cancel_review(malformed))
    assert "формат" in malformed.answers[0].lower()
    assert calls == []

    admin = FakeMessage(
        "/ack_chain_cancel_review exact-charge UNRESOLVED", bot, user_id=9001
    )
    asyncio.run(commercial.admin_ack_chain_cancel_review(admin))
    assert calls == [("exact-charge", 9001)]
    output = admin.answers[-1].lower()
    assert "остаётся неразрешённым" in output
    assert "telegram повторно не вызывался" in output
    assert bot.cancellations == [] and bot.refunds == []


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            commercial.CancellationReviewAcknowledgementStatus.ALREADY_ACKNOWLEDGED,
            "уже закрыта",
        ),
        (
            commercial.CancellationReviewAcknowledgementStatus.FENCE_BLOCKED,
            "действие заблокировано",
        ),
        (
            commercial.CancellationReviewAcknowledgementStatus.CONFLICT,
            "не соответствует условиям",
        ),
    ],
)
def test_ack_chain_cancel_review_explains_non_success_outcomes(
    monkeypatch, result, expected,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "acknowledge_chain_cancel_review", lambda *_: result)
    message = FakeMessage(
        "/ack_chain_cancel_review exact-charge UNRESOLVED",
        FakeBot(),
        user_id=9001,
    )

    asyncio.run(commercial.admin_ack_chain_cancel_review(message))

    assert expected in message.answers[-1].lower()
    assert message.bot.cancellations == [] and message.bot.refunds == []


def test_already_refunded_command_only_reconciles_local_review_records(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="already-refunded",
        last_charge="already-refunded",
        original_charge="already-refunded",
        auto_renew=False,
    )
    payment["status"] = "refunded"
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    refunds = _stub_refund_service(
        monkeypatch, status=refund_service.RefundResultStatus.ALREADY_REFUNDED,
        call_provider=False,
    )
    bot = FakeBot()
    message = FakeMessage("/refund 777 already-refunded", bot, user_id=9001)
    asyncio.run(commercial.admin_refund(message))

    assert len(refunds["execute"]) == 1
    assert refunds["provider"] == []
    assert bot.refunds == []
    assert "уже возвращён" in message.answers[-1].lower()

def test_admin_refund_can_recover_orphan_stars_payment_from_exact_telegram_history(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    charge = "orphan-stars-charge"
    payload = "orphan-stars-payload"
    payment = _payment(
        charge_id=charge,
        last_charge=charge,
        original_charge=charge,
        auto_renew=False,
    )
    reads = []
    def read_payment(_):
        reads.append(True)
        return None if len(reads) == 1 else payment
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", read_payment)
    recorded = []
    monkeypatch.setattr(
        commercial, "record_orphan_star_payment_for_refund",
        lambda *args: recorded.append(args) or True,
    )
    refunds = _stub_refund_service(monkeypatch)
    transaction = SimpleNamespace(
        id=charge,
        amount=777,
        source=SimpleNamespace(
            type="user",
            transaction_type="invoice_payment",
            user=SimpleNamespace(id=777),
            invoice_payload=payload,
        ),
    )
    bot = FakeBot(transactions=[transaction])
    message = FakeMessage(f"/refund 777 {charge}", bot, user_id=9001)
    asyncio.run(commercial.admin_refund(message))

    assert recorded == [(charge, 777, payload, 777)]
    assert refunds["execute"][0].charge_id == charge
    assert bot.refunds == [{
        "user_id": 777,
        "telegram_payment_charge_id": charge,
    }]
    assert "возврат подтверждён" in message.answers[-1].lower()

def test_admin_refund_rejects_orphan_charge_not_found_in_telegram_history(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda *_: None)
    recorded = []
    monkeypatch.setattr(
        commercial, "record_orphan_star_payment_for_refund",
        lambda *args: recorded.append(args) or True,
    )
    refunds = _stub_refund_service(monkeypatch)
    bot = FakeBot(transactions=[])
    message = FakeMessage("/refund 777 missing-orphan-charge", bot, user_id=9001)
    asyncio.run(commercial.admin_refund(message))

    assert recorded == []
    assert refunds["execute"] == []
    assert bot.refunds == []
    assert "не найден" in message.answers[-1].lower()

def test_payment_event_reconcile_command_is_admin_only_and_does_not_grant_access(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial, "reconcile_telegram_payment_event_as_processed",
        lambda charge_id: calls.append(charge_id) or commercial.PaymentEventReconciliationStatus.PROCESSED,
    )
    bot = FakeBot()
    denied = FakeMessage("/payment_event_reconcile stale-charge", bot, user_id=9002)
    asyncio.run(commercial.admin_reconcile_payment_event(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    admin = FakeMessage("/payment_event_reconcile stale-charge", bot, user_id=9001)
    asyncio.run(commercial.admin_reconcile_payment_event(admin))
    assert calls == ["stale-charge"]
    assert "новый доступ не выдавался" in admin.answers[-1].lower()
    assert bot.cancellations == []
    assert bot.refunds == []


def test_orphan_stars_refund_lookup_scans_second_history_page():
    noise = [
        SimpleNamespace(
            id=f"other-invoice-{index}",
            amount=300,
            source=SimpleNamespace(
                type="user",
                transaction_type="invoice_payment",
                user=SimpleNamespace(id=1),
                invoice_payload=f"other-payload-{index}",
            ),
        )
        for index in range(100)
    ]
    target = SimpleNamespace(
        id="orphan-on-page-two",
        amount=777,
        source=SimpleNamespace(
            type="user",
            transaction_type="invoice_payment",
            user=SimpleNamespace(id=777),
            invoice_payload="orphan-payload",
        ),
    )
    bot = FakeBot(transactions=noise + [target])
    result = asyncio.run(
        commercial._find_telegram_invoice_payment_for_refund(
            bot, 777, "orphan-on-page-two"
        )
    )
    assert result == {
        "charge_id": "orphan-on-page-two",
        "user_id": 777,
        "payload": "orphan-payload",
        "amount": 777,
    }



def test_progress_displays_large_balance_and_one_kopeck_delta_exactly(monkeypatch):
    latest_kopecks = 8_999_999_999_999_999_999
    previous_kopecks = latest_kopecks - 1
    _install_paid_progress_snapshot(
        monkeypatch,
        SimpleNamespace(
            done=0,
            total=0,
            financial_snapshots=[
                ("2026-12-22T12:00:00+00:00", 0, latest_kopecks, None, None, "medium"),
                ("2026-12-21T12:00:00+00:00", 0, previous_kopecks, None, None, "medium"),
            ],
            completed_on_time=0,
            completed_late=0,
            open_overdue=0,
            repeated_tasks=(),
            average_late_days=0,
        ),
    )
    message = FakeMessage("/progress", FakeBot())

    asyncio.run(commercial.show_progress(message))

    output = "\\n".join(message.answers)
    assert "89,999,999,999,999,999.99 ₽" in output
    assert "увеличился на 0.01 ₽/мес." in output


def test_done_command_requires_active_paid_subscription(monkeypatch):
    calls = _install_paid_task_completion(monkeypatch, None)
    message = FakeMessage("/done task-1", FakeBot())

    asyncio.run(commercial.mark_task_done(message))

    assert len(calls) == 1
    assert calls[0]["user_id"] == message.from_user.id
    assert calls[0]["task_id"] == "task-1"
    assert any("платная функция недоступна" in answer.lower() for answer in message.answers)


def test_progress_command_requires_active_paid_subscription(monkeypatch):
    reads = []
    _install_paid_progress_snapshot(monkeypatch, None)
    message = FakeMessage("/progress", FakeBot())

    asyncio.run(commercial.show_progress(message))

    assert reads == []
    assert any("действующее согласие" in answer.lower() and "платная подписка" in answer.lower() for answer in message.answers)


def test_enabling_reminders_requires_active_paid_subscription(monkeypatch):
    writes = []
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    monkeypatch.setattr(
        commercial, "update_reminder_settings_uow",
        lambda user_id, **kwargs: writes.append((user_id, kwargs)),
    )
    message = FakeMessage("/reminders on", FakeBot())

    asyncio.run(commercial.reminders(message))

    assert writes == []
    assert any("доступно в платных тарифах" in answer for answer in message.answers)


def test_disabling_reminders_remains_available_after_subscription_expiry(monkeypatch):
    writes = []
    monkeypatch.setattr(
        commercial, "update_reminder_settings_uow",
        lambda user_id, **kwargs: writes.append((user_id, kwargs)) or {"enabled": False},
    )
    message = FakeMessage("/reminders off", FakeBot())

    asyncio.run(commercial.reminders(message))

    assert writes == [(9001, {"enabled": False})]
    assert any("выключены" in answer for answer in message.answers)


def test_reminder_worker_disables_paid_reminders_after_subscription_expiry(monkeypatch):
    disabled = []
    monkeypatch.setattr(commercial, "get_due_reminders", lambda: [9001])
    monkeypatch.setattr(commercial, "authorize_paid_followup_delivery", lambda user_id: False)
    monkeypatch.setattr(
        commercial, "update_reminder_settings_uow",
        lambda user_id, **kwargs: disabled.append((user_id, kwargs.get("enabled"))),
    )

    async def stop_worker(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(commercial.asyncio, "sleep", stop_worker)
    bot = FakeBot()

    try:
        asyncio.run(commercial.reminder_worker(bot))
    except asyncio.CancelledError:
        pass

    assert bot.notifications == []
    assert disabled == [(9001, False)]


def test_reminder_worker_delivers_with_active_subscription(monkeypatch):
    advanced = []
    monkeypatch.setattr(commercial, "cleanup_expired_expense_breakdowns", lambda: None)
    monkeypatch.setattr(commercial, "get_due_reminders", lambda: [9001])
    monkeypatch.setattr(commercial, "get_due_task_reminder_candidates", lambda: [])
    monkeypatch.setattr(commercial, "authorize_paid_followup_delivery", lambda user_id: True)
    monkeypatch.setattr(commercial, "is_reminder_due", lambda user_id: True)
    monkeypatch.setattr(commercial, "advance_reminder", lambda user_id: advanced.append(user_id))

    async def stop_worker(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(commercial.asyncio, "sleep", stop_worker)
    bot = FakeBot()

    try:
        asyncio.run(commercial.reminder_worker(bot))
    except asyncio.CancelledError:
        pass

    assert len(bot.notifications) == 1
    args, kwargs = bot.notifications[0]
    assert args[0] == 9001
    assert "Отключить напоминания: /reminders off." in args[1]
    assert kwargs == {}
    assert advanced == [9001]


def test_reminder_worker_delivers_task_specific_due_reminder(monkeypatch):
    advanced = []
    monkeypatch.setattr(commercial, "get_due_reminders", lambda: [])
    monkeypatch.setattr(
        commercial, "get_due_task_reminder_candidates",
        lambda: [{
            "task_id": "task-due-1",
            "user_id": 9001,
            "title": "Проверить расходы",
            "due_at": "2026-12-22T10:00:00+00:00",
        }],
    )
    monkeypatch.setattr(commercial, "authorize_paid_followup_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial, "get_task_reminder_delivery_snapshot",
        lambda user_id, task_id: SimpleNamespace(
            title="Проверить расходы",
            due_at="2026-12-22T10:00:00+00:00",
        ),
    )
    monkeypatch.setattr(
        commercial, "advance_task_reminder",
        lambda user_id, task_id: advanced.append((user_id, task_id)),
    )

    async def stop_worker(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(commercial.asyncio, "sleep", stop_worker)
    bot = FakeBot()
    try:
        asyncio.run(commercial.reminder_worker(bot))
    except asyncio.CancelledError:
        pass

    assert len(bot.notifications) == 1
    assert bot.notifications[0][0][0] == 9001
    task_message = bot.notifications[0][0][1]
    assert "Проверить расходы" in task_message
    assert "/done task-due-1" in task_message
    assert advanced == [(9001, "task-due-1")]


def test_task_reminder_is_not_advanced_when_entitlement_check_fails(monkeypatch):
    advanced = []
    monkeypatch.setattr(commercial, "get_due_reminders", lambda: [])
    monkeypatch.setattr(
        commercial, "get_due_task_reminder_candidates",
        lambda: [{
            "task_id": "task-due-2",
            "user_id": 9001,
            "title": "Проверить бюджет",
            "due_at": "2026-12-22T10:00:00+00:00",
        }],
    )
    monkeypatch.setattr(
        commercial, "authorize_paid_followup_delivery",
        lambda _: (_ for _ in ()).throw(RuntimeError("storage unavailable")),
    )
    monkeypatch.setattr(
        commercial, "advance_task_reminder",
        lambda user_id, task_id: advanced.append((user_id, task_id)),
    )

    async def stop_worker(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(commercial.asyncio, "sleep", stop_worker)
    bot = FakeBot()
    try:
        asyncio.run(commercial.reminder_worker(bot))
    except asyncio.CancelledError:
        pass

    assert bot.notifications == []
    assert advanced == []


def test_done_command_fails_closed_when_paid_followup_uow_fails(monkeypatch):
    def fail_uow():
        raise RuntimeError("simulated storage outage")

    manager = SimpleNamespace(user_data_unit_of_work=fail_uow)
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)
    message = FakeMessage("/done task-1", FakeBot())

    asyncio.run(commercial.mark_task_done(message))

    assert len(message.answers) == 1
    assert "не удалось подтвердить изменение" in message.answers[0].lower()


def _install_ai_authorization_uow(monkeypatch, *, privacy_check, ai_check, paid_check):
    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(
            lock_authorization_fence=lambda user_id: None,
        ),
        privacy_consent=SimpleNamespace(
            authorize_sensitive_data_delivery=privacy_check,
        ),
        ai_consent=SimpleNamespace(has_ai_consent=ai_check),
        paid_followup=SimpleNamespace(get_progress_snapshot=paid_check),
        diagnostic_progress=SimpleNamespace(
            get_completed_profile=lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("profile must not be read after failed authorization")
            ),
        ),
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)


def test_ai_command_fails_closed_when_privacy_consent_lookup_fails(monkeypatch):
    def fail_lookup(**kwargs):
        raise RuntimeError("simulated storage outage")

    _install_ai_authorization_uow(
        monkeypatch,
        privacy_check=fail_lookup,
        ai_check=lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("AI consent must not be checked after privacy failure")
        ),
        paid_check=lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("subscription must not be checked after privacy failure")
        ),
    )
    message = FakeMessage("/ask финансовый вопрос", FakeBot())

    asyncio.run(commercial.ask_ai(message))

    assert len(message.answers) == 1
    assert "не удалось безопасно проверить доступ" in message.answers[0].lower()
    assert "запрос не отправлен" in message.answers[0].lower()


def test_ai_command_fails_closed_when_provider_consent_lookup_fails(monkeypatch):
    def fail_lookup(**kwargs):
        raise RuntimeError("simulated storage outage")

    _install_ai_authorization_uow(
        monkeypatch,
        privacy_check=lambda **kwargs: True,
        ai_check=fail_lookup,
        paid_check=lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("paid access must not be checked after AI-consent failure")
        ),
    )
    message = FakeMessage("/ask финансовый вопрос", FakeBot())

    asyncio.run(commercial.ask_ai(message))

    assert len(message.answers) == 1
    assert "не удалось безопасно проверить доступ" in message.answers[0].lower()
    assert "запрос не отправлен" in message.answers[0].lower()


def test_ai_command_fails_closed_when_subscription_lookup_fails(monkeypatch):
    def fail_lookup(**kwargs):
        raise RuntimeError("simulated storage outage")

    _install_ai_authorization_uow(
        monkeypatch,
        privacy_check=lambda **kwargs: True,
        ai_check=lambda **kwargs: True,
        paid_check=fail_lookup,
    )
    message = FakeMessage("/ask Как увеличить резерв?", FakeBot())

    asyncio.run(commercial.ask_ai(message))

    assert len(message.answers) == 1
    assert "не удалось безопасно проверить доступ" in message.answers[0].lower()
    assert "запрос не отправлен" in message.answers[0].lower()


def test_plans_explain_30_day_billing_and_90_day_premium_plan(monkeypatch):
    monkeypatch.setattr(commercial, "_plan_price", lambda plan: 300 if plan == "helper" else 500)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)
    message = FakeMessage("/plans", FakeBot())

    asyncio.run(commercial.plans(message))

    output = "\\n".join(message.answers)
    assert "Помощник — 300 ⭐ / 30 дней" in output
    assert "до 10 ИИ-вопросов" in output
    assert "Премиум — 500 ⭐ / 30 дней" in output
    assert "до 30 ИИ-вопросов" in output
    assert "план действий с горизонтом 90 дней" in output
    assert "планирование накоплений доступны в обоих платных тарифах" in output


def test_parse_expense_line_accepts_rubles_and_kopecks():
    item = commercial.parse_expense_line("Продукты — 1234,56")
    assert item.category == "Продукты"
    assert item.amount_kopecks == 123456

    hyphenated_category = commercial.parse_expense_line("Товары-для-дома — 12")
    assert hyphenated_category.category == "Товары-для-дома"
    assert hyphenated_category.amount_kopecks == 1200


def test_parse_expense_line_rejects_bad_or_unsafe_values():
    for value in ("Продукты", "Еда — -10", "Еда — +10", "Еда — 1.001", " — 100", "Еда — 999999999999999999999"):
        try:
            commercial.parse_expense_line(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected invalid expense line: {value!r}")


def test_expense_flow_collects_reports_and_persists_completed_breakdown(monkeypatch):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import MemoryStorage
    from aiogram.fsm.storage.base import StorageKey

    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: True)
    saved = []
    monkeypatch.setattr(commercial, "save_expense_breakdown_uow", lambda user_id, items: saved.append((user_id, items)) or {"saved": True})
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)

    async def paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", paid)
    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=9001, user_id=9001))
    message = FakeMessage("/expenses", FakeBot(), user_id=9001)

    async def scenario():
        await commercial.start_expense_analysis(message, state)
        assert await state.get_state() == commercial.ExpenseAnalysisForm.entering.state
        await commercial.collect_expense_category(
            FakeMessage("Продукты — 12000", FakeBot(), user_id=9001), state
        )
        await commercial.collect_expense_category(
            FakeMessage("Транспорт — 3000,50", FakeBot(), user_id=9001), state
        )
        finish = FakeMessage("/expenses_done", FakeBot(), user_id=9001)
        await commercial.finish_expense_analysis(finish, state)
        assert await state.get_state() is None
        report = finish.answers[-1]
        assert "СТРУКТУРА РАСХОДОВ ЗА МЕСЯЦ" in report
        assert "Продукты: 12 000,00 ₽ — 80%" in report
        assert "Транспорт: 3 000,50 ₽ — 20%" in report
        assert "а не оценка того" in report
        assert saved[0][0] == 9001
        assert len(saved[0][1]) == 2
        assert "до 30 дней" in report

    asyncio.run(scenario())



def test_saved_expense_analysis_can_be_viewed_and_deleted(monkeypatch):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import MemoryStorage
    from aiogram.fsm.storage.base import StorageKey

    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: True)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    async def paid(*args, **kwargs):
        return True
    monkeypatch.setattr(commercial, "_require_paid_followup", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("view must not require an active subscription")))
    monkeypatch.setattr(commercial, "get_expense_breakdown_uow", lambda _: {
        "items": [{"category": "Продукты", "amount_kopecks": 1200000}],
        "updated_at": "2026-12-22T00:00:00+00:00",
        "expires_at": "2027-01-21T00:00:00+00:00",
    })
    deleted = []
    monkeypatch.setattr(commercial, "delete_expense_breakdown_uow", lambda user_id: deleted.append(user_id) or True)
    state = FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=1, chat_id=9001, user_id=9001),
    )

    async def scenario():
        view = FakeMessage("/expenses_view", FakeBot(), user_id=9001)
        await commercial.view_expense_analysis(view, state)
        assert "Продукты" in view.answers[-1]
        assert "30 дней" not in view.answers[-1]
        delete = FakeMessage("/expenses_delete", FakeBot(), user_id=9001)
        await commercial.delete_saved_expense_analysis(delete)
        assert deleted == [9001]
        assert "удалена" in delete.answers[-1].lower()

    asyncio.run(scenario())


def test_expense_flow_stops_if_consent_lookup_fails(monkeypatch):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import MemoryStorage
    from aiogram.fsm.storage.base import StorageKey

    def fail_lookup(_):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(commercial, "has_privacy_consent", fail_lookup)
    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=9001, user_id=9001))
    message = FakeMessage("/expenses", FakeBot(), user_id=9001)

    asyncio.run(commercial.start_expense_analysis(message, state))

    assert asyncio.run(state.get_state()) is None
    assert "ввод расходов остановлен" in message.answers[-1].lower()


def test_expense_cancel_clears_draft_without_database_access():
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import MemoryStorage
    from aiogram.fsm.storage.base import StorageKey

    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=9001, user_id=9001))

    async def scenario():
        await state.set_state(commercial.ExpenseAnalysisForm.entering)
        await state.update_data(expense_items=[commercial.ExpenseItem("Еда", 10000)])
        message = FakeMessage("/expenses_cancel", FakeBot(), user_id=9001)
        await commercial.cancel_expense_analysis(message, state)
        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert "черновые данные удалены" in message.answers[-1].lower()

    asyncio.run(scenario())


def test_expense_analysis_is_blocked_without_active_subscription(monkeypatch):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import MemoryStorage
    from aiogram.fsm.storage.base import StorageKey

    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=9001, user_id=9001))
    message = FakeMessage("/expenses", FakeBot(), user_id=9001)

    asyncio.run(commercial.start_expense_analysis(message, state))

    assert asyncio.run(state.get_state()) is None
    assert "доступно в платных тарифах" in message.answers[-1].lower()


def test_expense_analysis_is_blocked_without_current_privacy_consent(monkeypatch):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import MemoryStorage
    from aiogram.fsm.storage.base import StorageKey

    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: False)
    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=9001, user_id=9001))
    message = FakeMessage("/expenses", FakeBot(), user_id=9001)

    asyncio.run(commercial.start_expense_analysis(message, state))

    assert asyncio.run(state.get_state()) is None
    assert "отдельное согласие" in message.answers[-1].lower()


def make_debt_state(user_id=9001):
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


def test_parse_debt_line_converts_rubles_and_percentage_to_canonical_units():
    item = commercial.parse_debt_line("Кредитка | 85000,50 | 5000 | 29,9 | Да")
    assert item.name == "Кредитка"
    assert item.balance_kopecks == 8_500_050
    assert item.minimum_payment_kopecks == 500_000
    assert item.annual_rate_bps == 2_990
    assert item.overdue is True


@pytest.mark.parametrize(
    "value",
    [
        "Кредитка | -1 | 5000 | 29,9 | Да",
        "Кредитка | 85000 | 5000 | 1000,01 | Нет",
        "Кредитка | 85000 | 5000 | - | Иногда",
        "Кредитка | 85000 | 5000 | 29.999 | Нет",
        "Кредитка | 85000 | 5000 | 29,9",
        " | 85000 | 5000 | 29,9 | Нет",
    ],
)
def test_parse_debt_line_rejects_invalid_or_unsafe_values(value):
    with pytest.raises(ValueError):
        commercial.parse_debt_line(value)


def test_debt_plan_wizard_caps_extra_payment_and_clears_temporary_data(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: {"plan": "helper"})

    async def scenario():
        state = make_debt_state()
        await commercial.start_debt_plan(FakeMessage("/debt_plan", FakeBot()), state)
        assert await state.get_state() == commercial.DebtPlanForm.monthly_income.state

        await commercial.collect_debt_income(FakeMessage("100000", FakeBot()), state)
        await commercial.collect_debt_essential(FakeMessage("40000", FakeBot()), state)
        await commercial.collect_debt_fixed_expenses(FakeMessage("10000", FakeBot()), state)
        await commercial.collect_debt_item(
            FakeMessage("Кредитка | 200000 | 10000 | 20 | Нет", FakeBot()), state
        )
        await commercial.finish_debt_entries(FakeMessage("/debt_done", FakeBot()), state)
        await commercial.collect_debt_strategy(FakeMessage("avalanche", FakeBot()), state)
        result_message = FakeMessage("60000", FakeBot())
        await commercial.finish_debt_plan(result_message, state)

        assert await state.get_state() is None
        response = result_message.answers[-1]
        assert "Остаток после обязательных расходов и минимальных платежей: 40 000,00 ₽" in response
        assert "Безопасный предел дополнительного платежа по введённым данным: 40 000,00 ₽" in response
        assert "После такого дополнительного платежа останется: 0,00 ₽" in response

    asyncio.run(scenario())


def test_debt_plan_wizard_fails_closed_without_current_privacy_consent(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: False)
    monkeypatch.setattr(
        commercial, "get_subscription",
        lambda user_id: (_ for _ in ()).throw(AssertionError("subscription must not be checked")),
    )

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.DebtPlanForm.monthly_income)
        message = FakeMessage("100000", FakeBot())
        await commercial.collect_debt_income(message, state)
        assert await state.get_state() is None
        assert "согласие" in message.answers[-1].lower()

    asyncio.run(scenario())


def test_debt_plan_cancel_clears_fsm_without_database_access(monkeypatch):
    monkeypatch.setattr(
        commercial, "has_privacy_consent",
        lambda user_id: (_ for _ in ()).throw(AssertionError("database must not be accessed")),
    )

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.DebtPlanForm.debts)
        message = FakeMessage("/debt_plan_cancel", FakeBot())
        await commercial.cancel_debt_plan(message, state)
        assert await state.get_state() is None
        assert "отменён" in message.answers[-1].lower()

    asyncio.run(scenario())


def test_savings_horizon_parser_accepts_optional_and_bounded_values():
    assert commercial._parse_savings_horizon("нет") is None
    assert commercial._parse_savings_horizon("-") is None
    assert commercial._parse_savings_horizon("12") == 12
    with pytest.raises(ValueError):
        commercial._parse_savings_horizon("0")
    with pytest.raises(ValueError):
        commercial._parse_savings_horizon("1201")
    with pytest.raises(ValueError):
        commercial._parse_savings_horizon("12 месяцев")


def test_savings_plan_wizard_calculates_months_and_required_contribution(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: {"plan": "helper"})

    async def scenario():
        state = make_debt_state()
        await commercial.start_savings_plan(FakeMessage("/savings_plan", FakeBot()), state)
        assert await state.get_state() == commercial.SavingsPlanForm.target.state

        await commercial.collect_savings_target(FakeMessage("100000", FakeBot()), state)
        await commercial.collect_savings_current(FakeMessage("20000", FakeBot()), state)
        await commercial.collect_savings_contribution(FakeMessage("10000", FakeBot()), state)
        result_message = FakeMessage("12", FakeBot())
        await commercial.finish_savings_plan(result_message, state)

        assert await state.get_state() is None
        response = result_message.answers[-1]
        assert "Осталось до цели: 80 000,00 ₽" in response
        assert "ориентировочный срок — 8 мес." in response
        assert "потребуется в среднем 6 666,67 ₽ в месяц" in response
        assert "а не рекомендация откладывать сумму любой ценой" in response.lower()

    asyncio.run(scenario())


def test_savings_plan_rejects_zero_target_without_advancing(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: {"plan": "helper"})

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.SavingsPlanForm.target)
        message = FakeMessage("0", FakeBot())
        await commercial.collect_savings_target(message, state)
        assert await state.get_state() == commercial.SavingsPlanForm.target.state
        assert "больше нуля" in message.answers[-1].lower()
        assert await state.get_data() == {}

    asyncio.run(scenario())


def test_savings_plan_clears_draft_if_subscription_expires_mid_flow(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.SavingsPlanForm.current)
        await state.update_data(target_kopecks=100_000)
        message = FakeMessage("5000", FakeBot())
        await commercial.collect_savings_current(message, state)
        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert "доступно в платных тарифах" in message.answers[-1].lower()

    asyncio.run(scenario())


def test_savings_plan_zero_contribution_does_not_invent_completion_date(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: {"plan": "premium"})

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.SavingsPlanForm.target)
        await commercial.collect_savings_target(FakeMessage("50000", FakeBot()), state)
        await commercial.collect_savings_current(FakeMessage("10000", FakeBot()), state)
        await commercial.collect_savings_contribution(FakeMessage("0", FakeBot()), state)
        result_message = FakeMessage("нет", FakeBot())
        await commercial.finish_savings_plan(result_message, state)
        assert "срок пока нельзя рассчитать" in result_message.answers[-1].lower()
        assert await state.get_state() is None

    asyncio.run(scenario())


def test_savings_plan_fails_closed_without_current_privacy_consent(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: False)
    monkeypatch.setattr(
        commercial, "get_subscription",
        lambda user_id: (_ for _ in ()).throw(AssertionError("subscription must not be checked")),
    )

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.SavingsPlanForm.target)
        message = FakeMessage("100000", FakeBot())
        await commercial.collect_savings_target(message, state)
        assert await state.get_state() is None
        assert "согласие" in message.answers[-1].lower()

    asyncio.run(scenario())


def test_savings_plan_cancel_clears_temporary_data_without_database_access(monkeypatch):
    monkeypatch.setattr(
        commercial, "has_privacy_consent",
        lambda user_id: (_ for _ in ()).throw(AssertionError("database must not be accessed")),
    )

    async def scenario():
        state = make_debt_state()
        await state.set_state(commercial.SavingsPlanForm.monthly_contribution)
        await state.update_data(target_kopecks=100_000, current_kopecks=20_000)
        message = FakeMessage("/savings_plan_cancel", FakeBot())
        await commercial.cancel_savings_plan(message, state)
        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert "отменён" in message.answers[-1].lower()

    asyncio.run(scenario())

@pytest.mark.parametrize(
    "failing_check",
    ["get_subscription", "get_subscription_for_cancellation", "has_accepted_terms"],
)
def test_buy_fails_closed_when_subscription_or_terms_storage_is_unavailable(
    monkeypatch, failing_check
):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")

    def unavailable(*_args):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(commercial, "get_subscription", lambda *_: True)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda *_: True)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(commercial, failing_check, unavailable)

    bot = FakeBot()
    message = FakeMessage("/buy_helper", bot)

    asyncio.run(commercial._buy(message, "helper"))

    assert any("Новый счёт не создан" in answer for answer in message.answers)
    assert not hasattr(bot, "create_invoice_link")

def test_expense_start_clears_previous_fsm_draft_when_paid_access_is_denied(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    state = make_debt_state()

    async def scenario():
        await state.set_state(commercial.DebtPlanForm.monthly_income)
        await state.update_data(income_kopecks=5000000)
        message = FakeMessage("/expenses", FakeBot(), user_id=9001)

        await commercial.start_expense_analysis(message, state)

        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert "доступно в платных тарифах" in message.answers[-1].lower()

    asyncio.run(scenario())



def test_cancel_subscription_fails_closed_when_subscription_storage_is_unavailable(monkeypatch):
    def unavailable(_):
        raise RuntimeError("database unavailable")
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", unavailable)
    bot = FakeBot()
    message = FakeMessage("/cancel_subscription", bot, user_id=9001)

    asyncio.run(commercial.cancel_subscription(message))

    assert bot.cancellations == []
    assert "Автопродление не менялось" in message.answers[-1]


def test_cancel_subscription_does_not_repeat_telegram_call_when_local_finalize_fails(monkeypatch):
    import subscription_cancellation_service as cancellation_service

    subscription = {
        "plan": "helper",
        "expires_at": "2027-01-21T00:00:00+00:00",
        "telegram_charge_id": "original-charge",
        "auto_renew": 1,
    }
    monkeypatch.setattr(
        commercial, "get_subscription_for_cancellation", lambda _: subscription
    )
    calls = []

    async def fail_after_provider(request, *, telegram_call):
        calls.append(request)
        assert await telegram_call(request.user_id, request.initial_charge_id) is True
        raise RuntimeError("database unavailable during local finalize")

    monkeypatch.setattr(
        cancellation_service, "execute_subscription_cancellation", fail_after_provider
    )
    bot = FakeBot(cancellation_result=True)
    message = FakeMessage("/cancel_subscription", bot, user_id=9001)

    asyncio.run(commercial.cancel_subscription(message))

    assert len(calls) == 1
    assert calls[0].user_id == 9001
    assert calls[0].initial_charge_id == "original-charge"
    assert bot.cancellations == [{
        "user_id": 9001,
        "telegram_payment_charge_id": "original-charge",
        "is_canceled": True,
    }]
    assert "Не удалось подтвердить результат отмены" in message.answers[-1]
    assert "Не повторяй команду вслепую" in message.answers[-1]


def test_refund_stops_if_subscription_cancellation_finalization_fails(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="initial-charge",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    calls = []

    async def fail_after_provider(request, *, telegram_call):
        calls.append(request)
        await telegram_call(request.user_id, request.initial_charge_id)
        raise RuntimeError("database unavailable during cancellation finalization")

    fake = SimpleNamespace(
        CancellationActorKind=cancellation_service.CancellationActorKind,
        CancellationRequest=cancellation_service.CancellationRequest,
        CancellationResultStatus=cancellation_service.CancellationResultStatus,
        execute_subscription_cancellation=fail_after_provider,
    )
    monkeypatch.setitem(sys.modules, "subscription_cancellation_service", fake)
    refunds = _stub_refund_service(monkeypatch)
    bot = FakeBot(cancellation_result=True)
    message = FakeMessage("/refund 777 initial-charge", bot, user_id=9001)

    asyncio.run(commercial.admin_refund(message))

    assert len(calls) == 1
    assert bot.cancellations == [{
        "user_id": 777,
        "telegram_payment_charge_id": "initial-charge",
        "is_canceled": True,
    }]
    assert refunds["execute"] == []
    assert bot.refunds == []
    assert any("отмену автопродления" in answer.lower() for answer in message.answers)

def test_ai_pending_queue_command_is_admin_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    called = []
    monkeypatch.setattr(
        commercial, "list_pending_ai_requests",
        lambda **kwargs: called.append(kwargs) or [],
    )
    bot = FakeBot()
    message = FakeMessage("/ai_requests_pending", bot, user_id=9002)

    asyncio.run(commercial.admin_ai_requests_pending(message))

    assert message.answers == ["Команда доступна только администратору."]
    assert called == []


def test_ai_pending_queue_command_shows_read_only_reservations(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    rows = [
        {
            "request_id": "request-123",
            "user_id": 777,
            "period": "2026-12",
            "reserve_kopecks": 125,
            "created_at": "2026-12-22T12:00:00+00:00",
        }
    ]
    called = []
    monkeypatch.setattr(
        commercial, "list_pending_ai_requests",
        lambda **kwargs: called.append(kwargs) or rows,
    )
    bot = FakeBot()
    message = FakeMessage("/ai_requests_pending", bot, user_id=9001)

    asyncio.run(commercial.admin_ai_requests_pending(message))

    assert called == [{"limit": 100}]
    assert len(message.answers) == 1
    assert "request-123" in message.answers[0]
    assert "1.25 ₽" in message.answers[0]
    assert "только для чтения" in message.answers[0]
    assert "Не освобождай резерв" in message.answers[0]


def test_ai_pending_queue_command_fails_closed_on_storage_error(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")

    def fail_read(**kwargs):        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(commercial, "list_pending_ai_requests", fail_read)
    bot = FakeBot()
    message = FakeMessage("/ai_requests_pending", bot, user_id=9001)

    asyncio.run(commercial.admin_ai_requests_pending(message))

    assert len(message.answers) == 1
    assert "Данные не изменены" in message.answers[0]


def test_ai_request_review_command_prepares_exact_request_for_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    called=[]
    row={"request_id":"req-1","user_id":777,"period":"2026-12","reserve_kopecks":75}
    monkeypatch.setattr(commercial,"prepare_ai_request_reconciliation",
                        lambda request_id,admin_id: called.append((request_id,admin_id)) or row)
    message=FakeMessage("/ai_request_review req-1",FakeBot(),user_id=9001)
    asyncio.run(commercial.admin_prepare_ai_request_review(message))
    assert called == [("req-1",9001)]
    assert "confirm_ai_request" in message.answers[0]
    assert "0.75 ₽" in message.answers[0]
    assert "операторское подтверждение" in message.answers[0].lower()
    assert "независим" in message.answers[0].lower()


def test_ai_request_review_and_confirmation_are_admin_only(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID","9001")
    calls=[]
    monkeypatch.setattr(commercial,"prepare_ai_request_reconciliation",
                        lambda *args: calls.append("prepare"))
    monkeypatch.setattr(commercial,"claim_ai_request_reconciliation",
                        lambda *args: calls.append("claim"))
    first=FakeMessage("/ai_request_review req-2",FakeBot(),user_id=9002)
    second=FakeMessage("/confirm_ai_request req-2 failed",FakeBot(),user_id=9002)
    asyncio.run(commercial.admin_prepare_ai_request_review(first))
    asyncio.run(commercial.admin_confirm_ai_request_review(second))
    assert first.answers == ["Команда доступна только администратору."]
    assert second.answers == ["Команда доступна только администратору."]
    assert calls == []


def test_ai_request_confirmation_applies_operator_attested_failure_once(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID","9001")
    calls=[]
    monkeypatch.setattr(commercial,"claim_ai_request_reconciliation",
                        lambda *args: calls.append(("claim",args)) or True)
    monkeypatch.setattr(commercial,"reconcile_ai_request",
                        lambda *args: calls.append(("reconcile",args)) or True)
    message=FakeMessage("/confirm_ai_request req-3 failed",FakeBot(),user_id=9001)
    asyncio.run(commercial.admin_confirm_ai_request_review(message))
    assert [item[0] for item in calls] == ["claim","reconcile"]
    assert "ровно один раз" in message.answers[0]
    assert "операторское подтверждение" in message.answers[0].lower()
    assert "provider" not in message.answers[0].lower()


def test_ai_request_confirmation_rejects_negative_usage_before_claim(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID","9001")
    calls=[]
    monkeypatch.setattr(commercial,"claim_ai_request_reconciliation",
                        lambda *args: calls.append(args) or True)
    message=FakeMessage("/confirm_ai_request req-4 settled -1 0 0",FakeBot(),user_id=9001)
    asyncio.run(commercial.admin_confirm_ai_request_review(message))
    assert calls == []
    assert "отрицательными" in message.answers[0]



@pytest.mark.asyncio
async def test_plans_show_purchase_buttons_only_for_configured_prices(monkeypatch):
    monkeypatch.setenv("PLAN_HELPER_STARS", "299")
    monkeypatch.delenv("PLAN_PREMIUM_STARS", raising=False)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: None)
    message = FakeMessage("/plans", FakeBot(), user_id=9001)

    await commercial.plans(message)

    assert "Помощник — 299 ⭐ / 30 дней" in message.answers[0]
    assert "Премиум — цена ещё не настроена" in message.answers[0]
    markup = message.answer_kwargs[0]["reply_markup"]
    assert len(markup.inline_keyboard) == 1
    assert markup.inline_keyboard[0][0].callback_data == "buy:helper"


@pytest.mark.asyncio
async def test_tariff_callback_uses_clicking_user_identity(monkeypatch):
    calls = []

    async def fake_buy(message, plan, user_id=None):
        calls.append((message, plan, user_id))

    monkeypatch.setattr(commercial, "_buy", fake_buy)
    monkeypatch.setattr(commercial, "Message", FakeMessage)
    message = FakeMessage("/plans", FakeBot(), user_id=1)
    message.chat = SimpleNamespace(type="private", id=9002)

    class Query:
        data = "buy:premium"
        from_user = SimpleNamespace(id=9002)

        def __init__(self):
            self.message = message
            self.answered = False

        async def answer(self, *args, **kwargs):
            self.answered = True

    query = Query()
    await commercial.buy_plan_callback(query)

    assert query.answered is True
    assert calls == [(message, "premium", 9002)]


@pytest.mark.asyncio
async def test_accept_terms_command_only_shows_explicit_confirmation_button(monkeypatch):
    accepted = []
    monkeypatch.setattr(commercial, "accept_terms", lambda user_id, version: accepted.append((user_id, version)))
    message = FakeMessage("/accept_terms", FakeBot(), user_id=9010)

    await commercial.accept_terms_handler(message)

    assert accepted == []
    assert "Чтобы подтвердить ознакомление" in message.answers[0]
    markup = message.answer_kwargs[0]["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "accept_terms"


@pytest.mark.asyncio
async def test_terms_callback_records_acceptance_only_after_button_press(monkeypatch):
    accepted = []
    monkeypatch.setattr(commercial, "accept_terms", lambda user_id, version: accepted.append((user_id, version)))
    message = FakeMessage("/terms", FakeBot(), user_id=1)
    message.chat = SimpleNamespace(type="private", id=9011)

    class Query:
        data = "accept_terms"
        from_user = SimpleNamespace(id=9011)

        def __init__(self):
            self.message = message
            self.answers = []

        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

    query = Query()
    await commercial.accept_terms_callback(query)

    assert accepted == [(9011, commercial.TERMS_VERSION)]
    assert query.answers[0][0] == ("Подтверждение сохранено.",)
    assert "Подтверждение ознакомления" in message.answers[0]



@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type,chat_id", [("group", -100123), ("supergroup", -100456), ("private", 9013)])
async def test_terms_callback_rejects_non_private_or_foreign_chat(monkeypatch, chat_type, chat_id):
    accepted = []
    monkeypatch.setattr(commercial, "accept_terms", lambda user_id, version: accepted.append((user_id, version)))
    message = FakeMessage("/terms", FakeBot(), user_id=1)
    message.chat = SimpleNamespace(type=chat_type, id=chat_id)

    class Query:
        data = "accept_terms"
        from_user = SimpleNamespace(id=9012)

        def __init__(self):
            self.message = message
            self.answers = []

        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

    query = Query()
    await commercial.accept_terms_callback(query)

    assert accepted == []
    assert query.answers
    assert "личном чате" in query.answers[0][0][0]


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type,chat_id", [("group", -100123), ("supergroup", -100456), ("private", 9013)])
async def test_buy_callback_rejects_non_private_or_foreign_chat(monkeypatch, chat_type, chat_id):
    calls = []
    monkeypatch.setattr(commercial, "_buy", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setattr(commercial, "Message", FakeMessage)
    message = FakeMessage("/plans", FakeBot(), user_id=1)
    message.chat = SimpleNamespace(type=chat_type, id=chat_id)

    class Query:
        data = "buy:premium"
        from_user = SimpleNamespace(id=9012)

        def __init__(self):
            self.message = message
            self.answers = []

        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

    query = Query()
    await commercial.buy_plan_callback(query)

    assert calls == []
    assert query.answers
    assert "личном чате" in query.answers[0][0][0]


@pytest.mark.asyncio
async def test_terms_callback_fails_closed_when_acceptance_storage_fails(monkeypatch):
    def fail(*args):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(commercial, "accept_terms", fail)
    message = FakeMessage("/terms", FakeBot(), user_id=1)
    message.chat = SimpleNamespace(type="private", id=9012)

    class Query:
        data = "accept_terms"
        from_user = SimpleNamespace(id=9012)

        def __init__(self):
            self.message = message
            self.answers = []

        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

    query = Query()
    await commercial.accept_terms_callback(query)

    assert query.answers[0][1]["show_alert"] is True
    assert "Подтверждение ознакомления" not in "".join(message.answers)


@pytest.mark.asyncio
async def test_ai_request_fails_closed_for_unknown_subscription_plan(monkeypatch):
    from contextlib import nullcontext

    profile_reads = []
    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(lock_authorization_fence=lambda user_id: None),
        privacy_consent=SimpleNamespace(
            authorize_sensitive_data_delivery=lambda **kwargs: True,
        ),
        ai_consent=SimpleNamespace(has_ai_consent=lambda **kwargs: True),
        paid_followup=SimpleNamespace(
            get_progress_snapshot=lambda **kwargs: SimpleNamespace(plan="legacy_unknown"),
        ),
        diagnostic_progress=SimpleNamespace(
            get_completed_profile=lambda **kwargs: profile_reads.append(kwargs),
        ),
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)
    message = FakeMessage("/ask вопрос", FakeBot(), user_id=9013)

    await commercial.ask_ai(message)

    assert "не удалось подтвердить тариф" in message.answers[-1].lower()
    assert profile_reads == []

def test_calendar_command_shows_weekly_tasks_and_progress(monkeypatch):
    from datetime import datetime, timedelta, timezone

    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial, "get_subscription", lambda _: {"status": "active"})
    monkeypatch.setattr(commercial, "_require_paid_followup", lambda *args, **kwargs: asyncio.sleep(0, result=True))
    tasks = (
        SimpleNamespace(
            task_id="task-a", title="Составить бюджет",
            due_at=(start + timedelta(days=2)).isoformat(),
            status="done", completed_at=(start + timedelta(days=1)).isoformat(),
            created_at=start.isoformat(),
        ),
        SimpleNamespace(
            task_id="task-b", title="Проверить расходы",
            due_at=(start + timedelta(days=9)).isoformat(),
            status="open", completed_at=None, created_at=start.isoformat(),
        ),
    )
    _install_paid_followup_uow(
        monkeypatch,
        rebalance_overdue_tasks=lambda **kwargs: 0,
        get_plan_calendar=lambda **kwargs: tasks,
    )
    monkeypatch.setattr(commercial, "utc_now", lambda: start + timedelta(days=3))
    message = FakeMessage("/calendar", FakeBot())

    asyncio.run(commercial.show_plan_calendar(message))

    output = "\\n".join(message.answers)
    assert "КАЛЕНДАРЬ ФИНАНСОВОГО СОПРОВОЖДЕНИЯ" in output
    assert "выполнено: 1" in output
    assert "НЕДЕЛЯ 1" in output
    assert "НЕДЕЛЯ 2" in output
    assert "Составить бюджет" in output
    assert "Проверить расходы" in output


def test_plan_history_command_displays_previous_plan_completion(monkeypatch):
    monkeypatch.setattr(commercial, "_require_paid_followup", lambda *args, **kwargs: asyncio.sleep(0, result=True))
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial,
        "get_plan_history_with_consent",
        lambda user_id, limit: [
            SimpleNamespace(
                created_at="2026-12-01T10:00:00+00:00",
                total=5, completed=3,
                first_due_at="2026-12-02T10:00:00+00:00",
                last_due_at="2026-12-31T10:00:00+00:00",
                next_revision_source="diagnostic_refresh",
                revised_at="2026-12-23T10:00:00+00:00",
                previous_open_count=2, previous_done_count=3, new_task_count=4,
                diagnostic_income_kopecks=None, diagnostic_balance_kopecks=None,
                diagnostic_recorded_at=None, diagnostic_debt_ratio=None,
                diagnostic_reserve_months=None, diagnostic_risk_level=None,
            )
        ],
    )
    message = FakeMessage("/plan_history", FakeBot())

    asyncio.run(commercial.show_plan_history(message))

    output = "\\n".join(message.answers)
    assert "ИСТОРИЯ ПЛАНОВ СОПРОВОЖДЕНИЯ" in output
    assert "01.12.2026" in output
    assert "3/5" in output
    assert "новая финансовая диагностика" in output.lower()
    assert "2 открытых, 3 выполненных" in output.lower()
    assert "в новой версии создано 4 задач" in output.lower()
    assert "/plan_archive" in output
    assert "повторная диагностика создаёт новый план" in output.lower()


def test_plan_archive_command_lists_unfinished_tasks_and_transfer_instruction(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial, "get_archived_open_tasks_with_consent",
        lambda user_id, limit: (SimpleNamespace(
            task_id="a" * 32, title="Сверить расходы",
            due_at="2026-12-20T10:00:00+00:00",
        ),),
    )
    message = FakeMessage("/plan_archive", FakeBot(), user_id=9001)

    asyncio.run(commercial.show_archived_plan_tasks(message))

    output = "\\\\n".join(message.answers)
    assert "АРХИВ НЕЗАВЕРШЁННЫХ ЗАДАЧ" in output
    assert "Сверить расходы" in output
    assert "/carry_task " + "a" * 32 + " 7" in output


def test_plan_archive_command_handles_corrupt_legacy_due_date(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial, "get_archived_open_tasks_with_consent",
        lambda user_id, limit: (SimpleNamespace(
            task_id="c" * 32, title="Сверить расходы", due_at="not-a-date",
        ),),
    )
    message = FakeMessage("/plan_archive", FakeBot(), user_id=9001)

    asyncio.run(commercial.show_archived_plan_tasks(message))

    assert "дата не распознана" in message.answers[-1]
    assert "/carry_task " + "c" * 32 + " 7" in message.answers[-1]


def test_carry_archived_task_command_requires_user_selected_days(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    carried = []
    _install_paid_followup_uow(
        monkeypatch,
        carry_forward_archived_task=lambda **kwargs: carried.append(kwargs) or "b" * 32,
    )
    fixed_now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial, "utc_now", lambda: fixed_now)
    message = FakeMessage("/carry_task " + "a" * 32 + " 7", FakeBot(), user_id=9001)

    asyncio.run(commercial.carry_archived_task(message))

    assert carried == [{
        "user_id": 9001,
        "task_id": "a" * 32,
        "days_from_today": 7,
        "privacy_version": commercial.PRIVACY_NOTICE_VERSION,
        "now": fixed_now,
    }]
    assert "Задача добавлена в текущий план" in message.answers[-1]
    assert "30.12.2026" in message.answers[-1]


def test_carry_archived_task_command_rejects_invalid_days_without_mutation(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    carried = []
    message = FakeMessage("/carry_task " + "a" * 32 + " 31", FakeBot(), user_id=9001)

    asyncio.run(commercial.carry_archived_task(message))

    assert carried == []
    assert any("от 1 до 30 дней" in answer for answer in message.answers)


def test_calendar_command_fails_closed_when_subscription_is_inactive(monkeypatch):
    manager_reads = []
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda _: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda _: None)

    def unexpected_uow():
        manager_reads.append("opened")
        raise AssertionError("calendar UoW must not open without paid access")

    monkeypatch.setattr(commercial, "_user_data_transaction_manager", unexpected_uow)
    message = FakeMessage("/calendar", FakeBot())

    asyncio.run(commercial.show_plan_calendar(message))

    assert manager_reads == []
    assert any("платных тарифах" in answer for answer in message.answers)

def test_reschedule_command_moves_only_requested_task(monkeypatch):
    moved = []
    monkeypatch.setattr(commercial, "get_subscription", lambda _: {"status": "active"})
    _install_paid_followup_uow(
        monkeypatch,
        reschedule_task=lambda **kwargs: moved.append(kwargs) or True,
    )
    message = FakeMessage("/reschedule task-123 7", FakeBot())

    asyncio.run(commercial.reschedule_plan_task(message))

    assert len(moved) == 1
    assert moved[0]["user_id"] == 9001
    assert moved[0]["task_id"] == "task-123"
    assert moved[0]["days_from_today"] == 7
    assert moved[0]["privacy_version"] == commercial.PRIVACY_NOTICE_VERSION
    assert isinstance(moved[0]["now"], datetime)
    assert any("перенесён на 7 дн." in answer for answer in message.answers)


def test_reschedule_command_rejects_out_of_range_days_without_mutation(monkeypatch):
    moved = []
    monkeypatch.setattr(commercial, "get_subscription", lambda _: {"status": "active"})
    message = FakeMessage("/reschedule task-123 31", FakeBot())

    asyncio.run(commercial.reschedule_plan_task(message))

    assert moved == []
    assert any("от 1 до 30 дней" in answer for answer in message.answers)



def test_reminders_interval_command_persists_paid_user_preference(monkeypatch):
    async def allow_paid(*args):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    intervals = []
    monkeypatch.setattr(
        commercial, "update_reminder_settings_uow",
        lambda user_id, **kwargs: intervals.append((user_id, kwargs)) or {"ok": True},
    )
    message = FakeMessage("/reminders interval 72", FakeBot(), user_id=9123)
    asyncio.run(commercial.reminders(message))
    assert intervals == [(9123, {"interval_hours": 72})]
    assert any("72" in answer for answer in message.answers)


def test_reminders_interval_command_rejects_unsupported_value_without_write(monkeypatch):
    async def allow_paid(*args):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    writes = []
    monkeypatch.setattr(
        commercial, "update_reminder_settings_uow",
        lambda user_id, **kwargs: writes.append((user_id, kwargs)) or {"ok": True},
    )
    message = FakeMessage("/reminders interval 36", FakeBot(), user_id=9124)
    asyncio.run(commercial.reminders(message))
    assert writes == []
    assert any("24, 48, 72 или 168" in answer for answer in message.answers)


def test_reminders_time_and_timezone_commands_update_paid_user_schedule(monkeypatch):
    async def allow_paid(*args):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    times, zones = [], []
    monkeypatch.setattr(
        commercial, "update_reminder_settings_uow",
        lambda user_id, **kwargs: (
            times.append((user_id, kwargs["daily_time"])) if "daily_time" in kwargs
            else zones.append((user_id, kwargs["timezone_name"]))
        ) or {"ok": True},
    )
    time_message = FakeMessage("/reminders time 08:45", FakeBot(), user_id=9125)
    zone_message = FakeMessage("/reminders timezone Europe/Riga", FakeBot(), user_id=9125)
    asyncio.run(commercial.reminders(time_message))
    asyncio.run(commercial.reminders(zone_message))
    assert times == [(9125, "08:45")]
    assert zones == [(9125, "Europe/Riga")]




def test_telegram_plan_pagination_keeps_every_task_id_and_respects_limit():
    blocks = ["ПЛАН ДЕЙСТВИЙ"]
    expected_ids = []
    for index in range(10):
        task_id = f"task-{index:02d}"
        expected_ids.append(task_id)
        blocks.append(f"{index + 1}. " + ("Длинное описание задачи. " * 22) + f"\nID: {task_id}")
    pages = commercial._paginate_telegram_blocks(blocks, limit=900)

    assert len(pages) > 1
    assert all(len(page) <= 900 for page in pages)
    joined = "\n".join(pages)
    for task_id in expected_ids:
        assert joined.count(task_id) == 1
    for index in range(10):
        # The task title and its actionable ID remain in the same page.
        task_id = f"task-{index:02d}"
        page = next(page for page in pages if task_id in page)
        assert f"{index + 1}. Длинное описание задачи." in page


def test_telegram_pagination_splits_unexpectedly_large_single_block():
    pages = commercial._paginate_telegram_blocks(["x" * 2500], limit=900)
    assert [len(page) for page in pages] == [900, 900, 700]
    assert "".join(pages) == "x" * 2500


@pytest.mark.parametrize(
    ("title", "expected_text"),
    [
        ("Контрольная точка 30 дней: пересмотри бюджет", "Пересмотри бюджет и расходы"),
        ("Контрольная точка 60 дней: проверь долги", "Сверь динамику долгов"),
        ("Контрольная точка 90 дней: повтори диагностику", "повторная финансовая диагностика"),
    ],
)
def test_done_command_provides_checkpoint_specific_next_step(monkeypatch, title, expected_text):
    calls = _install_paid_task_completion(
        monkeypatch,
        SimpleNamespace(
            task_title=title,
            done=4,
            total=15,
            adjusted_count=0,
        ),
    )
    message = FakeMessage("/done checkpoint-task", FakeBot(), user_id=9001)

    asyncio.run(commercial.mark_task_done(message))

    assert len(calls) == 1
    assert calls[0]["user_id"] == 9001
    assert calls[0]["task_id"] == "checkpoint-task"
    assert calls[0]["privacy_version"] == commercial.PRIVACY_NOTICE_VERSION
    assert isinstance(calls[0]["now"], datetime)
    assert expected_text.casefold() in message.answers[-1].casefold()
    assert "4/15" in message.answers[-1]
    if "90 дней" in title:
        assert "/plan_history" in message.answers[-1]


def test_action_plan_checkpoints_match_subscription_horizon():
    diagnostic_actions = ["Составить бюджет", "Проверить обязательные расходы"]

    free_titles = bot_module.build_action_plan_titles(diagnostic_actions, None)
    helper_titles = bot_module.build_action_plan_titles(
        diagnostic_actions, {"plan": "helper"}
    )
    premium_titles = bot_module.build_action_plan_titles(
        diagnostic_actions, {"plan": "premium"}
    )

    assert free_titles == diagnostic_actions
    assert helper_titles[:2] == diagnostic_actions
    assert len(helper_titles) == 3
    assert "Контрольная точка 30 дней:" in helper_titles[-1]
    assert premium_titles[:2] == diagnostic_actions
    assert len(premium_titles) == 5
    assert [title.split(":", 1)[0] for title in premium_titles[2:]] == [
        "Контрольная точка 30 дней",
        "Контрольная точка 60 дней",
        "Контрольная точка 90 дней",
    ]


def test_first_diagnostic_comparison_has_no_false_previous_period():
    text = bot_module.format_diagnostic_comparison([
        {
            "income_kopecks": 10000000,
            "balance_kopecks": 4500000,
            "debt_ratio": "0.15",
            "reserve_months": "1.2",
            "risk_level": "low",
        }
    ])
    assert "первая сохранённая диагностика" in text


def test_repeat_diagnostic_comparison_reports_direction_and_percentage_points():
    previous = {
        "income_kopecks": 10000000,
        "balance_kopecks": -3500000,
        "debt_ratio": "0.50",
        "reserve_months": "0.2",
        "risk_level": "high",
    }
    current = {
        "income_kopecks": 11000000,
        "balance_kopecks": 1500000,
        "debt_ratio": "0.35",
        "reserve_months": "1.1",
        "risk_level": "medium",
    }
    text = bot_module.format_diagnostic_comparison([current, previous])
    assert "положительная динамика денежного баланса" in text
    assert "15.0 п.п. снижение; положительная динамика" in text
    assert "0.9 мес. рост; положительная динамика" in text
    assert "средний → высокий" not in text
    assert "высокий → средний (улучшение)" in text
    assert "не подтверждает движение денег" in text


def test_repeat_diagnostic_comparison_marks_missing_metrics_as_unavailable():
    previous = {
        "income_kopecks": 10000000,
        "balance_kopecks": 0,
        "debt_ratio": None,
        "reserve_months": None,
        "risk_level": "medium",
    }
    current = {
        "income_kopecks": 10000000,
        "balance_kopecks": 0,
        "debt_ratio": None,
        "reserve_months": None,
        "risk_level": "medium",
    }
    text = bot_module.format_diagnostic_comparison([current, previous])
    assert text.count("недостаточно сопоставимых данных") == 2
    assert "без изменений" in text


def test_financial_history_requires_current_privacy_consent(monkeypatch):
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: False)
    monkeypatch.setattr(
        bot_module, "get_financial_snapshots",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("history must not be read")),
    )
    message = FakeMessage("/financial_history", FakeBot(), user_id=9001)

    asyncio.run(bot_module.cmd_financial_history(message))

    assert "действующее согласие" in message.answers[-1].lower()


def test_financial_history_formats_saved_snapshots(monkeypatch):
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(
        bot_module, "get_financial_snapshots",
        lambda user_id, limit: [
            {
                "recorded_at": "2026-12-23T09:00:00+00:00",
                "income_kopecks": 10000000,
                "balance_kopecks": 2500000,
                "debt_ratio": "0.25",
                "reserve_months": "1.5",
                "risk_level": "low",
            },
            {
                "recorded_at": "2026-12-01T09:00:00+00:00",
                "income_kopecks": 9000000,
                "balance_kopecks": -1000000,
                "debt_ratio": None,
                "reserve_months": None,
                "risk_level": "high",
            },
        ],
    )
    message = FakeMessage("/financial_history", FakeBot(), user_id=9001)

    asyncio.run(bot_module.cmd_financial_history(message))

    response = message.answers[-1]
    assert "ИСТОРИЯ ФИНАНСОВЫХ ПОКАЗАТЕЛЕЙ" in response
    assert "23.12.2026" in response
    assert "Баланс: 25 000 ₽/мес." in response
    assert "Долговая нагрузка: 25%" in response
    assert "резерв: 1.5 мес." in response
    assert "не банковская выписка" in response



def test_task_history_command_shows_owned_schedule_changes(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial,
        "get_task_schedule_history_with_consent",
        lambda user_id, task_id: SimpleNamespace(
            title="Проверить бюджет", status="open",
            due_at="2026-12-30T12:00:00+00:00",
            events=(SimpleNamespace(
                old_due_at="2026-12-23T12:00:00+00:00",
                new_due_at="2026-12-25T12:00:00+00:00",
                source="manual",
                created_at="2026-12-23T12:00:00+00:00",
            ),),
        ),
    )
    message = FakeMessage("/task_history " + "a" * 32, FakeBot())

    asyncio.run(commercial.show_task_schedule_history(message))

    assert any("История сроков: Проверить бюджет" in answer for answer in message.answers)
    assert any("23.12.2026 — перенос по просьбе пользователя: 23.12.2026 → 25.12.2026" in answer for answer in message.answers)



def test_financial_snapshot_comparison_reports_all_comparable_metrics():
    latest = {
        "income_kopecks": 12_000_000,
        "balance_kopecks": 3_000_000,
        "debt_ratio": "0.20",
        "reserve_months": "2.5",
        "risk_level": "low",
    }
    previous = {
        "income_kopecks": 10_000_000,
        "balance_kopecks": 2_000_000,
        "debt_ratio": "0.30",
        "reserve_months": "1.0",
        "risk_level": "medium",
    }

    lines = commercial._format_financial_snapshot_comparison(latest, previous)

    assert "Доход: увеличился на 20,000.00 ₽/мес." in lines
    assert "Месячный баланс: увеличился на 10,000.00 ₽/мес." in lines
    assert "Долговая нагрузка снизилась на 10.0 п.п." in lines
    assert "Финансовый резерв увеличился на 1.5 мес." in lines
    assert "Уровень риска по диагностике изменился: medium → low." in lines
    assert any("не устанавливает причины" in line for line in lines)


def test_financial_snapshot_comparison_does_not_invent_missing_metrics():
    latest = {
        "income_kopecks": 10_000_000,
        "balance_kopecks": 500_000,
        "debt_ratio": None,
        "reserve_months": None,
        "risk_level": "medium",
    }
    previous = {
        "income_kopecks": 10_000_000,
        "balance_kopecks": 0,
        "debt_ratio": None,
        "reserve_months": None,
        "risk_level": "medium",
    }

    lines = commercial._format_financial_snapshot_comparison(latest, previous)

    assert "Доход: без изменений." in lines
    assert "Месячный баланс: увеличился на 5,000.00 ₽/мес." in lines
    assert not any("Долговая нагрузка" in line for line in lines)
    assert not any("Финансовый резерв" in line for line in lines)
    assert not any("Уровень риска" in line for line in lines)



def test_progress_repeated_reschedule_warning_includes_actionable_task_id(monkeypatch):
    _install_paid_progress_snapshot(
        monkeypatch,
        SimpleNamespace(
            done=1,
            total=2,
            financial_snapshots=(),
            completed_on_time=1,
            completed_late=0,
            open_overdue=1,
            repeated_tasks=(("a" * 32, "Сверить расходы", 2),),
            average_late_days=0.0,
        ),
    )
    message = FakeMessage("/progress", FakeBot())

    asyncio.run(commercial.show_progress(message))

    output = "\\n".join(message.answers)
    assert "Сверить расходы" in output
    assert "переносов: 2" in output
    assert "ID: " + "a" * 32 in output
    assert "/task_history ID" in output



def test_financial_snapshot_comparison_accepts_sqlite_style_rows():
    class Row:
        def __init__(self, values):
            self.values = values

        def __getitem__(self, key):
            return self.values[key]

    latest = Row({
        "income_kopecks": 11_000_000,
        "balance_kopecks": 1_000_000,
        "debt_ratio": "0.25",
        "reserve_months": "2",
        "risk_level": "medium",
    })
    previous = Row({
        "income_kopecks": 10_000_000,
        "balance_kopecks": 500_000,
        "debt_ratio": "0.30",
        "reserve_months": "1",
        "risk_level": "high",
    })

    lines = commercial._format_financial_snapshot_comparison(latest, previous)

    assert "Доход: увеличился на 10,000.00 ₽/мес." in lines
    assert "Долговая нагрузка снизилась на 5.0 п.п." in lines
    assert "Финансовый резерв увеличился на 1.0 мес." in lines



def test_financial_snapshot_comparison_recommends_refresh_when_metrics_move_adversely():
    latest = {
        "income_kopecks": 9_000_000,
        "balance_kopecks": -1_000_000,
        "debt_ratio": "0.55",
        "reserve_months": "0.2",
        "risk_level": "high",
    }
    previous = {
        "income_kopecks": 10_000_000,
        "balance_kopecks": 500_000,
        "debt_ratio": "0.40",
        "reserve_months": "1.0",
        "risk_level": "medium",
    }

    lines = commercial._format_financial_snapshot_comparison(latest, previous)

    warning = next(line for line in lines if "В неблагоприятную сторону изменились" in line)
    assert "месячный баланс" in warning
    assert "долговая нагрузка" in warning
    assert "финансовый резерв" in warning
    assert "уровень риска" in warning
    assert "/start" in warning
    assert "Действующий план автоматически не меняется." in warning



def test_plan_history_displays_original_financial_snapshot(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial,
        "get_plan_history_with_consent",
        lambda user_id, limit: [SimpleNamespace(
            plan_id="plan-1",
            created_at="2026-12-01T12:00:00+00:00",
            total=3, completed=1,
            next_revision_source="diagnostic_refresh",
            revised_at="2026-12-23T12:00:00+00:00",
            previous_open_count=2, previous_done_count=1, new_task_count=4,
            diagnostic_recorded_at="2026-12-01T12:00:00+00:00",
            diagnostic_snapshot_id="snapshot-1",
            diagnostic_income_kopecks=8_000_000,
            diagnostic_balance_kopecks=1_500_000,
            diagnostic_debt_ratio="0.25",
            diagnostic_reserve_months="2.0",
            diagnostic_risk_level="medium",
        )],
    )
    message = FakeMessage("/plan_history", FakeBot())

    asyncio.run(commercial.show_plan_history(message))

    output = "\\n".join(message.answers)
    assert "доход 80,000.00 ₽/мес." in output
    assert "баланс 15,000.00 ₽/мес." in output
    assert "Долговая нагрузка: 25.0%." in output
    assert "Финансовый резерв: 2.0 мес." in output
    assert "Уровень риска: medium." in output



def test_plan_history_command_supports_legacy_rows_without_diagnostic_links(monkeypatch):
    async def allow_paid(*args, **kwargs):
        return True

    monkeypatch.setattr(commercial, "_require_paid_followup", allow_paid)
    monkeypatch.setattr(commercial, "authorize_sensitive_data_delivery", lambda _: True)
    monkeypatch.setattr(
        commercial,
        "get_plan_history_with_consent",
        lambda user_id, limit: [SimpleNamespace(
            plan_id="legacy-plan",
            created_at="2026-11-15T09:30:00+00:00",
            total=4, completed=2,
            next_revision_source=None, revised_at=None,
            previous_open_count=0, previous_done_count=0, new_task_count=0,
            diagnostic_income_kopecks=None, diagnostic_balance_kopecks=None,
            diagnostic_recorded_at=None, diagnostic_debt_ratio=None,
            diagnostic_reserve_months=None, diagnostic_risk_level=None,
        )],
    )
    message = FakeMessage("/plan_history", FakeBot())

    asyncio.run(commercial.show_plan_history(message))

    output = "\\n".join(message.answers)
    assert "15.11.2026" in output
    assert "2/4" in output
    assert "Исходная диагностика" not in output
    assert "Уровень риска" not in output


def test_external_operations_queue_is_admin_only_read_only_and_redacted(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "list_unresolved_external_operations",
        lambda limit: calls.append(limit) or {
            "count": 1,
            "limit": limit,
            "items": [{
                "operation_id": "opaque-operation-uuid",
                "domain": "payment",
                "operation_type": "create_invoice",
                "provider": "telegram",
                "status": "unknown",
                "created_at": "2026-12-27T00:00:00+00:00",
                "updated_at": "2026-12-27T00:05:00+00:00",
            }],
        },
    )
    denied = FakeMessage("/ops_external_pending", FakeBot(), user_id=9002)
    asyncio.run(commercial.admin_external_operations_pending(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    admin = FakeMessage("/ops_external_pending", FakeBot(), user_id=9001)
    asyncio.run(commercial.admin_external_operations_pending(admin))
    output = "\n".join(admin.answers)
    assert calls == [50]
    assert "EXTERNAL OPERATIONS" in output
    assert "UNKNOWN" in output
    assert "opaque-operation-uuid" in output
    assert "create_invoice" in output
    assert "Telegram user ID" not in output
    assert "123456" not in output
    assert "payload" not in output.lower()
    assert admin.bot.cancellations == [] and admin.bot.refunds == []


def test_ops_status_is_admin_only_and_does_not_expose_queue_identifiers(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    calls = []
    monkeypatch.setattr(
        commercial,
        "get_operational_queue_summary",
        lambda: calls.append("read") or [
            {"queue": "payment_events", "count": 2, "oldest_at": "2026-12-23T00:00:00+00:00"},
            {"queue": "refunds_pending", "count": 0, "oldest_at": None},
        ],
    )
    bot = FakeBot()
    denied = FakeMessage("/ops_status", bot, user_id=9002)
    asyncio.run(commercial.admin_ops_status(denied))
    assert "только администратору" in denied.answers[0]
    assert calls == []

    admin = FakeMessage("/ops_status", bot, user_id=9001)
    asyncio.run(commercial.admin_ops_status(admin))
    output = "\n".join(admin.answers)
    assert calls == ["read"]
    assert "ОПЕРАЦИОННЫЙ СТАТУС" in output
    assert "События Telegram Payments: 2" in output
    assert "Возвраты с неопределённым исходом: 0" in output
    assert "Charge ID" not in output
    assert "Telegram user ID" not in output
    assert "ops-charge" not in output
    assert bot.cancellations == [] and bot.refunds == []



@pytest.mark.parametrize("t1_result", ["conflict", "error"])
def test_subscription_handler_does_not_run_t2_when_t1_conflicts_or_fails(
    monkeypatch, t1_result,
):
    calls = []

    def record_update(**kwargs):
        calls.append(("record", kwargs))
        if t1_result == "error":
            raise RuntimeError("temporary T1 storage failure")
        return "conflict"

    monkeypatch.setattr(commercial, "record_subscription_update", record_update)
    monkeypatch.setattr(
        commercial,
        "apply_subscription_update",
        lambda **kwargs: calls.append(("apply", kwargs)) or "processed",
    )
    monkeypatch.setattr(
        commercial,
        "reconcile_canceled_subscription_operation",
        lambda **kwargs: calls.append(("reconcile", kwargs)) or "reconciled",
    )

    event = SimpleNamespace(
        state="canceled",
        invoice_payload="invoice-123",
        user=SimpleNamespace(id=9001),
    )
    asyncio.run(
        commercial.subscription_updated(
            event, SimpleNamespace(update_id=601), SimpleNamespace(id=123456),
        )
    )

    assert [call[0] for call in calls] == ["record"]


def test_subscription_handler_retries_t2_after_duplicate_t1_receipt(monkeypatch):
    calls = []
    record_results = iter(("inserted", "duplicate"))

    def record_update(**kwargs):
        calls.append(("record", kwargs))
        return next(record_results)

    apply_results = iter(("processed", "already_processed"))

    def apply_update(**kwargs):
        calls.append(("apply", kwargs))
        return next(apply_results)

    def reconcile(**kwargs):
        calls.append(("reconcile", kwargs))
        return "needs_review"

    monkeypatch.setattr(commercial, "record_subscription_update", record_update)
    monkeypatch.setattr(commercial, "apply_subscription_update", apply_update)
    monkeypatch.setattr(
        commercial, "reconcile_canceled_subscription_operation", reconcile,
    )
    event = SimpleNamespace(
        state="canceled",
        invoice_payload="invoice-123",
        user=SimpleNamespace(id=9001),
    )
    bot = SimpleNamespace(id=123456)

    asyncio.run(commercial.subscription_updated(event, SimpleNamespace(update_id=602), bot))
    asyncio.run(commercial.subscription_updated(event, SimpleNamespace(update_id=602), bot))

    assert [call[0] for call in calls] == [
        "record", "apply", "reconcile",
        "record", "apply", "reconcile",
    ]
    assert [call[1].get("update_id") for call in calls] == [602] * 6


def test_subscription_handler_retries_reconciliation_after_replay(monkeypatch):
    calls = []
    apply_results = iter(("processed", "already_processed"))
    reconciliation_attempts = 0

    def record_update(**kwargs):
        calls.append(("record", kwargs))
        return "inserted" if sum(name == "record" for name, _ in calls) == 1 else "duplicate"

    def apply_update(**kwargs):
        calls.append(("apply", kwargs))
        return next(apply_results)

    def reconcile(**kwargs):
        nonlocal reconciliation_attempts
        reconciliation_attempts += 1
        calls.append(("reconcile", kwargs))
        if reconciliation_attempts == 1:
            raise RuntimeError("temporary reconciliation failure")
        return "needs_review"

    monkeypatch.setattr(commercial, "record_subscription_update", record_update)
    monkeypatch.setattr(commercial, "apply_subscription_update", apply_update)
    monkeypatch.setattr(
        commercial, "reconcile_canceled_subscription_operation", reconcile,
    )
    event = SimpleNamespace(
        state="canceled",
        invoice_payload="invoice-123",
        user=SimpleNamespace(id=9001),
    )
    bot = SimpleNamespace(id=123456)

    asyncio.run(commercial.subscription_updated(event, SimpleNamespace(update_id=603), bot))
    asyncio.run(commercial.subscription_updated(event, SimpleNamespace(update_id=603), bot))

    assert [name for name, _ in calls] == [
        "record", "apply", "reconcile",
        "record", "apply", "reconcile",
    ]
    assert reconciliation_attempts == 2


def test_subscription_handler_does_not_double_apply_after_ambiguous_t2_commit(
    monkeypatch,
):
    calls = []
    committed = {"value": False}
    applied_side_effects = {"count": 0}
    apply_attempts = 0

    def record_update(**kwargs):
        calls.append(("record", kwargs))
        return "inserted" if sum(name == "record" for name, _ in calls) == 1 else "duplicate"

    def apply_update(**kwargs):
        nonlocal apply_attempts
        apply_attempts += 1
        calls.append(("apply", kwargs))
        if committed["value"]:
            return "already_processed"
        # Model a commit that succeeded but whose acknowledgement was lost.
        applied_side_effects["count"] += 1
        committed["value"] = True
        raise RuntimeError("T2 commit acknowledgement lost")

    def reconcile(**kwargs):
        calls.append(("reconcile", kwargs))
        return "needs_review"

    monkeypatch.setattr(commercial, "record_subscription_update", record_update)
    monkeypatch.setattr(commercial, "apply_subscription_update", apply_update)
    monkeypatch.setattr(
        commercial, "reconcile_canceled_subscription_operation", reconcile,
    )
    event = SimpleNamespace(
        state="canceled",
        invoice_payload="invoice-123",
        user=SimpleNamespace(id=9001),
    )
    bot = SimpleNamespace(id=123456)

    asyncio.run(commercial.subscription_updated(event, SimpleNamespace(update_id=604), bot))
    asyncio.run(commercial.subscription_updated(event, SimpleNamespace(update_id=604), bot))

    assert apply_attempts == 2
    assert applied_side_effects["count"] == 1
    assert [name for name, _ in calls] == [
        "record", "apply",
        "record", "apply", "reconcile",
    ]


@pytest.mark.parametrize(
    ("status", "expected_text"),
    [
        (commercial.PaymentEventReconciliationStatus.ALREADY_PROCESSED, "уже обработано"),
        (commercial.PaymentEventReconciliationStatus.NOT_FOUND, "не найдено"),
        (commercial.PaymentEventReconciliationStatus.NOT_RECONCILABLE, "недостаточно доказательств"),
        (commercial.PaymentEventReconciliationStatus.CONFLICT, "противоречие"),
        (commercial.PaymentEventReconciliationStatus.FENCE_BLOCKED, "заблокирована защитой"),
    ],
)
def test_payment_event_reconcile_command_explains_typed_outcome(
    monkeypatch, status, expected_text,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(
        commercial, "reconcile_telegram_payment_event_as_processed",
        lambda charge_id: status,
    )
    message = FakeMessage(
        "/payment_event_reconcile stale-charge", FakeBot(), user_id=9001
    )

    asyncio.run(commercial.admin_reconcile_payment_event(message))

    assert expected_text in message.answers[-1].lower()


def test_payment_event_reconcile_command_does_not_claim_success_on_unknown_result(
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")

    def fail_with_unknown_outcome(charge_id):
        raise RuntimeError("commit outcome unknown")

    monkeypatch.setattr(
        commercial, "reconcile_telegram_payment_event_as_processed",
        fail_with_unknown_outcome,
    )
    message = FakeMessage(
        "/payment_event_reconcile stale-charge", FakeBot(), user_id=9001
    )

    asyncio.run(commercial.admin_reconcile_payment_event(message))

    assert "результат не подтверждён" in message.answers[-1].lower()
    assert "проверь /payment_events" in message.answers[-1].lower()
    assert "повторно" in message.answers[-1].lower()


@pytest.mark.asyncio
async def test_buy_shows_recurring_disclosure_before_invoice_or_reservation(monkeypatch):
    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "@support")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    monkeypatch.setattr(commercial, "get_subscription", lambda *_: None)
    monkeypatch.setattr(commercial, "get_subscription_for_cancellation", lambda *_: None)
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_: True)
    monkeypatch.setattr(commercial, "has_unresolved_payment_activity", lambda *_: False)
    monkeypatch.setattr(commercial, "_has_unrecorded_paid_invoice", lambda *_: asyncio.sleep(0, result=False))
    monkeypatch.setattr(commercial, "_plan_price", lambda _plan: 300)
    reservations = []
    monkeypatch.setattr(
        commercial, "reserve_payment_invoice_operation",
        lambda **kwargs: reservations.append(kwargs),
    )
    message = FakeMessage("/buy_helper", FakeBot())

    await commercial._buy(message, "helper")

    assert reservations == []
    assert "автоматически продлевается каждые 30 дней" in message.answers[0]
    assert "/cancel_subscription" in message.answers[0]
    markup = message.answer_kwargs[0]["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == (
        f"recurring_accept:helper:300:{commercial.RECURRING_CONSENT_VERSION}"
    )


@pytest.mark.asyncio
async def test_recurring_consent_callback_accepts_only_exact_current_disclosure(monkeypatch):
    calls = []
    monkeypatch.setattr(commercial, "_plan_price", lambda _plan: 300)
    async def fake_buy(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(commercial, "_buy", fake_buy)
    disclosure = commercial._recurring_consent_disclosure("helper", 300)
    message = FakeMessage(disclosure, FakeBot())
    message.chat = SimpleNamespace(type="private", id=9001)

    class Query:
        data = f"recurring_accept:helper:300:{commercial.RECURRING_CONSENT_VERSION}"
        id = "callback-query-accepted"
        from_user = SimpleNamespace(id=9001)
        def __init__(self):
            self.message = message
            self.answers = []
        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

    query = Query()
    await commercial.accept_recurring_consent(query)

    assert query.answers == [((), {})]
    assert calls == [(
        (message, "helper"),
        {"user_id": 9001, "recurring_consent_action_id": "callback-query-accepted"},
    )]


@pytest.mark.asyncio
async def test_recurring_consent_callback_rejects_stale_disclosure(monkeypatch):
    calls = []
    monkeypatch.setattr(commercial, "_plan_price", lambda _plan: 350)
    monkeypatch.setattr(
        commercial, "_buy",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    message = FakeMessage(
        commercial._recurring_consent_disclosure("helper", 300), FakeBot()
    )
    message.chat = SimpleNamespace(type="private", id=9001)

    class Query:
        data = f"recurring_accept:helper:300:{commercial.RECURRING_CONSENT_VERSION}"
        id = "callback-query-stale"
        from_user = SimpleNamespace(id=9001)
        def __init__(self):
            self.message = message
            self.answers = []
        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

    query = Query()
    await commercial.accept_recurring_consent(query)

    assert calls == []
    assert query.answers[0][1]["show_alert"] is True
    assert "изменились" in query.answers[0][0][0]