import sqlite3
from datetime import datetime, timezone

import pytest

import sqlite_payment_capabilities as sqlite_caps
from sqlite_reminder_capabilities import (
    SQLiteReminderDispatchSourceCapability,
    SQLiteReminderExternalOperationCapability,
    SQLiteReminderOccurrenceCapability,
)
from transaction_uow import (
    PaymentExternalOperationCapability,
    PaymentIntentCapability,
    PaymentSettlementCapability,
    ReminderDispatchCapabilitySet,
    TransactionPurpose,
)


def _payment_capabilities(connection):
    connection.execute(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        INSERT INTO user_authorization_fences
            (user_id, authorization_version, dispatch_blocked, reason, updated_at)
        VALUES (1, 0, 1, NULL, '2026-12-24T00:00:00.000000Z')
        """
    )
    connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    return sqlite_caps.sqlite_capability_builder(
        connection, TransactionPurpose.PREPARE
    )


def test_payment_scope_lock_requires_an_active_transaction():
    connection = sqlite3.connect(":memory:")
    order = sqlite_caps._SQLiteLockOrder()
    payment = sqlite_caps.SQLitePaymentTransactionCapability(connection, order)

    with pytest.raises(RuntimeError, match="outside its owning transaction"):
        payment.lock_payment_scope(1)

    connection.close()


def test_payment_scope_lock_requires_authorization_fence_first():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)

    with pytest.raises(RuntimeError, match="authorization fence before payment scope"):
        capabilities.payment.lock_payment_scope(1)

    connection.rollback()
    connection.close()


def test_payment_scope_lock_requires_the_same_user_as_authorization_fence():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)
    capabilities.authorization_fence.lock_authorization_fence(1)

    with pytest.raises(RuntimeError, match="same user's authorization fence"):
        capabilities.payment.lock_payment_scope(2)

    connection.rollback()
    connection.close()


def test_repeated_payment_scope_lock_for_the_same_user_is_allowed():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)
    capabilities.authorization_fence.lock_authorization_fence(1)

    capabilities.payment.lock_payment_scope(1)
    capabilities.payment.lock_payment_scope(1)

    connection.rollback()
    connection.close()


def test_sqlite_payment_external_operation_adapter_satisfies_full_capability_contract():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)

    assert isinstance(
        capabilities.external_operations,
        PaymentExternalOperationCapability,
    )

    connection.rollback()
    connection.close()


def test_sqlite_payment_capability_set_satisfies_payment_intent_and_settlement_contracts():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)

    assert isinstance(capabilities.payment_intents, PaymentIntentCapability)
    assert isinstance(capabilities.settlement, PaymentSettlementCapability)

    connection.rollback()
    connection.close()


def test_external_operation_repository_guard_requires_payment_scope_lock():
    connection = sqlite3.connect(":memory:")
    capabilities = _payment_capabilities(connection)

    with pytest.raises(RuntimeError, match="PaymentTransactionCapability must lock this user first"):
        capabilities.external_operations._require_payment_lock(1)

    connection.rollback()
    connection.close()


def test_begin_immediate_serializes_writers_and_rollback_releases_the_lock(tmp_path):
    database = tmp_path / "sqlite-writer-locks.db"
    setup = sqlite3.connect(database)
    setup.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
    setup.close()

    first = sqlite3.connect(database, timeout=0)
    second = sqlite3.connect(database, timeout=0)
    try:
        first.execute("BEGIN IMMEDIATE")

        with pytest.raises(sqlite3.OperationalError, match="locked"):
            second.execute("BEGIN IMMEDIATE")

        first.rollback()
        second.execute("BEGIN IMMEDIATE")
        assert second.in_transaction
        second.rollback()
    finally:
        first.close()
        second.close()


def _refund_capabilities(connection, *, payment_status="paid"):
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE payments (
            charge_id TEXT PRIMARY KEY, payload TEXT NOT NULL, user_id INTEGER NOT NULL,
            plan TEXT NOT NULL, currency TEXT NOT NULL, amount INTEGER NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE subscriptions (
            user_id INTEGER PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL,
            starts_at TEXT NOT NULL, expires_at TEXT NOT NULL, telegram_charge_id TEXT NOT NULL,
            auto_renew INTEGER NOT NULL, last_payment_charge_id TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE confirmed_payment_reviews (
            charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, payload TEXT NOT NULL,
            currency TEXT NOT NULL, amount INTEGER NOT NULL, is_recurring INTEGER NOT NULL,
            is_first_recurring INTEGER, expires_at TEXT, reason TEXT NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, resolved_at TEXT
        );
        CREATE TABLE telegram_payment_events (
            charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, payload TEXT NOT NULL,
            currency TEXT NOT NULL, amount INTEGER NOT NULL, is_recurring INTEGER NOT NULL,
            is_first_recurring INTEGER, expires_at TEXT, status TEXT NOT NULL,
            failure_reason TEXT, received_at TEXT NOT NULL, processed_at TEXT
        );
        CREATE TABLE telegram_subscription_chains (
            initial_charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
            invoice_payload TEXT NOT NULL, plan TEXT NOT NULL, currency TEXT NOT NULL,
            amount INTEGER NOT NULL, last_charge_id TEXT NOT NULL, starts_at TEXT NOT NULL,
            expires_at TEXT, auto_renew TEXT NOT NULL, state TEXT NOT NULL,
            review_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO user_authorization_fences VALUES
            (1, 1, 0, 'authorized_restore', '2026-12-24T00:00:00.000000Z');
        INSERT INTO payments VALUES
            ('charge-1','payload-1',1,'helper','XTR',100,'PAID_STATUS','2026-12-24T00:00:00.000000Z');
        INSERT INTO subscriptions VALUES
            (1,'helper','active','2026-12-24T00:00:00Z','2027-01-24T00:00:00Z',
             'charge-1',1,'charge-1','2026-12-24T00:00:00Z');
        INSERT INTO confirmed_payment_reviews VALUES
            ('charge-1',1,'payload-1','XTR',100,0,NULL,NULL,'review','needs_review',
             '2026-12-24T00:00:00Z',NULL);
        INSERT INTO telegram_payment_events VALUES
            ('charge-1',1,'payload-1','XTR',100,0,NULL,NULL,'received',NULL,
             '2026-12-24T00:00:00Z',NULL);
        INSERT INTO telegram_subscription_chains VALUES
            ('charge-1',1,'payload-1','helper','XTR',100,'charge-1',
             '2026-12-24T00:00:00Z','2027-01-24T00:00:00Z','enabled','active',NULL,
             '2026-12-24T00:00:00Z','2026-12-24T00:00:00Z');
        """.replace("PAID_STATUS", payment_status)
    )
    connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    return sqlite_caps.sqlite_capability_builder(connection, TransactionPurpose.REFUND)


def _lock_refund_scope(capabilities, user_id=1):
    capabilities.authorization_fence.lock_authorization_fence(user_id)
    capabilities.payment.lock_payment_scope(user_id)


def _refund_snapshot(capabilities, status=None):
    snapshot = capabilities.refund.get_payment_for_refund(
        user_id=1, charge_id="charge-1"
    )
    assert snapshot is not None
    if status is not None:
        assert snapshot.status == status
    return snapshot


def test_refund_builder_shares_fence_payment_and_external_operation_lock_order():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection)

    with pytest.raises(RuntimeError, match="same user's authorization fence before payment scope"):
        capabilities.payment.lock_payment_scope(1)
    _lock_refund_scope(capabilities)
    assert capabilities.refund.get_payment_for_refund(
        user_id=1, charge_id="charge-1"
    ).status == "paid"

    connection.rollback()
    connection.close()


def test_refund_chain_candidates_require_exact_original_payment_fields():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection)
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "paid")

    candidates = capabilities.refund.list_refund_chain_candidates(snapshot=snapshot)

    assert len(candidates) == 1
    assert candidates[0].initial_charge_id == "charge-1"
    assert candidates[0].original_payment_matches is True

    connection.rollback()
    connection.close()


def test_refund_renewal_resolves_chain_by_immutable_fields_not_last_charge_id():
    from refund_chain_resolver import (
        RefundChainResolutionStatus,
        resolve_refund_chain,
    )

    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection)
    connection.execute(
        "UPDATE telegram_subscription_chains "
        "SET initial_charge_id='initial-charge',last_charge_id='later-charge' "
        "WHERE initial_charge_id='charge-1'"
    )
    connection.execute(
        "INSERT INTO payments VALUES "
        "('initial-charge','payload-1',1,'helper','XTR',100,'paid','2026-12-24T00:00:00Z')"
    )
    connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    # The refund target is the intermediate charge; the chain's last charge is newer.
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "paid")
    candidates = capabilities.refund.list_refund_chain_candidates(snapshot=snapshot)

    result = resolve_refund_chain(snapshot=snapshot, candidates=candidates)

    assert result.status is RefundChainResolutionStatus.FOUND
    assert result.candidate.initial_charge_id == "initial-charge"
    assert result.candidate.last_charge_id == "later-charge"

    connection.rollback()
    connection.close()


def test_refund_chain_candidate_flags_original_payment_immutable_mismatch():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection)
    connection.execute("UPDATE payments SET amount=101 WHERE charge_id='charge-1'")
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "paid")

    candidates = capabilities.refund.list_refund_chain_candidates(snapshot=snapshot)

    assert len(candidates) == 1
    assert candidates[0].original_payment_matches is False

    connection.rollback()
    connection.close()


def test_refund_reservation_only_transitions_paid_once():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection)
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "paid")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.mark_refund_pending(snapshot=snapshot, now=now) is True
    assert capabilities.refund.mark_refund_pending(snapshot=snapshot, now=now) is False
    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refund_pending"

    connection.rollback()
    connection.close()


def test_refund_finalization_preserves_all_legacy_side_effects_atomically():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refund_pending")
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "refund_pending")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.finalize_refund(snapshot=snapshot, now=now) is True
    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    assert tuple(connection.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=1"
    ).fetchone()) == ("cancelled", 0)
    assert connection.execute(
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == "resolved"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "processed"
    assert connection.execute(
        "SELECT state FROM telegram_subscription_chains WHERE initial_charge_id='charge-1'"
    ).fetchone()[0] == "review_required"

    connection.rollback()
    connection.close()


def test_refund_finalization_failure_rolls_back_every_side_effect():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refund_pending")
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "refund_pending")
    connection.execute(
        "CREATE TRIGGER reject_chain_review BEFORE UPDATE ON telegram_subscription_chains "
        "BEGIN SELECT RAISE(ABORT, 'injected chain failure'); END"
    )

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    with pytest.raises(sqlite3.IntegrityError, match="injected chain failure"):
        capabilities.refund.finalize_refund(snapshot=snapshot, now=now)
    connection.rollback()

    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refund_pending"
    assert tuple(connection.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=1"
    ).fetchone()) == ("active", 1)
    assert connection.execute(
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == "needs_review"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "received"

    connection.close()


def test_refunded_reconciliation_resolves_only_review_and_inbox_records():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refunded")
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "refunded")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.reconcile_refunded_payment(snapshot=snapshot, now=now) is True
    assert tuple(connection.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=1"
    ).fetchone()) == ("active", 1)
    assert connection.execute(
        "SELECT state FROM telegram_subscription_chains WHERE initial_charge_id='charge-1'"
    ).fetchone()[0] == "active"
    assert connection.execute(
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == "resolved"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "processed"

    connection.rollback()
    connection.close()



def test_review_capability_consumes_exact_late_event_for_refunded_payment():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refunded")
    _lock_refund_scope(capabilities)
    connection.execute("DELETE FROM confirmed_payment_reviews WHERE charge_id='charge-1'")
    settlement = sqlite_caps.SQLitePaymentSettlementCapability(
        connection, capabilities.authorization_fence._order
    )

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert settlement.record_confirmed_payment_review(
        charge_id="charge-1", user_id=1, reason="late exact event", now=now
    ) is True

    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "processed"
    assert connection.execute(
        "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == 0
    assert connection.execute(
        "SELECT status FROM subscriptions WHERE user_id=1"
    ).fetchone()[0] == "active"

    connection.rollback()
    connection.close()


def test_review_capability_keeps_conflicting_late_event_for_refunded_payment_in_inbox():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refunded")
    _lock_refund_scope(capabilities)
    connection.execute("DELETE FROM confirmed_payment_reviews WHERE charge_id='charge-1'")
    connection.execute(
        "UPDATE telegram_payment_events SET payload='conflicting-payload' WHERE charge_id='charge-1'"
    )
    settlement = sqlite_caps.SQLitePaymentSettlementCapability(
        connection, capabilities.authorization_fence._order
    )

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert settlement.record_confirmed_payment_review(
        charge_id="charge-1", user_id=1, reason="conflicting late event", now=now
    ) is False

    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "needs_review"
    assert connection.execute(
        "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == 0
    assert connection.execute(
        "SELECT status FROM subscriptions WHERE user_id=1"
    ).fetchone()[0] == "active"

    connection.rollback()
    connection.close()



def test_settlement_capability_consumes_exact_late_event_for_refunded_payment():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refunded")
    _lock_refund_scope(capabilities)
    settlement = sqlite_caps.SQLitePaymentSettlementCapability(
        connection, capabilities.authorization_fence._order
    )

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    result = settlement.settle_confirmed_payment(
        charge_id="charge-1", user_id=1, now=now
    )

    assert result.status.value == "ALREADY_PROCESSED"
    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "processed"
    assert connection.execute(
        "SELECT status FROM subscriptions WHERE user_id=1"
    ).fetchone()[0] == "active"

    connection.rollback()
    connection.close()


def test_settlement_capability_keeps_conflicting_late_refund_event_in_review():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refunded")
    _lock_refund_scope(capabilities)
    connection.execute(
        "UPDATE telegram_payment_events SET amount=999 WHERE charge_id='charge-1'"
    )
    settlement = sqlite_caps.SQLitePaymentSettlementCapability(
        connection, capabilities.authorization_fence._order
    )

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    result = settlement.settle_confirmed_payment(
        charge_id="charge-1", user_id=1, now=now
    )

    assert result.status.value == "REVIEW_REQUIRED"
    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "needs_review"
    assert connection.execute(
        "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT status FROM subscriptions WHERE user_id=1"
    ).fetchone()[0] == "active"

    connection.rollback()
    connection.close()



def test_refund_finalization_keeps_conflicting_inbox_event_in_manual_review():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refund_pending")
    _lock_refund_scope(capabilities)
    connection.execute(
        "UPDATE telegram_payment_events SET payload='conflicting-payload' "
        "WHERE charge_id='charge-1'"
    )
    connection.execute(
        "UPDATE confirmed_payment_reviews SET amount=999 WHERE charge_id='charge-1'"
    )
    snapshot = _refund_snapshot(capabilities, "refund_pending")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.finalize_refund(snapshot=snapshot, now=now) is True

    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    event = connection.execute(
        "SELECT status,failure_reason FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()
    assert event[0] == "needs_review"
    assert "immutable fields conflict" in event[1]
    assert connection.execute(
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == "needs_review"

    connection.rollback()
    connection.close()


def test_refund_reconciliation_does_not_resolve_conflicting_inbox_identity():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refunded")
    _lock_refund_scope(capabilities)
    connection.execute(
        "UPDATE telegram_payment_events SET amount=999 WHERE charge_id='charge-1'"
    )
    snapshot = _refund_snapshot(capabilities, "refunded")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.reconcile_refunded_payment(
        snapshot=snapshot, now=now
    ) is True

    event = connection.execute(
        "SELECT status,failure_reason FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()
    assert event[0] == "needs_review"
    assert "immutable fields conflict" in event[1]
    assert connection.execute(
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == "resolved"

    connection.rollback()
    connection.close()



@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("user_id", 2),
        ("currency", "USD"),
        ("amount", 999),
        ("payload", "different-invoice"),
    ],
)
def test_refund_finalization_quarantines_each_conflicting_event_identity_field(
    column, value,
):
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refund_pending")
    _lock_refund_scope(capabilities)
    connection.execute(
        f"UPDATE telegram_payment_events SET {column}=? WHERE charge_id='charge-1'",
        (value,),
    )
    snapshot = _refund_snapshot(capabilities, "refund_pending")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.finalize_refund(snapshot=snapshot, now=now) is True

    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"
    event = connection.execute(
        "SELECT status,failure_reason FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()
    assert event[0] == "needs_review"
    assert "immutable fields conflict" in event[1]

    connection.rollback()
    connection.close()



def test_refund_finalization_rolls_back_when_chain_immutable_identity_changes():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refund_pending")
    _lock_refund_scope(capabilities)
    snapshot = _refund_snapshot(capabilities, "refund_pending")
    connection.execute(
        "UPDATE telegram_subscription_chains SET plan='premium' "
        "WHERE initial_charge_id='charge-1'"
    )

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    with pytest.raises(RuntimeError, match="exact subscription chain changed"):
        capabilities.refund.finalize_refund(snapshot=snapshot, now=now)

    # The capability is inside a caller-owned UoW: its caller rolls back the
    # whole payment, subscription, inbox and chain transition on invariant loss.
    connection.rollback()
    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refund_pending"
    assert tuple(connection.execute(
        "SELECT status,auto_renew FROM subscriptions WHERE user_id=1"
    ).fetchone()) == ("active", 1)
    assert connection.execute(
        "SELECT status FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()[0] == "received"
    assert connection.execute(
        "SELECT status FROM confirmed_payment_reviews WHERE charge_id='charge-1'"
    ).fetchone()[0] == "needs_review"
    assert tuple(connection.execute(
        "SELECT state,review_reason FROM telegram_subscription_chains WHERE initial_charge_id='charge-1'"
    ).fetchone()) == ("active", None)

    connection.close()



def test_refund_finalization_reopens_processed_event_with_conflicting_identity():
    connection = sqlite3.connect(":memory:")
    capabilities = _refund_capabilities(connection, payment_status="refund_pending")
    _lock_refund_scope(capabilities)
    connection.execute(
        "UPDATE telegram_payment_events SET status='processed',amount=999 "
        "WHERE charge_id='charge-1'"
    )
    snapshot = _refund_snapshot(capabilities, "refund_pending")

    from datetime import datetime, timezone
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert capabilities.refund.finalize_refund(snapshot=snapshot, now=now) is True

    event = connection.execute(
        "SELECT status,failure_reason FROM telegram_payment_events WHERE charge_id='charge-1'"
    ).fetchone()
    assert event[0] == "needs_review"
    assert "immutable fields conflict" in event[1]
    assert connection.execute(
        "SELECT status FROM payments WHERE charge_id='charge-1'"
    ).fetchone()[0] == "refunded"

    connection.rollback()
    connection.close()



def _payment_recovery_capabilities(connection, *, dispatch_blocked=False):
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE confirmed_payment_reviews (
            charge_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL
        );
        CREATE TABLE payment_recovery_confirmations (
            charge_id TEXT PRIMARY KEY,
            user_id INTEGER
        );
        """
    )
    connection.execute(
        "INSERT INTO user_authorization_fences "
        "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
        "VALUES (1,?,?,?,'2026-12-29T00:00:00+00:00')",
        (
            2 if dispatch_blocked else 1,
            1 if dispatch_blocked else 0,
            "account_close" if dispatch_blocked else "authorized_restore",
        ),
    )
    connection.execute(
        "INSERT INTO confirmed_payment_reviews (charge_id,user_id) VALUES ('charge-1',1)"
    )
    connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    return sqlite_caps.sqlite_capability_builder(
        connection, TransactionPurpose.PAYMENT_RECOVERY
    )


def test_payment_recovery_builder_returns_only_fence_payment_and_recovery():
    connection = sqlite3.connect(":memory:")
    fence, payment, recovery = _payment_recovery_capabilities(connection)

    assert isinstance(fence, sqlite_caps.SQLiteAuthorizationFenceCapability)
    assert isinstance(payment, sqlite_caps.SQLitePaymentTransactionCapability)
    assert isinstance(recovery, sqlite_caps.SQLitePaymentRecoveryCapability)
    assert recovery.get_user_id(charge_id="charge-1") == 1

    connection.rollback()
    connection.close()


def test_payment_recovery_rejects_legacy_confirmation_without_owner_id():
    connection = sqlite3.connect(":memory:")
    fence, payment, recovery = _payment_recovery_capabilities(connection)
    connection.execute(
        "INSERT INTO payment_recovery_confirmations (charge_id,user_id) "
        "VALUES ('legacy-null-owner',NULL)"
    )
    assert recovery.get_user_id(charge_id="legacy-null-owner") is None
    connection.rollback()
    connection.close()


def test_payment_recovery_requires_fence_before_payment_scope():
    connection = sqlite3.connect(":memory:")
    fence, payment, recovery = _payment_recovery_capabilities(connection)

    with pytest.raises(RuntimeError, match="authorization fence first"):
        recovery.prepare_first_payment(
            charge_id="charge-1", admin_id=7, user_id=1,
            now=datetime.now(timezone.utc),
        )
    with pytest.raises(RuntimeError, match="authorization fence before payment scope"):
        payment.lock_payment_scope(1)

    connection.rollback()
    connection.close()


def test_payment_recovery_fails_closed_when_authorization_fence_is_blocked():
    connection = sqlite3.connect(":memory:")
    fence, payment, recovery = _payment_recovery_capabilities(
        connection, dispatch_blocked=True
    )
    fence.lock_authorization_fence(1)
    payment.lock_payment_scope(1)

    with pytest.raises(sqlite_caps.AuthorizationFenceConflict):
        recovery.prepare_first_payment(
            charge_id="charge-1", admin_id=7, user_id=1,
            now=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        )

    connection.rollback()
    connection.close()



def test_payment_recovery_does_not_create_a_missing_authorization_fence():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE confirmed_payment_reviews (
            charge_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL
        );
        CREATE TABLE payment_recovery_confirmations (
            charge_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL
        );
        INSERT INTO confirmed_payment_reviews (charge_id,user_id)
        VALUES ('charge-without-fence',1);
        """
    )
    connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    fence, payment, recovery = sqlite_caps.sqlite_capability_builder(
        connection, TransactionPurpose.PAYMENT_RECOVERY
    )

    with pytest.raises(sqlite_caps.AuthorizationFenceConflict, match="missing"):
        fence.lock_authorization_fence(1)

    assert connection.execute(
        "SELECT COUNT(*) FROM user_authorization_fences"
    ).fetchone()[0] == 0
    connection.rollback()
    connection.close()



def test_payment_recovery_does_not_infer_owner_from_confirmation_without_review():
    connection = sqlite3.connect(":memory:")
    fence, payment, recovery = _payment_recovery_capabilities(connection)
    connection.execute(
        "INSERT INTO payment_recovery_confirmations (charge_id,user_id) "
        "VALUES ('orphan-confirmation',1)"
    )

    assert recovery.get_user_id(charge_id="orphan-confirmation") is None
    connection.rollback()
    connection.close()


def test_sqlite_reminder_dispatch_builder_returns_narrow_capability_set():
    connection = sqlite3.connect(":memory:")
    connection.execute("BEGIN IMMEDIATE")

    capabilities = sqlite_caps.sqlite_capability_builder(
        connection, TransactionPurpose.REMINDER_DISPATCH
    )

    assert isinstance(capabilities, ReminderDispatchCapabilitySet)
    assert isinstance(capabilities.authorization_fence, sqlite_caps.SQLiteAuthorizationFenceCapability)
    assert isinstance(capabilities.occurrences, SQLiteReminderOccurrenceCapability)
    assert isinstance(capabilities.external_operations, SQLiteReminderExternalOperationCapability)
    assert isinstance(capabilities.source, SQLiteReminderDispatchSourceCapability)
    assert not hasattr(capabilities, "payment")
    assert not hasattr(capabilities, "refund")

    connection.rollback()
    connection.close()
