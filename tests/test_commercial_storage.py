from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from dataclasses import replace
import sqlite3

import pytest
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import storage
import commercial_storage
import sqlite_payment_capabilities
from sqlite_user_data_capabilities import SQLiteUserDataLifecycleCapability
from external_operation import build_external_reference_digest
from sqlite_migrations import apply_sqlite_migrations
from models import UserAnswers
from diagnostic import diagnose
from user_authorization_fence import AuthorizationFenceConflict
from commercial_storage import (
    delete_account_data,
    accept_terms,
    accept_privacy_consent,
    has_privacy_consent,
    save_expense_breakdown,
    get_expense_breakdown,
    delete_expense_breakdown,
    cleanup_expired_expense_breakdowns,
    revoke_privacy_consent,
    activate_subscription,
    add_plan_tasks,
    get_plan_calendar,
    get_plan_history,
    get_archived_open_tasks,
    carry_forward_archived_task,
    reschedule_task,
    rebalance_overdue_tasks,
    complete_task,
    can_spend_ai_budget,
    consume_ai_quota,
    record_ai_cost,
    reserve_ai_request,
    settle_ai_request,
    begin_ai_request,
    settle_ai_request_by_id,
    fail_ai_request_by_id,
    list_pending_ai_requests,
    get_operational_queue_summary,
    list_unresolved_external_operations,
    prepare_ai_request_reconciliation,
    claim_ai_request_reconciliation,
    reconcile_ai_request,
    create_payment_intent,
    claim_payment_intent_for_checkout,
    get_payment_intent,
    get_subscription,
    get_subscription_for_cancellation,
    sync_subscription_auto_renew,
    get_payment_by_charge_id,
    has_unresolved_payment_activity,
    record_orphan_star_payment_for_refund,
    reconcile_payment_event_as_processed,
    record_confirmed_payment_for_review,
    prepare_payment_recovery_confirmation,
    claim_payment_recovery_confirmation,
    release_payment_recovery_confirmation,
    list_payment_recovery_confirmations,
    recover_confirmed_first_payment,
    prepare_payment_renewal_recovery_confirmation,
    recover_confirmed_renewal_payment,
    record_telegram_payment_event,
    mark_telegram_payment_event_review,
    get_telegram_payment_event_status,
    get_telegram_payment_event,
    mark_telegram_payment_event_processed,
    list_pending_telegram_payment_events,
    list_confirmed_payment_reviews,
    list_telegram_subscription_chains,
    get_telegram_subscription_chain,
    prepare_chain_cancel_confirmation,
    claim_chain_cancel_confirmation,
    finish_chain_cancel_confirmation,
    list_chain_cancel_confirmations,
    list_acknowledged_chain_cancel_confirmations,
    mark_telegram_subscription_chain_cancelled,
    mark_payment_refund_pending,
    mark_payment_refunded,
    get_financial_snapshots,
    record_financial_snapshot,
    finalize_diagnostic,
    has_accepted_terms,
    has_ai_consent,
    init_commercial_db,
    list_tasks,
    mark_subscription_cancelled,
    revoke_ai_consent,
    set_ai_consent,
    set_reminders,
    advance_reminder,
    get_reminder_interval_hours,
    set_reminder_interval_hours,
    set_reminder_timezone,
    set_reminder_daily_time,
    get_due_task_reminders,
    is_task_reminder_due,
    advance_task_reminder,
    task_progress,
    get_plan_adherence,
    get_task_schedule_history,
    get_repeatedly_rescheduled_tasks,
    utc_now,
)


@pytest.fixture
def commercial_db(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "commercial.sqlite3"))
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("PAYMENT_HMAC_ACTIVE_KEY_VERSION", "V1")
    monkeypatch.setenv("PAYMENT_HMAC_KEY_V1", "11" * 32)
    storage.init_db()
    init_commercial_db()
    apply_sqlite_migrations(storage.DB_PATH, allow_unversioned_baseline=True)
    with storage.get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS telegram_subscription_update_inbox (
                bot_identity TEXT NOT NULL, update_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL, payload_digest TEXT NOT NULL,
                digest_algorithm_version TEXT NOT NULL,
                digest_key_version TEXT NOT NULL, state TEXT NOT NULL,
                received_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'received',
                chain_initial_charge_id TEXT, sequence_epoch INTEGER,
                failure_reason TEXT, processed_at TEXT,
                PRIMARY KEY (bot_identity, update_id)
            );
            CREATE TABLE IF NOT EXISTS telegram_subscription_update_conflicts (
                bot_identity TEXT NOT NULL, update_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL, incoming_fingerprint TEXT NOT NULL,
                received_at TEXT NOT NULL,
                PRIMARY KEY (bot_identity, update_id, incoming_fingerprint)
            );
            CREATE INDEX IF NOT EXISTS idx_test_subscription_update_inbox_user_status
                ON telegram_subscription_update_inbox(user_id,status,received_at,update_id);
            CREATE INDEX IF NOT EXISTS idx_test_subscription_update_inbox_bot_user
                ON telegram_subscription_update_inbox(bot_identity,user_id,received_at,update_id);
            CREATE INDEX IF NOT EXISTS idx_test_subscription_update_conflicts_bot_user
                ON telegram_subscription_update_conflicts(bot_identity,user_id,update_id);
            """
        )


def _seed_open_authorization_fence(user_id: int) -> None:
    """Represent an existing user whose dispatch authorization was restored."""
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,1,0,'authorized_restore',?)",
            (user_id, utc_now().isoformat()),
        )
        conn.commit()


def test_commercial_schema_initialization_creates_all_required_tables(commercial_db):
    expected_tables = {
        "action_tasks",
        "task_schedule_events",
        "ai_consents",
        "ai_requests",
        "ai_request_reconciliation_confirmations",
        "ai_usage",
        "confirmed_payment_reviews",
        "financial_snapshots",
        "plan_diagnostic_links",
        "expense_breakdowns",
        "payment_intents",
        "payment_recovery_confirmations",
        "payment_user_locks",
        "payments",
        "privacy_acceptances",
        "subscription_cancel_confirmations",
        "subscriptions",
        "telegram_payment_events",
        "telegram_subscription_chains",
        "terms_acceptances",
        "user_reminders",
        "task_reminders",
    }

    # Startup may be repeated after a restart; schema initialization must be idempotent.
    init_commercial_db()
    with storage.get_db() as conn:
        actual_tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

    assert expected_tables.issubset(actual_tables)

    expected_indexes = {
        "idx_subscription_chains_user_state",
        "idx_subscription_chains_user_payload",
        "idx_subscription_chains_last_charge",
        "idx_telegram_payment_events_status_received",
    }
    with storage.get_db() as conn:
        actual_indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        profile_columns = {
            row["name"]: row
            for row in conn.execute("PRAGMA table_info(user_answers)").fetchall()
        }

    assert expected_indexes.issubset(actual_indexes)
    for field in (
        "income_kopecks",
        "essential_expenses_kopecks",
        "discretionary_expenses_kopecks",
        "debt_payment_kopecks",
        "savings_kopecks",
    ):
        assert profile_columns[field]["type"].upper() == "INTEGER"
        assert profile_columns[field]["notnull"] == 1


def test_privacy_consent_is_versioned_and_can_be_withdrawn(commercial_db):
    accept_privacy_consent(456)
    save_expense_breakdown(456, [{"category": "Продукты", "amount_kopecks": 125000}])
    assert get_expense_breakdown(456)["items"][0]["category"] == "Продукты"
    assert has_privacy_consent(456)
    assert not has_privacy_consent(456, "older-version")

    with storage.get_db() as conn:
        conn.execute("INSERT INTO user_answers (user_id) VALUES (456)")
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id,answers_json,current_step) "
            "VALUES (456,'{}','income')"
        )
        conn.execute(
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,risk_level) "
            "VALUES ('privacy-snapshot',456,'2026-12-22',5000000,1000000,'medium')"
        )
        conn.execute(
            "INSERT INTO plan_diagnostic_links "
            "(plan_id,user_id,snapshot_id,recorded_at,income_kopecks,balance_kopecks,risk_level) "
            "VALUES ('privacy-plan',456,'privacy-snapshot','2026-12-22',5000000,1000000,'medium')"
        )
        conn.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at) "
            "VALUES ('privacy-task',456,'Budget task','2026-12-23','open','2026-12-22')"
        )
        conn.execute(
            "INSERT INTO user_reminders (user_id,enabled,next_at,updated_at) "
            "VALUES (456,1,'2026-12-23','2026-12-22')"
        )
        conn.execute(
            "INSERT INTO ai_consents (user_id,consented_at) "
            "VALUES (456,'2026-12-22')"
        )
        conn.execute(
            "INSERT INTO ai_usage (user_id,period,request_count) "
            "VALUES (456,'2026-12',1)"
        )
        conn.execute(
            "INSERT INTO ai_requests "
            "(request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES ('privacy-ai-request',456,'2026-12',25,'reserved','2026-12-22')"
        )
        conn.execute(
            "INSERT INTO ai_request_reconciliation_confirmations "
            "(request_id,admin_id,created_at,status,outcome,input_tokens,output_tokens,actual_cost_kopecks) "
            "VALUES ('privacy-ai-request',9001,'2026-12-22','pending',NULL,NULL,NULL,NULL)"
        )
        conn.execute(
            "INSERT INTO payment_intents "
            "(payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES ('privacy-pending',456,'helper','XTR',300,'pending','2026-12-22')"
        )
        conn.execute(
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,created_at,status) "
            "VALUES ('privacy-recovery',456,9001,'2026-12-22','pending')"
        )
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES ('privacy-paid','privacy-payload',456,'helper','XTR',300,'paid','2026-12-22')"
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,"
            "auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (456,'helper','active','2026-12-22','2027-01-21',"
            "'privacy-paid',1,'privacy-paid','2026-12-22')"
        )
        conn.commit()

    revoke_privacy_consent(456)

    assert not has_privacy_consent(456)
    with storage.get_db() as conn:
        for table in (
            "privacy_acceptances", "user_answers", "diagnostic_progress",
            "financial_snapshots", "plan_diagnostic_links", "action_tasks", "user_reminders",
            "ai_consents", "ai_usage", "ai_requests", "expense_breakdowns", "payment_intents",
            "payment_recovery_confirmations",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=456"
            ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_request_reconciliation_confirmations "
            "WHERE request_id='privacy-ai-request'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=456"
        ).fetchone()[0] == 1
        subscription = conn.execute(
            "SELECT status,auto_renew FROM subscriptions WHERE user_id=456"
        ).fetchone()
        assert tuple(subscription) == ("active", 1)




def test_expense_breakdown_is_replaced_expires_and_can_be_deleted(commercial_db, monkeypatch):
    save_expense_breakdown(901, [
        {"category": "Продукты", "amount_kopecks": 125000},
        {"category": "Транспорт", "amount_kopecks": 50000},
    ])
    saved = get_expense_breakdown(901)
    assert len(saved["items"]) == 2
    assert saved["items"][0]["amount_kopecks"] == 125000

    save_expense_breakdown(901, [{"category": "Жильё", "amount_kopecks": 900000}])
    assert [x["category"] for x in get_expense_breakdown(901)["items"]] == ["Жильё"]

    future = datetime.now(timezone.utc) + timedelta(days=31)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: future)
    assert get_expense_breakdown(901) is None
    assert delete_expense_breakdown(901) is False


def test_expired_expense_cleanup_removes_all_old_records(commercial_db, monkeypatch):
    save_expense_breakdown(903, [{"category": "Еда", "amount_kopecks": 1000}])
    future = datetime.now(timezone.utc) + timedelta(days=31)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: future)
    assert cleanup_expired_expense_breakdowns() == 1
    assert get_expense_breakdown(903) is None


def test_expense_breakdown_rejects_duplicate_or_invalid_items(commercial_db):
    with pytest.raises(ValueError):
        save_expense_breakdown(902, [
            {"category": "Еда", "amount_kopecks": 100},
            {"category": "еда", "amount_kopecks": 200},
        ])
    with pytest.raises(ValueError):
        save_expense_breakdown(902, [{"category": "Еда", "amount_kopecks": True}])


def test_privacy_revoke_rolls_back_all_deletions_on_storage_failure(commercial_db, monkeypatch):
    accept_privacy_consent(457)
    with storage.get_db() as conn:
        conn.execute("INSERT INTO user_answers (user_id) VALUES (457)")
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id,answers_json,current_step) "
            "VALUES (457,'{}','income')"
        )
        conn.commit()

    original_delete_product_rows = SQLiteUserDataLifecycleCapability._delete_product_rows

    def fail_before_progress_delete(self, *, user_id, tables):
        connection = self._connection

        class FailingConnection:
            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, query, params=()):
                if query.startswith("DELETE FROM diagnostic_progress"):
                    raise sqlite3.OperationalError("simulated privacy revoke failure")
                return connection.execute(query, params)

        self._connection = FailingConnection()
        try:
            return original_delete_product_rows(
                self, user_id=user_id, tables=tables
            )
        finally:
            self._connection = connection

    monkeypatch.setattr(
        SQLiteUserDataLifecycleCapability,
        "_delete_product_rows",
        fail_before_progress_delete,
    )
    with pytest.raises(sqlite3.OperationalError, match="simulated privacy revoke failure"):
        revoke_privacy_consent(457)

    assert has_privacy_consent(457)
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM user_answers WHERE user_id=457"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM diagnostic_progress WHERE user_id=457"
        ).fetchone()[0] == 1


def test_only_one_pending_payment_intent_per_user(commercial_db):
    assert create_payment_intent(8101, "helper", 300, "pending-first")
    assert not create_payment_intent(8101, "premium", 500, "pending-second")
    assert get_payment_intent("pending-first")["status"] == "pending"
    assert get_payment_intent("pending-second") is None


def test_parallel_invoice_requests_reserve_only_one_pending_intent(commercial_db):
    attempts = [
        ("helper", 300, "parallel-one"),
        ("premium", 500, "parallel-two"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda item: create_payment_intent(8104, item[0], item[1], item[2]),
                attempts,
            )
        )
    assert sum(results) == 1
    with storage.get_db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM payment_intents WHERE user_id=8104 AND status='pending'"
        ).fetchone()[0]
    assert count == 1


def test_checkout_claim_is_atomic_and_idempotent(commercial_db):
    assert create_payment_intent(8110, "helper", 300, "checkout-claim")
    assert claim_payment_intent_for_checkout(
        "checkout-claim", 8110, "XTR", 300, "query-one"
    )
    assert claim_payment_intent_for_checkout(
        "checkout-claim", 8110, "XTR", 300, "query-one"
    )
    assert not claim_payment_intent_for_checkout(
        "checkout-claim", 8110, "XTR", 300, "query-two"
    )
    assert get_payment_intent("checkout-claim")["status"] == "checkout"


def test_checkout_claim_rejects_future_created_intent(commercial_db):
    assert create_payment_intent(8115, "helper", 300, "checkout-future")
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET created_at=? WHERE payload='checkout-future'",
            ((utc_now() + timedelta(minutes=2)).isoformat(),),
        )
        conn.commit()

    assert not claim_payment_intent_for_checkout(
        "checkout-future", 8115, "XTR", 300, "future-query"
    )
    assert get_payment_intent("checkout-future")["status"] == "pending"


def test_parallel_checkout_claims_allow_only_one_query(commercial_db):
    assert create_payment_intent(8111, "helper", 300, "checkout-parallel")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda query_id: claim_payment_intent_for_checkout(
                "checkout-parallel", 8111, "XTR", 300, query_id
            ),
            ("query-a", "query-b"),
        ))
    assert sum(results) == 1


def test_stale_checkout_lease_expires_and_old_invoice_cannot_override_new_one(
    commercial_db,
):
    assert create_payment_intent(8112, "helper", 300, "checkout-old")
    assert claim_payment_intent_for_checkout(
        "checkout-old", 8112, "XTR", 300, "old-query"
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET checkout_claimed_at=? "
            "WHERE payload='checkout-old'",
            ((utc_now() - timedelta(minutes=11)).isoformat(),),
        )
        conn.commit()
    assert create_payment_intent(8112, "premium", 500, "checkout-new")
    assert get_payment_intent("checkout-old")["status"] == "expired"
    assert not claim_payment_intent_for_checkout(
        "checkout-old", 8112, "XTR", 300, "late-old-query"
    )
    assert claim_payment_intent_for_checkout(
        "checkout-new", 8112, "XTR", 500, "new-query"
    )


def test_checkout_claim_rejects_second_subscription_while_access_is_active(
    commercial_db,
):
    assert create_payment_intent(8113, "helper", 300, "checkout-active-first")
    assert activate_subscription(
        charge_id="checkout-active-charge",
        payload="checkout-active-first",
        user_id=8113,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert create_payment_intent(8113, "premium", 500, "checkout-active-second")
    assert not claim_payment_intent_for_checkout(
        "checkout-active-second", 8113, "XTR", 500, "second-query"
    )


def test_first_payment_can_activate_from_claimed_checkout(commercial_db):
    assert create_payment_intent(8114, "helper", 300, "checkout-paid")
    assert claim_payment_intent_for_checkout(
        "checkout-paid", 8114, "XTR", 300, "checkout-paid-query"
    )
    assert activate_subscription(
        charge_id="checkout-paid-charge",
        payload="checkout-paid",
        user_id=8114,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert get_payment_intent("checkout-paid")["status"] == "paid"


def test_confirmed_first_payment_can_activate_after_intent_ttl(commercial_db):
    create_payment_intent(8105, "helper", 300, "late-success-payload")
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET status='expired' WHERE payload='late-success-payload'"
        )
        conn.commit()
    assert activate_subscription(
        charge_id="late-success-charge",
        payload="late-success-payload",
        user_id=8105,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert get_payment_intent("late-success-payload")["status"] == "paid"
    assert get_subscription(8105) is not None




def test_renewal_fails_closed_when_payload_maps_to_multiple_chains(commercial_db):
    user_id = 8122
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, "ambiguous-chain-payload")
    assert activate_subscription(
        charge_id="ambiguous-original-charge",
        payload="ambiguous-chain-payload",
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'unknown','review_required','2026-12-22','2026-12-22')",
            (
                "ambiguous-second-chain", user_id, "ambiguous-chain-payload",
                "helper", "XTR", 300, "ambiguous-second-chain",
                "2026-12-22", None,
            ),
        )
        conn.commit()

    with pytest.raises(ValueError, match="multiple subscription chains"):
        activate_subscription(
            charge_id="ambiguous-renewal-charge",
            payload="ambiguous-chain-payload",
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry + timedelta(days=30),
            is_first_recurring=False,
        )
    assert get_payment_by_charge_id("ambiguous-renewal-charge") is None
    assert not sync_subscription_auto_renew("ambiguous-chain-payload", user_id, False)
    assert get_subscription(user_id)["expires_at"] == expiry.isoformat()



def test_renewal_fails_closed_when_only_chain_has_different_original_charge(commercial_db):
    user_id = 8123
    expiry = utc_now() + timedelta(days=30)
    payload = "wrong-original-chain-payload"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id="legacy-original-charge",
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET initial_charge_id=? "
            "WHERE initial_charge_id=?",
            ("different-original-charge", "legacy-original-charge"),
        )
        conn.commit()

    with pytest.raises(ValueError, match="different subscription chain"):
        activate_subscription(
            charge_id="wrong-original-renewal",
            payload=payload,
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry + timedelta(days=30),
            is_first_recurring=False,
        )
    assert not sync_subscription_auto_renew(payload, user_id, False)
    assert get_payment_by_charge_id("wrong-original-renewal") is None



def test_chain_cancellation_requires_fresh_admin_confirmation_and_preserves_expiry(commercial_db):
    user_id = 8201
    expiry = utc_now() + timedelta(days=30)
    payload = "chain-cancel-safe-payload"
    charge = "chain-cancel-safe-original"
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    assert get_telegram_subscription_chain(charge)["auto_renew"] == "enabled"
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert not claim_chain_cancel_confirmation(charge, 9002)
    assert claim_chain_cancel_confirmation(charge, 9001)
    assert not claim_chain_cancel_confirmation(charge, 9001)
    assert not prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert finish_chain_cancel_confirmation(charge, 9001)

    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscription_cancel_confirmations SET created_at=? "
            "WHERE initial_charge_id=?",
            ((utc_now() - timedelta(minutes=11)).isoformat(), charge),
        )
        conn.commit()
    assert not claim_chain_cancel_confirmation(charge, 9001)
    assert finish_chain_cancel_confirmation(charge, 9001) is False

    assert mark_telegram_subscription_chain_cancelled(charge, user_id)
    chain = get_telegram_subscription_chain(charge)
    subscription = get_subscription(user_id)
    assert chain["auto_renew"] == "disabled"
    assert subscription["auto_renew"] == 0
    assert subscription["expires_at"] == expiry.isoformat()
    assert chain["expires_at"] == expiry.isoformat()
    assert not prepare_chain_cancel_confirmation(charge, user_id, 9001)



def test_chain_cancel_confirmation_preparation_and_claim_require_open_fence(
    commercial_db,
):
    user_id = 8840
    charge = "chain-cancel-fence-gated"
    payload = "chain-cancel-fence-gated-payload"
    expiry = utc_now() + timedelta(days=30)
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)

    commercial_storage.begin_account_close(user_id)

    assert not claim_chain_cancel_confirmation(charge, 9001)
    assert not prepare_chain_cancel_confirmation(charge, user_id, 9001)
    rows = list_chain_cancel_confirmations()
    assert all(row["initial_charge_id"] != charge for row in rows)


def test_chain_cancel_confirmation_creation_serializes_before_account_close(
    commercial_db, monkeypatch,
):
    user_id = 8841
    charge = "chain-cancel-fence-race"
    payload = "chain-cancel-fence-race-payload"
    expiry = utc_now() + timedelta(days=30)
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    manager = commercial_storage._payment_recovery_transaction_manager()
    begin_attempted = Event()
    original_connect = sqlite3.connect

    class BeginObservedConnection(sqlite3.Connection):
        def execute(self, sql, parameters=(), /):
            if sql == "BEGIN IMMEDIATE":
                begin_attempted.set()
            return super().execute(sql, parameters)

    def traced_connect(*args, **kwargs):
        kwargs["factory"] = BeginObservedConnection
        return original_connect(*args, **kwargs)

    def close_account():
        return commercial_storage.begin_account_close(user_id)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with manager.subscription_cancellation_unit_of_work() as uow:
            fence = uow.authorization_fence.lock_authorization_fence(user_id)
            assert fence.dispatch_blocked is False
            uow.payment.lock_payment_scope(user_id)
            assert uow.subscription_cancellation.prepare_chain_cancel_confirmation(
                initial_charge_id=charge,
                user_id=user_id,
                admin_id=9001,
                now=utc_now(),
            )
            monkeypatch.setattr(commercial_storage.sqlite3, "connect", traced_connect)
            close_future = executor.submit(close_account)
            assert begin_attempted.wait(timeout=2)
            # The second connection reached SQLite's write-begin call while the
            # first UoW still owns its IMMEDIATE transaction.
            assert not close_future.done()

        closed_fence = close_future.result(timeout=5)
        assert closed_fence.dispatch_blocked is True

    assert not claim_chain_cancel_confirmation(charge, 9001)
    assert all(
        row["initial_charge_id"] != charge
        for row in list_chain_cancel_confirmations()
    )


def test_chain_cancel_confirmation_terminal_cleanup_is_allowed_after_fence_block(
    commercial_db,
):
    user_id = 8842
    charge = "chain-cancel-terminal-cleanup"
    payload = "chain-cancel-terminal-cleanup-payload"
    expiry = utc_now() + timedelta(days=30)
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert claim_chain_cancel_confirmation(charge, 9001)

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1,"
            "reason='account_close',authorization_version=authorization_version+1 "
            "WHERE user_id=?",
            (user_id,),
        )
        conn.commit()

    assert finish_chain_cancel_confirmation(charge, 9001)
    assert list_chain_cancel_confirmations() == []
    subscription = get_subscription(user_id)
    assert subscription["auto_renew"] == 1
    assert subscription["expires_at"] == expiry.isoformat()


def test_acknowledged_chain_cancel_confirmation_is_retained_and_not_reopened(
    commercial_db,
):
    user_id = 8301
    charge = "chain-cancel-reviewed-original"
    payload = "chain-cancel-reviewed-payload"
    expiry = utc_now() + timedelta(days=30)
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert claim_chain_cancel_confirmation(charge, 9001)
    reviewed_at = utc_now().isoformat()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscription_cancel_confirmations "
            "SET status='acknowledged_unresolved',reviewed_by_admin_id=?,reviewed_at=? "
            "WHERE initial_charge_id=?",
            (9002, reviewed_at, charge),
        )
        conn.commit()

    assert not prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert list_chain_cancel_confirmations(limit=100) == []
    history = list_acknowledged_chain_cancel_confirmations(limit=100)
    assert len(history) == 1
    assert history[0]["initial_charge_id"] == charge
    assert history[0]["admin_id"] == 9001
    assert history[0]["reviewed_by_admin_id"] == 9002
    assert history[0]["reviewed_at"] == reviewed_at
    assert history[0]["status"] == "acknowledged_unresolved"


def test_acknowledged_chain_cancel_history_hides_lifecycle_blocked_users(
    commercial_db,
):
    user_id = 8302
    charge = "chain-cancel-blocked-history"
    payload = "chain-cancel-blocked-history-payload"
    expiry = utc_now() + timedelta(days=30)
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert claim_chain_cancel_confirmation(charge, 9001)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscription_cancel_confirmations "
            "SET status='acknowledged_unresolved',reviewed_by_admin_id=?,reviewed_at=? "
            "WHERE initial_charge_id=?",
            (9001, utc_now().isoformat(), charge),
        )
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,2,1,'account_close',?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "authorization_version=2,dispatch_blocked=1,reason='account_close',updated_at=excluded.updated_at",
            (user_id, utc_now().isoformat()),
        )
        conn.commit()

    assert list_acknowledged_chain_cancel_confirmations(limit=100) == []


def test_init_commercial_db_adds_review_columns_to_legacy_confirmation_table(
    tmp_path, monkeypatch,
):
    path = tmp_path / "legacy-commercial.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE subscription_cancel_confirmations ("
            "initial_charge_id TEXT PRIMARY KEY,user_id BIGINT NOT NULL,"
            "admin_id BIGINT NOT NULL,created_at TEXT NOT NULL,"
            "status TEXT NOT NULL DEFAULT 'pending')"
        )
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(storage, "DB_PATH", str(path))
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    storage.init_db()

    init_commercial_db()

    with storage.get_db() as conn:
        columns = {
            row["name"] for row in conn.execute(
                "PRAGMA table_info(subscription_cancel_confirmations)"
            ).fetchall()
        }
    assert {"reviewed_by_admin_id", "reviewed_at"} <= columns


@pytest.mark.parametrize("missing_record", ["chain", "subscription"])
def test_chain_cancellation_rolls_back_when_either_ledger_row_is_missing(
    commercial_db, missing_record
):
    user_id = 8290 if missing_record == "chain" else 8291
    payload = f"chain-cancel-partial-{missing_record}"
    charge = f"chain-cancel-partial-charge-{missing_record}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    with storage.get_db() as conn:
        if missing_record == "chain":
            conn.execute(
                "DELETE FROM telegram_subscription_chains WHERE initial_charge_id=?",
                (charge,),
            )
        else:
            conn.execute(
                "DELETE FROM subscriptions WHERE user_id=?",
                (user_id,),
            )
        conn.commit()

    assert mark_telegram_subscription_chain_cancelled(charge, user_id) is False
    with storage.get_db() as conn:
        if missing_record == "chain":
            row = conn.execute(
                "SELECT auto_renew,expires_at FROM subscriptions WHERE user_id=?",
                (user_id,),
            ).fetchone()
            assert row["auto_renew"] == 1
            assert row["expires_at"] == expiry.isoformat()
        else:
            row = conn.execute(
                "SELECT auto_renew,expires_at FROM telegram_subscription_chains "
                "WHERE initial_charge_id=?",
                (charge,),
            ).fetchone()
            assert row["auto_renew"] == "enabled"
            assert row["expires_at"] == expiry.isoformat()


def test_chain_cancel_confirmation_queue_reports_processing_without_mutation(commercial_db):
    user_id = 8202
    charge = "chain-cancel-queue-charge"
    payload = "chain-cancel-queue-payload"
    _seed_open_authorization_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert claim_chain_cancel_confirmation(charge, 9001)

    rows = list_chain_cancel_confirmations()
    assert len(rows) == 1
    assert rows[0]["initial_charge_id"] == charge
    assert rows[0]["status"] == "processing"
    assert get_telegram_subscription_chain(charge)["auto_renew"] == "enabled"
    assert list_chain_cancel_confirmations() == rows


def test_confirmed_payment_conflict_is_persisted_without_overwriting_entitlement(commercial_db):
    user_id = 8120
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, "review-first")
    assert activate_subscription(
        charge_id="review-first-charge",
        payload="review-first",
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    original = get_subscription(user_id)

    assert create_payment_intent(user_id, "premium", 500, "review-second")
    assert record_confirmed_payment_for_review(
        charge_id="review-second-charge",
        payload="review-second",
        user_id=user_id,
        currency="XTR",
        amount=500,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry + timedelta(days=30),
        reason="A second confirmed first payment conflicts with an existing entitlement",
    )
    assert get_payment_intent("review-second")["status"] == "paid"
    assert get_payment_by_charge_id("review-second-charge")["status"] == "paid"
    conflict_chains = list_telegram_subscription_chains(user_id)
    assert len(conflict_chains) == 2
    review_chain = next(row for row in conflict_chains if row["initial_charge_id"] == "review-second-charge")
    assert review_chain["state"] == "review_required"
    assert review_chain["auto_renew"] == "unknown"
    current = get_subscription(user_id)
    assert current["telegram_charge_id"] == original["telegram_charge_id"]
    assert current["last_payment_charge_id"] == original["last_payment_charge_id"]
    reviews = list_confirmed_payment_reviews(user_id)
    assert len(reviews) == 1
    assert reviews[0]["charge_id"] == "review-second-charge"
    assert reviews[0]["status"] == "needs_review"
    assert not record_confirmed_payment_for_review(
        charge_id="review-second-charge",
        payload="review-second",
        user_id=user_id,
        currency="XTR",
        amount=500,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry + timedelta(days=30),
        reason="duplicate delivery",
    )


def _seed_test_open_fence(user_id):
    """Create an explicitly authorized test fence; production bootstrap is separate."""
    with storage.get_db() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS user_authorization_fences ("
            "user_id INTEGER NOT NULL PRIMARY KEY CHECK(user_id > 0),"
            "authorization_version INTEGER NOT NULL,"
            "dispatch_blocked INTEGER NOT NULL CHECK(dispatch_blocked IN (0,1)),"
            "reason TEXT,updated_at TEXT NOT NULL,"
            "CHECK((authorization_version=0 AND dispatch_blocked=1 AND reason IS NULL) "
            "OR (authorization_version>0 AND reason IS NOT NULL)),"
            "CHECK(reason IS NULL OR "
            "(reason='authorized_restore' AND dispatch_blocked=0) OR "
            "(reason IN ('privacy_revoke','ai_revoke','account_close') AND dispatch_blocked=1))"
            ")"
        )
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,1,0,'authorized_restore',?) ON CONFLICT(user_id) DO NOTHING",
            (user_id, utc_now().isoformat()),
        )
        conn.commit()


def _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry):
    _seed_test_open_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET recurring_consent_version=?,"
            "recurring_consent_text_hash=?,recurring_consent_accepted_at=?,"
            "recurring_consent_action_id=?,recurring_consent_period_days=? "
            "WHERE payload=?",
            (
                "2026-12-29-v1", "a" * 64, utc_now().isoformat(),
                "test-consent-action", 30, payload,
            ),
        )
        conn.commit()
    event = {
        "charge_id": charge,
        "payload": payload,
        "user_id": user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": expiry,
    }
    assert record_telegram_payment_event(**event)
    assert mark_telegram_payment_event_review(charge, "simulated interrupted activation")
    assert record_confirmed_payment_for_review(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="Simulated interrupted activation",
    )


def _record_recovery_subscription_receipt(
    user_id, payload, *, state, update_id, bot_identity="test-bot",
    status="received", chain_initial_charge_id=None,
):
    digest = build_external_reference_digest(
        key=bytes.fromhex("11" * 32),
        key_version="V1",
        provider="telegram",
        reference_kind="telegram_subscription_invoice_payload",
        provider_reference=payload,
    ).value
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO telegram_subscription_update_inbox "
            "(bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status,processed_at,"
            "chain_initial_charge_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                bot_identity, update_id, user_id, digest, "hmac-sha256-v1",
                "V1", state, utc_now().isoformat(), status,
                utc_now().isoformat() if status == "processed" else None,
                chain_initial_charge_id,
            ),
        )
        conn.commit()


def test_exact_active_provider_receipt_overrides_contradictory_operator_state(commercial_db):
    user_id = 8850
    payload = "recovery-provider-active-payload"
    charge = "recovery-provider-active-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="active", update_id=8101
    )

    assert not claim_payment_recovery_confirmation(
        charge, 9001, False, bot_identity="test-bot"
    )
    assert claim_payment_recovery_confirmation(
        charge, 9001, True, bot_identity="test-bot"
    )
    assert recover_confirmed_first_payment(
        charge, 9001, bot_identity="test-bot"
    )
    assert get_subscription(user_id)["auto_renew"] == 1


def test_exact_canceled_provider_receipt_overrides_contradictory_operator_state(commercial_db):
    user_id = 8851
    payload = "recovery-provider-canceled-payload"
    charge = "recovery-provider-canceled-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="canceled", update_id=8102
    )
    assert not claim_payment_recovery_confirmation(
        charge, 9001, True, bot_identity="test-bot"
    )
    assert claim_payment_recovery_confirmation(
        charge, 9001, False, bot_identity="test-bot"
    )
    assert recover_confirmed_first_payment(
        charge, 9001, bot_identity="test-bot"
    )
    assert get_subscription(user_id)["auto_renew"] == 0


def test_needs_review_provider_receipt_blocks_operator_fallback(commercial_db):
    user_id = 8854
    payload = "recovery-provider-review-payload"
    charge = "recovery-provider-review-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="canceled", update_id=8105, status="needs_review"
    )

    assert not claim_payment_recovery_confirmation(
        charge, 9001, False, bot_identity="test-bot"
    )
    assert get_subscription(user_id) is None


def test_active_provider_receipt_does_not_replace_missing_recurring_consent(commercial_db):
    user_id = 8852
    payload = "recovery-provider-no-consent-payload"
    charge = "recovery-provider-no-consent-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET recurring_consent_version=NULL,"
            "recurring_consent_text_hash=NULL,recurring_consent_accepted_at=NULL,"
            "recurring_consent_action_id=NULL,recurring_consent_period_days=NULL "
            "WHERE payload=?",
            (payload,),
        )
        conn.commit()
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="active", update_id=8103
    )

    assert not claim_payment_recovery_confirmation(
        charge, 9001, True, bot_identity="test-bot"
    )
    assert get_subscription(user_id) is None


def test_provider_receipt_arriving_after_operator_claim_invalidates_recovery(commercial_db):
    user_id = 8853
    payload = "recovery-provider-late-receipt-payload"
    charge = "recovery-provider-late-receipt-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(
        charge, 9001, False, bot_identity="test-bot"
    )

    _record_recovery_subscription_receipt(
        user_id, payload, state="canceled", update_id=8104
    )
    with pytest.raises(ValueError, match="provider evidence changed"):
        recover_confirmed_first_payment(
            charge, 9001, bot_identity="test-bot"
        )
    assert get_subscription(user_id) is None


def test_confirmed_first_payment_recovery_requires_two_steps_and_is_atomic(commercial_db):
    user_id = 8811
    payload = "recovery-first-payload"
    charge = "recovery-first-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry)

    candidate = prepare_payment_recovery_confirmation(charge, 9001)
    assert candidate is not None
    assert candidate["intent_plan"] == "helper"
    assert get_subscription(user_id) is None

    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot') is True

    subscription = get_subscription(user_id)
    assert subscription["telegram_charge_id"] == charge
    assert subscription["expires_at"] == expiry.isoformat()
    assert subscription["auto_renew"] == 1
    assert get_telegram_payment_event_status(charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    chain = get_telegram_subscription_chain(charge)
    assert chain["state"] == "active"
    assert chain["auto_renew"] == "enabled"
    assert not claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    with pytest.raises(ValueError, match="not confirmed"):
        recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id)["expires_at"] == expiry.isoformat()


def test_payment_recovery_is_blocked_after_account_close_fence(commercial_db):
    user_id = 8840
    payload = "recovery-account-close-payload"
    charge = "recovery-account-close-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    commercial_storage.begin_account_close(user_id)

    assert prepare_payment_recovery_confirmation(charge, 9001) is None
    assert not claim_payment_recovery_confirmation(charge, 9001, False, bot_identity='test-bot')
    with pytest.raises(ValueError, match="blocked by the authorization fence"):
        recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id) is None


def test_first_payment_recovery_rejects_malformed_recurring_consent(commercial_db):
    user_id = 8843
    payload = "recovery-malformed-consent-payload"
    charge = "recovery-malformed-consent-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET recurring_consent_text_hash='not-a-hash' "
            "WHERE payload=?",
            (payload,),
        )
        conn.commit()

    assert prepare_payment_recovery_confirmation(charge, 9001) is None
    assert list_payment_recovery_confirmations() == []
    assert get_subscription(user_id) is None


def test_failed_intent_recovery_does_not_partially_update_on_malformed_payment_consent(commercial_db):
    user_id = 8844
    payload = "recovery-failed-intent-malformed-payment-consent"
    charge = "recovery-failed-intent-malformed-payment-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry)

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET status='failed',"
            "recurring_consent_version=NULL,recurring_consent_text_hash=NULL,"
            "recurring_consent_accepted_at=NULL,recurring_consent_action_id=NULL,"
            "recurring_consent_period_days=NULL WHERE payload=?",
            (payload,),
        )
        conn.execute(
            "UPDATE payments SET recurring_consent_version=?,"
            "recurring_consent_text_hash=?,recurring_consent_accepted_at=?,"
            "recurring_consent_action_id=?,recurring_consent_period_days=? "
            "WHERE charge_id=?",
            (
                "2026-12-29-v1", "malformed", utc_now().isoformat(),
                "invalid-consent", 30, charge,
            ),
        )
        conn.commit()

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(
        charge, 9001, False, bot_identity="test-bot"
    )
    with pytest.raises(ValueError, match="evidence changed or is not eligible"):
        recover_confirmed_first_payment(
            charge, 9001, bot_identity="test-bot"
        )
    assert get_payment_intent(payload)["status"] == "failed"
    payment = get_payment_by_charge_id(charge)
    assert payment["status"] == "paid"
    # Consent evidence is intentionally not exposed by the public payment getter.
    # Inspect persisted fields directly to prove recovery made no partial mutation.
    with storage.get_db() as conn:
        consent = conn.execute(
            "SELECT recurring_consent_text_hash,recurring_consent_action_id "
            "FROM payments WHERE charge_id=?",
            (charge,),
        ).fetchone()
    assert consent["recurring_consent_text_hash"] == "malformed"
    assert consent["recurring_consent_action_id"] == "invalid-consent"
    assert get_subscription(user_id) is None
    assert get_telegram_payment_event_status(charge) == "needs_review"
    confirmation = list_payment_recovery_confirmations()
    assert len(confirmation) == 1
    assert confirmation[0]["status"] == "processing"


def test_payment_recovery_claim_serializes_behind_account_close_fence(commercial_db, monkeypatch):
    from sqlite_payment_capabilities import create_sqlite_transaction_manager

    user_id = 8844
    payload = "recovery-close-race-payload"
    charge = "recovery-close-race-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None

    fence_written = Event()
    claim_begin_attempted = Event()
    allow_close_commit = Event()

    def close_account():
        with commercial_storage._user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.lifecycle.begin_account_close_for_user(
                user_id=user_id, now=utc_now()
            )
            fence_written.set()
            if not allow_close_commit.wait(timeout=10):
                raise TimeoutError("test did not release account-close transaction")

    class RecoveryConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql == "BEGIN IMMEDIATE":
                claim_begin_attempted.set()
            return super().execute(sql, parameters)

    def recovery_connection():
        connection = sqlite3.connect(
            storage.DB_PATH, factory=RecoveryConnection
        )
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(
        commercial_storage,
        "_payment_recovery_transaction_manager",
        lambda: create_sqlite_transaction_manager(recovery_connection),
    )

    def claim_recovery():
        if not fence_written.wait(timeout=10):
            raise TimeoutError("account-close fence was not written")
        return claim_payment_recovery_confirmation(charge, 9001, False, bot_identity='test-bot')

    with ThreadPoolExecutor(max_workers=2) as pool:
        close_future = pool.submit(close_account)
        assert fence_written.wait(timeout=10)
        claim_future = pool.submit(claim_recovery)
        assert claim_begin_attempted.wait(timeout=10)
        assert not claim_future.done()
        allow_close_commit.set()
        close_future.result(timeout=10)
        assert claim_future.result(timeout=10) is False

    assert get_subscription(user_id) is None
    with storage.get_db() as conn:
        fence = conn.execute(
            "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert fence["dispatch_blocked"] == 1
    assert fence["reason"] == "account_close"


def test_payment_recovery_confirmation_cannot_be_claimed_after_privacy_revoke(commercial_db):
    user_id = 8842
    payload = "recovery-privacy-revoke-payload"
    charge = "recovery-privacy-revoke-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    commercial_storage.revoke_privacy_consent(user_id)

    assert not claim_payment_recovery_confirmation(charge, 9001, False, bot_identity='test-bot')
    with pytest.raises(ValueError, match="blocked by the authorization fence"):
        recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id) is None


def test_first_payment_recovery_uses_retained_payment_consent_when_intent_evidence_is_absent(commercial_db):
    user_id = 8841
    payload = "recovery-retained-consent-payload"
    charge = "recovery-retained-consent-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry)

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET status='paid',recurring_consent_version=NULL,"
            "recurring_consent_text_hash=NULL,recurring_consent_accepted_at=NULL,"
            "recurring_consent_action_id=NULL,recurring_consent_period_days=NULL "
            "WHERE payload=?",
            (payload,),
        )
        conn.execute(
            "UPDATE payments SET recurring_consent_version=?,"
            "recurring_consent_text_hash=?,recurring_consent_accepted_at=?,"
            "recurring_consent_action_id=?,recurring_consent_period_days=? "
            "WHERE charge_id=?",
            (
                "2026-12-29-v1", "b" * 64, utc_now().isoformat(),
                "retained-payment-consent", 30, charge,
            ),
        )
        conn.commit()

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id)["auto_renew"] == 1
    with storage.get_db() as conn:
        payment_consent = conn.execute(
            "SELECT recurring_consent_version,recurring_consent_action_id "
            "FROM payments WHERE charge_id=?",
            (charge,),
        ).fetchone()
    assert payment_consent["recurring_consent_version"] == "2026-12-29-v1"
    assert payment_consent["recurring_consent_action_id"] == "retained-payment-consent"


def test_first_payment_recovery_rejects_mismatched_existing_chain_identity(commercial_db):
    user_id = 8830
    payload = "recovery-chain-identity-payload"
    charge = "recovery-chain-identity-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry)

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET plan='premium' WHERE initial_charge_id=?",
            (charge,),
        )
        conn.commit()

    assert prepare_payment_recovery_confirmation(charge, 9001) is None
    assert list_payment_recovery_confirmations() == []
    assert get_subscription(user_id) is None


def test_first_payment_recovery_revalidates_chain_after_claim(commercial_db):
    user_id = 8831
    payload = "recovery-chain-race-payload"
    charge = "recovery-chain-race-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry)

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET amount=301 WHERE initial_charge_id=?",
            (charge,),
        )
        conn.commit()

    with pytest.raises(ValueError, match="chain identity"):
        recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id) is None
    assert get_telegram_payment_event_status(charge) == "needs_review"
    assert release_payment_recovery_confirmation(charge, 9001)


def test_orphaned_first_payment_recovery_creates_missing_ledger_atomically(commercial_db):
    user_id = 8820
    _seed_test_open_fence(user_id)
    payload = "orphan-recovery-payload"
    charge = "orphan-recovery-charge"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert mark_telegram_payment_event_review(charge, "interrupted before payment ledger write")
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at,reason,status,created_at) "
            "VALUES (?,?,?,?,?,1,1,?,'orphan event recovery','needs_review',?)",
            (charge,user_id,payload,"XTR",300,expiry.isoformat(),utc_now().isoformat()),
        )
        conn.commit()

    assert get_payment_by_charge_id(charge) is None
    candidate = prepare_payment_recovery_confirmation(charge, 9001)
    assert candidate is not None
    assert candidate["recovery_mode"] == "missing_payment_record"
    assert not claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    assert claim_payment_recovery_confirmation(charge, 9001, False, bot_identity='test-bot')
    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot') is True

    payment = get_payment_by_charge_id(charge)
    assert payment["status"] == "paid"
    assert get_payment_intent(payload)["status"] == "paid"
    subscription = get_subscription(user_id)
    assert subscription["telegram_charge_id"] == charge
    assert subscription["auto_renew"] == 0
    assert get_telegram_payment_event_status(charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    chain = get_telegram_subscription_chain(charge)
    assert chain["state"] == "active"
    assert chain["auto_renew"] == "disabled"
    assert prepare_payment_recovery_confirmation(charge, 9001) is None


def test_payment_recovery_queue_excludes_terminal_confirmation_statuses(commercial_db):
    with storage.get_db() as conn:
        for charge_id, status in (
            ("recovery-queue-pending", "pending"),
            ("recovery-queue-processing", "processing"),
            ("recovery-queue-resolved", "resolved"),
            ("recovery-queue-expired", "expired"),
        ):
            conn.execute(
                "INSERT INTO payment_recovery_confirmations "
                "(charge_id,user_id,admin_id,created_at,status) VALUES (?,?,?,? ,?)",
                (charge_id, 9901, 9001, utc_now().isoformat(), status),
            )
        conn.commit()

    rows = list_payment_recovery_confirmations()
    assert {row["charge_id"] for row in rows} == {
        "recovery-queue-pending",
        "recovery-queue-processing",
    }
    assert {row["status"] for row in rows} == {"pending", "processing"}


def test_payment_recovery_confirmation_lease_can_be_reclaimed_only_when_stale(commercial_db):
    user_id = 8815
    charge = "recovery-lease-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id,"recovery-lease-payload",charge,utc_now()+timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    rows = list_payment_recovery_confirmations()
    assert len(rows) == 1 and rows[0]["status"] == "processing"

    # A live processing lease cannot be replaced by a second prepare step.
    assert prepare_payment_recovery_confirmation(charge, 9001) is None
    with storage.get_db() as conn:
        old = (utc_now() - timedelta(minutes=11)).isoformat()
        conn.execute(
            "UPDATE payment_recovery_confirmations SET created_at=? WHERE charge_id=?",
            (old,charge),
        )
        conn.commit()

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    rows = list_payment_recovery_confirmations()
    assert rows[0]["status"] == "pending"
    assert rows[0]["auto_renew"] is None
    assert claim_payment_recovery_confirmation(charge, 9001, False, bot_identity='test-bot')
    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert list_payment_recovery_confirmations() == []


def test_confirmed_first_payment_recovery_preserves_verified_disabled_auto_renew(commercial_db):
    user_id = 8814
    charge = "recovery-disabled-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(
        user_id,"recovery-disabled-payload",charge,expiry
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, False, bot_identity='test-bot')
    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id)["auto_renew"] == 0
    chain = get_telegram_subscription_chain(charge)
    assert chain["auto_renew"] == "disabled"
    assert chain["state"] == "active"


def test_confirmed_first_payment_recovery_rejects_active_other_subscription(commercial_db):
    user_id = 8812
    first_payload = "recovery-active-first"
    first_charge = "recovery-active-first-charge"
    second_payload = "recovery-active-second"
    second_charge = "recovery-active-second-charge"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, first_payload)
    assert activate_subscription(
        charge_id=first_charge,payload=first_payload,user_id=user_id,plan="helper",
        currency="XTR",amount=300,expires_at=expiry,
    )
    _seed_recoverable_confirmed_first_payment(
        user_id, second_payload, second_charge, expiry + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(second_charge, 9001) is None
    assert get_subscription(user_id)["telegram_charge_id"] == first_charge


def test_confirmed_first_payment_recovery_releases_claim_after_safe_failure(commercial_db):
    user_id = 8813
    charge = "recovery-release-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id,"recovery-release-payload",charge,utc_now()+timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')
    assert release_payment_recovery_confirmation(charge, 9001)
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')


def test_unmatched_confirmed_payment_is_refundable_without_inventing_product_plan(commercial_db):
    assert record_telegram_payment_event(
        charge_id="unmatched-confirmed-charge",
        payload="unknown-payload",
        user_id=8121,
        currency="XTR",
        amount=777,
        is_recurring=True,
        is_first_recurring=None,
        expires_at=None,
    )
    assert mark_telegram_payment_event_review(
        "unmatched-confirmed-charge", "No matching local invoice intent"
    )
    assert record_confirmed_payment_for_review(
        charge_id="unmatched-confirmed-charge",
        payload="unknown-payload",
        user_id=8121,
        currency="XTR",
        amount=777,
        is_recurring=True,
        is_first_recurring=None,
        expires_at=None,
        reason="No matching local invoice intent",
    )
    payment = get_payment_by_charge_id("unmatched-confirmed-charge")
    assert payment["user_id"] == 8121
    assert payment["plan"] == "unmatched"
    assert payment["status"] == "paid"
    assert get_subscription(8121) is None
    review = list_confirmed_payment_reviews(8121)[0]
    assert review["payload"] == "unknown-payload"
    assert review["amount"] == 777
    assert review["expires_at"] is None

    assert mark_payment_refund_pending("unmatched-confirmed-charge")
    assert mark_payment_refunded("unmatched-confirmed-charge")
    assert get_payment_by_charge_id("unmatched-confirmed-charge")["status"] == "refunded"
    assert get_subscription(8121) is None
    assert list_confirmed_payment_reviews(8121) == []
    assert get_telegram_payment_event_status("unmatched-confirmed-charge") == "processed"
    assert not has_unresolved_payment_activity(8121)


def test_failed_invoice_link_releases_pending_intent(commercial_db):
    assert create_payment_intent(8102, "helper", 300, "failed-link")
    from commercial_storage import mark_payment_intent_failed
    assert mark_payment_intent_failed("failed-link")
    assert not mark_payment_intent_failed("failed-link")
    assert get_payment_intent("failed-link")["status"] == "failed"
    assert create_payment_intent(8102, "premium", 500, "retry-link")


def test_expired_pending_intent_can_be_replaced(commercial_db, monkeypatch):
    from datetime import timedelta
    from commercial_storage import mark_payment_intent_failed
    assert create_payment_intent(8103, "helper", 300, "old-pending")
    old_time = utc_now() - timedelta(minutes=31)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET created_at=? WHERE payload='old-pending'",
            (old_time.isoformat(),),
        )
        conn.commit()
    assert create_payment_intent(8103, "premium", 500, "new-pending")
    assert get_payment_intent("old-pending")["status"] == "expired"


def test_payment_intent_and_subscription_activation_are_idempotent(commercial_db):
    create_payment_intent(123, "helper", 300, "payload-123")
    intent = get_payment_intent("payload-123")
    assert intent["status"] == "pending"
    assert intent["amount"] == 300

    expiry = utc_now() + timedelta(days=30)
    assert activate_subscription(
        charge_id="charge-1",
        payload="payload-123",
        user_id=123,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert not activate_subscription(
        charge_id="charge-1",
        payload="payload-123",
        user_id=123,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    with pytest.raises(ValueError, match="not payable"):
        activate_subscription(
            charge_id="charge-replay",
            payload="payload-123",
            user_id=123,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry,
        )
    assert get_subscription(123)["plan"] == "helper"

    # A recurring charge extends access but keeps the original charge ID,
    # which Telegram requires when the bot cancels auto-renewal.
    assert activate_subscription(
        charge_id="charge-2",
        payload="payload-123",
        user_id=123,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry + timedelta(days=30),
        is_first_recurring=False,
    )
    renewed = get_subscription(123)
    assert renewed["telegram_charge_id"] == "charge-1"
    chains = list_telegram_subscription_chains(123)
    assert len(chains) == 1
    assert chains[0]["initial_charge_id"] == "charge-1"
    assert chains[0]["last_charge_id"] == "charge-2"
    assert chains[0]["expires_at"] == (expiry + timedelta(days=30)).isoformat()
    assert chains[0]["auto_renew"] == "enabled"
    mark_subscription_cancelled(123, "charge-1")
    assert get_subscription(123)["auto_renew"] == 0
    assert list_telegram_subscription_chains(123)[0]["auto_renew"] == "disabled"


def test_subscription_cancellation_requires_exact_atomic_chain_match(commercial_db):
    user_id = 1234
    payload = "cancel-atomic-payload"
    charge_id = "cancel-atomic-charge"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )

    assert mark_subscription_cancelled(user_id, "wrong-charge") is False
    assert get_subscription(user_id)["auto_renew"] == 1
    assert list_telegram_subscription_chains(user_id)[0]["auto_renew"] == "enabled"

    # An existing chain without its matching entitlement must not be
    # treated as a successful cancellation or changed on its own.
    with storage.get_db() as conn:
        storage._execute(
            conn, "DELETE FROM subscriptions WHERE user_id=?", (user_id,)
        )
        conn.commit()

    assert mark_subscription_cancelled(user_id, charge_id) is False
    assert list_telegram_subscription_chains(user_id)[0]["auto_renew"] == "enabled"


def test_subscription_chain_list_projection_excludes_internal_payload_and_reason(commercial_db):
    now = utc_now().isoformat()
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,review_reason,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "admin-chain-projection", 8820, "private-invoice-payload", "helper",
                "XTR", 300, "admin-chain-projection", now, None, "unknown",
                "review_required", "internal provider evidence reason", now, now,
            ),
        )
        conn.commit()

    rows = list_telegram_subscription_chains(8820)

    assert len(rows) == 1
    assert rows[0]["initial_charge_id"] == "admin-chain-projection"
    assert rows[0]["user_id"] == 8820
    assert rows[0]["state"] == "review_required"
    assert "invoice_payload" not in rows[0].keys()
    assert "review_reason" not in rows[0].keys()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"user_id": 999},
        {"plan": "premium"},
        {"currency": "RUB"},
        {"amount": 301},
    ],
)
def test_subscription_rejects_mismatched_payment_intent(commercial_db, kwargs):
    create_payment_intent(123, "helper", 300, "payload-123")
    values = {
        "charge_id": "charge-2",
        "payload": "payload-123",
        "user_id": 123,
        "plan": "helper",
        "currency": "XTR",
        "amount": 300,
        "expires_at": utc_now() + timedelta(days=30),
    }
    values.update(kwargs)
    with pytest.raises(ValueError):
        activate_subscription(**values)
    assert get_subscription(123) is None


@pytest.mark.parametrize(
    "table_name",
    ["subscriptions", "telegram_subscription_chains"],
)
def test_renewal_rolls_back_if_either_entitlement_ledger_update_is_skipped(
    commercial_db, table_name
):
    user_id = 7788
    payload = f"renewal-atomic-{table_name}"
    first_charge = f"renewal-atomic-first-{table_name}"
    renewal_charge = f"renewal-atomic-next-{table_name}"
    first_expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=first_expiry,
    )

    with storage.get_db() as conn:
        storage._execute(
            conn,
            f"CREATE TRIGGER skip_renewal_update BEFORE UPDATE ON {table_name} "
            f"WHEN OLD.user_id={user_id} BEGIN SELECT RAISE(IGNORE); END",
        )
        conn.commit()

    with pytest.raises(ValueError, match="subscription|chain|renewal"):
        activate_subscription(
            charge_id=renewal_charge,
            payload=payload,
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=first_expiry + timedelta(days=30),
            is_first_recurring=False,
        )

    assert get_payment_by_charge_id(renewal_charge) is None
    current = get_subscription(user_id)
    assert current["last_payment_charge_id"] == first_charge
    assert current["expires_at"] == first_expiry.isoformat()
    chain = list_telegram_subscription_chains(user_id)[0]
    assert chain["last_charge_id"] == first_charge
    assert chain["expires_at"] == first_expiry.isoformat()


def test_refund_only_revokes_subscription_backed_by_refunded_charge(commercial_db):
    create_payment_intent(777, "helper", 300, "refund-payload")
    activate_subscription(
        charge_id="refund-charge",
        payload="refund-payload",
        user_id=777,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    activate_subscription(
        charge_id="refund-charge-renewal",
        payload="refund-payload",
        user_id=777,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=60),
        is_first_recurring=False,
    )

    current = get_subscription(777)
    assert current["telegram_charge_id"] == "refund-charge"
    assert current["last_payment_charge_id"] == "refund-charge-renewal"
    assert get_payment_by_charge_id("refund-charge")["status"] == "paid"

    # A refund must be reserved before it can be finalized.
    assert mark_payment_refund_pending("refund-charge")
    assert mark_payment_refund_pending("refund-charge")
    assert mark_payment_refunded("refund-charge")
    assert get_payment_by_charge_id("refund-charge")["status"] == "refunded"
    assert get_subscription(777) is not None
    chain = list_telegram_subscription_chains(777)[0]
    assert chain["state"] == "review_required"
    assert "refund-charge" in get_telegram_subscription_chain(chain["initial_charge_id"])["review_reason"]
    assert mark_payment_refunded("refund-charge")

    # Refunding the charge that backs the current entitlement revokes it.
    assert mark_payment_refund_pending("refund-charge-renewal")
    assert mark_payment_refunded("refund-charge-renewal")
    assert get_payment_by_charge_id("refund-charge-renewal")["status"] == "refunded"
    assert get_subscription(777) is None
    chain = list_telegram_subscription_chains(777)[0]
    assert chain["state"] == "review_required"
    assert "refund-charge-renewal" in get_telegram_subscription_chain(chain["initial_charge_id"])["review_reason"]


def test_existing_confirmed_review_conflict_is_not_reused_for_different_event(commercial_db):
    user_id = 7793
    charge_id = "review-row-conflict-charge"
    payload = "review-row-conflict-payload"
    expiry = utc_now() + timedelta(days=30)
    assert record_telegram_payment_event(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'needs_review',?)",
            (
                charge_id, 7993, "different-review-payload", "XTR", 300,
                1, 1, expiry.isoformat(), "old conflicting row", utc_now().isoformat(),
            ),
        )
        conn.commit()

    assert record_confirmed_payment_for_review(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="new event review",
    ) is False

    assert get_telegram_payment_event_status(charge_id) == "needs_review"
    with storage.get_db() as conn:
        review = conn.execute(
            "SELECT user_id,payload,reason,status FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        event = conn.execute(
            "SELECT failure_reason FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
    assert tuple(review) == (7993, "different-review-payload", "old conflicting row", "needs_review")
    assert "identity conflicts" in event["failure_reason"].lower()


def test_duplicate_confirmed_review_reopens_matching_review_and_event(commercial_db):
    user_id = 7794
    charge_id = "review-row-reopen-charge"
    payload = "review-row-reopen-payload"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert record_confirmed_payment_for_review(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="initial review",
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=?",
            (utc_now().isoformat(), charge_id),
        )
        conn.execute(
            "UPDATE telegram_payment_events SET status='received',failure_reason=NULL "
            "WHERE charge_id=?",
            (charge_id,),
        )
        conn.commit()

    assert record_confirmed_payment_for_review(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="retry after interrupted review",
    ) is False

    assert get_telegram_payment_event_status(charge_id) == "needs_review"
    review = list_confirmed_payment_reviews(user_id)[0]
    assert review["charge_id"] == charge_id
    assert review["reason"] == "retry after interrupted review"


def test_confirmed_review_promotion_updates_event_and_review_atomically(commercial_db):
    user_id = 7795
    charge_id = "review-atomic-promotion-charge"
    payload = "review-atomic-promotion-payload"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    assert record_confirmed_payment_for_review(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="operator review required",
    )
    assert get_telegram_payment_event_status(charge_id) == "needs_review"
    review = list_confirmed_payment_reviews(user_id)[0]
    assert review["charge_id"] == charge_id
    assert review["reason"] == "operator review required"

def test_confirmed_review_rechecks_durable_event_identity_under_user_lock(commercial_db):
    user_id = 7790
    payload = "confirmed-review-event-identity"
    expiry = utc_now() + timedelta(days=30)
    assert record_telegram_payment_event(
        charge_id="confirmed-review-event-identity-charge",
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    assert record_confirmed_payment_for_review(
        charge_id="confirmed-review-event-identity-charge",
        payload=payload + "-stale",
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="stale event snapshot",
    ) is False

    assert get_telegram_payment_event_status("confirmed-review-event-identity-charge") == "needs_review"
    assert get_payment_by_charge_id("confirmed-review-event-identity-charge") is None
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("confirmed-review-event-identity-charge",),
        ).fetchone()[0] == 0


def test_confirmed_review_replay_for_refunded_charge_does_not_reopen_payment(commercial_db):
    user_id = 7791
    payload = "refunded-review-replay"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id="refunded-review-charge",
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert mark_payment_refund_pending("refunded-review-charge")
    assert mark_payment_refunded("refunded-review-charge")
    assert record_telegram_payment_event(
        charge_id="refunded-review-charge",
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    assert record_confirmed_payment_for_review(
        charge_id="refunded-review-charge",
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="late confirmed event",
    ) is False

    assert get_payment_by_charge_id("refunded-review-charge")["status"] == "refunded"
    assert get_subscription(user_id) is None
    assert get_telegram_payment_event_status("refunded-review-charge") == "processed"
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("refunded-review-charge",),
        ).fetchone()[0] == 0


def test_conflicting_confirmed_review_for_refunded_charge_stays_in_inbox(commercial_db):
    user_id = 7792
    payload = "refunded-review-conflict"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id="refunded-review-conflict-charge",
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert mark_payment_refund_pending("refunded-review-conflict-charge")
    assert mark_payment_refunded("refunded-review-conflict-charge")
    assert record_telegram_payment_event(
        charge_id="refunded-review-conflict-charge",
        payload=payload + "-wrong",
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )

    assert record_confirmed_payment_for_review(
        charge_id="refunded-review-conflict-charge",
        payload=payload + "-wrong",
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="conflicting late event",
    ) is False

    assert get_payment_by_charge_id("refunded-review-conflict-charge")["status"] == "refunded"
    assert get_subscription(user_id) is None
    assert get_telegram_payment_event_status("refunded-review-conflict-charge") == "needs_review"
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM confirmed_payment_reviews WHERE charge_id=?",
            ("refunded-review-conflict-charge",),
        ).fetchone()[0] == 0


def test_refunding_intermediate_renewal_flags_its_chain_and_preserves_latest_access(commercial_db):
    user_id = 778
    payload = "three-payment-chain"
    create_payment_intent(user_id, "helper", 300, payload)
    first_expiry = utc_now() + timedelta(days=30)
    middle_expiry = utc_now() + timedelta(days=60)
    latest_expiry = utc_now() + timedelta(days=90)
    assert activate_subscription(
        charge_id="chain-first", payload=payload, user_id=user_id,
        plan="helper", currency="XTR", amount=300, expires_at=first_expiry,
    )
    assert activate_subscription(
        charge_id="chain-middle", payload=payload, user_id=user_id,
        plan="helper", currency="XTR", amount=300, expires_at=middle_expiry,
        is_first_recurring=False,
    )
    assert activate_subscription(
        charge_id="chain-latest", payload=payload, user_id=user_id,
        plan="helper", currency="XTR", amount=300, expires_at=latest_expiry,
        is_first_recurring=False,
    )

    assert mark_payment_refund_pending("chain-middle")
    assert mark_payment_refunded("chain-middle")

    entitlement = get_subscription(user_id)
    assert entitlement is not None
    assert entitlement["last_payment_charge_id"] == "chain-latest"
    chain = get_telegram_subscription_chain("chain-first")
    assert chain["state"] == "review_required"
    assert "chain-middle" in chain["review_reason"]


def test_refund_state_requires_pending_and_finalizes_once(commercial_db):
    create_payment_intent(7771, "helper", 300, "refund-state-payload")
    assert activate_subscription(
        charge_id="refund-state-charge",
        payload="refund-state-payload",
        user_id=7771,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    # Finalization is forbidden until a refund has been durably reserved.
    assert not mark_payment_refunded("refund-state-charge")
    assert get_payment_by_charge_id("refund-state-charge")["status"] == "paid"

    # Reserving is idempotent while pending; finalization is idempotent after success.
    assert mark_payment_refund_pending("refund-state-charge")
    assert mark_payment_refund_pending("refund-state-charge")
    assert get_payment_by_charge_id("refund-state-charge")["status"] == "refund_pending"
    assert mark_payment_refunded("refund-state-charge")
    assert mark_payment_refunded("refund-state-charge")
    assert not mark_payment_refund_pending("refund-state-charge")
    assert get_payment_by_charge_id("refund-state-charge")["status"] == "refunded"


def test_parallel_refund_finalization_is_idempotent(commercial_db):
    create_payment_intent(7772, "helper", 300, "refund-parallel-payload")
    assert activate_subscription(
        charge_id="refund-parallel-charge",
        payload="refund-parallel-payload",
        user_id=7772,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert mark_payment_refund_pending("refund-parallel-charge")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: mark_payment_refunded("refund-parallel-charge"),
                range(2),
            )
        )
    assert results == [True, True]
    assert get_payment_by_charge_id("refund-parallel-charge")["status"] == "refunded"


def test_ai_reservations_serialize_global_quota_and_budget(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "1")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")

    # Distinct users contend for one global slot and one-ruble reservation.
    user_ids = list(range(9100, 9112))
    with ThreadPoolExecutor(max_workers=len(user_ids)) as pool:
        results = list(pool.map(lambda uid: reserve_ai_request(uid, 10, 100), user_ids))
    assert sum(results) == 1


def test_action_plan_and_progress(commercial_db):
    assert add_plan_tasks(123, ["Составить бюджет", "Проверить расходы"]) == 2
    tasks = list_tasks(123)
    assert len(tasks) == 2
    assert all(len(task["task_id"]) == 32 for task in tasks)
    assert len({task["task_id"] for task in tasks}) == 2
    assert task_progress(123) == (0, 2)
    assert complete_task(123, tasks[0]["task_id"])
    assert not complete_task(123, tasks[0]["task_id"])
    assert task_progress(123) == (1, 2)
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT task_revision FROM action_tasks WHERE task_id=?",
            (tasks[0]["task_id"],),
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT schedule_revision FROM task_reminders WHERE task_id=?",
            (tasks[0]["task_id"],),
        ).fetchone()[0] == 2
        assert tuple(conn.execute(
            "SELECT MIN(task_revision),MAX(task_revision) FROM action_tasks WHERE user_id=123"
        ).fetchone()) == (1, 2)


def test_ai_consent_and_monthly_quota(commercial_db):
    assert not has_ai_consent(123)
    set_ai_consent(123)
    assert has_ai_consent(123)
    assert consume_ai_quota(123, 2)
    assert consume_ai_quota(123, 2)
    assert not consume_ai_quota(123, 2)
    revoke_ai_consent(123)
    assert not has_ai_consent(123)


def test_terms_acceptance(commercial_db):
    assert not has_accepted_terms(123)
    accept_terms(123)
    assert has_accepted_terms(123)
    assert not has_accepted_terms(123, "future-version")


def test_reminders_are_disabled_by_default_and_can_be_enabled(commercial_db):
    from commercial_storage import get_due_reminders, set_reminders
    assert get_due_reminders() == []
    set_reminders(123, True)
    # First reminder is scheduled 24 hours in the future.
    assert 123 not in get_due_reminders()
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=123"
        ).fetchone()[0] == 1
    set_reminders(123, False)
    assert 123 not in get_due_reminders()
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=123"
        ).fetchone()[0] == 2



def test_financial_snapshots_are_kept_as_history(commercial_db):
    from types import SimpleNamespace
    from models import UserAnswers

    answers = UserAnswers(user_id=123, income=50000)
    first = SimpleNamespace(
        balance_kopecks=1000000,
        debt_ratio=None,
        reserve_months=None,
        level="medium",
    )
    second = SimpleNamespace(
        balance_kopecks=1500000,
        debt_ratio="0.2",
        reserve_months="1.5",
        level="low",
    )
    record_financial_snapshot(123, answers, first)
    record_financial_snapshot(123, answers, second)
    snapshots = get_financial_snapshots(123)
    assert len(snapshots) == 2
    assert {row["balance_kopecks"] for row in snapshots} == {1000000, 1500000}



def test_premium_plan_supports_90_day_horizon(commercial_db):
    from datetime import datetime, timezone

    assert add_plan_tasks(321, ["Шаг 1", "Шаг 2", "Контрольная точка"], horizon_days=90) == 3
    tasks = list_tasks(321)
    latest_due = max(datetime.fromisoformat(row["due_at"]) for row in tasks)
    assert 85 <= (latest_due - datetime.now(timezone.utc)).days <= 91
    with pytest.raises(ValueError):
        add_plan_tasks(321, ["bad"], horizon_days=120)


def _seed_premium_plan_payment(user_id, charge_id, *, latest_charge_id=None):
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=30)).isoformat()
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,'premium','XTR',500,'paid',?)",
            (charge_id, f"payload-{charge_id}", user_id, now.isoformat()),
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,"
            "auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (?,'premium','active',?,?,?,?,?,?)",
            (
                user_id, now.isoformat(), expires_at, charge_id, 0,
                latest_charge_id or charge_id, now.isoformat(),
            ),
        )
        conn.commit()


def test_premium_plan_creation_is_idempotent_for_same_payment_charge(commercial_db):
    user_id = 3211
    charge_id = "telegram-premium-charge-unique"
    _seed_premium_plan_payment(user_id, charge_id)
    titles = [
        "Проверить бюджет",
        "Контрольная точка 30 дней: пересмотри бюджет",
        "Контрольная точка 60 дней: проверь долги",
        "Контрольная точка 90 дней: повтори диагностику",
    ]

    assert add_plan_tasks(
        user_id, titles, horizon_days=90, idempotency_key=charge_id
    ) == len(titles)
    original_tasks = [tuple(row) for row in list_tasks(user_id)]

    assert add_plan_tasks(
        user_id, titles, horizon_days=90, idempotency_key=charge_id
    ) == 0
    assert [tuple(row) for row in list_tasks(user_id)] == original_tasks

    with storage.get_db() as conn:
        revisions = conn.execute(
            "SELECT COUNT(*) FROM action_plan_revisions "
            "WHERE user_id=? AND source='premium_purchase'",
            (user_id,),
        ).fetchone()[0]
    assert revisions == 1


def test_premium_plan_idempotency_key_rejects_different_plan_content(commercial_db):
    user_id = 3212
    charge_id = "telegram-premium-charge-conflict"
    _seed_premium_plan_payment(user_id, charge_id)
    assert add_plan_tasks(
        user_id, ["Первоначальный план"], horizon_days=90,
        idempotency_key=charge_id,
    ) == 1
    original_tasks = [tuple(row) for row in list_tasks(user_id)]

    with pytest.raises(storage.StorageError, match="idempotency key"):
        add_plan_tasks(
            user_id, ["Подменённый план"], horizon_days=90,
            idempotency_key=charge_id,
        )

    assert [tuple(row) for row in list_tasks(user_id)] == original_tasks


def test_premium_plan_creation_skips_charge_that_is_not_subscription_latest(commercial_db):
    user_id = 3213
    charge_id = "telegram-premium-old-charge"
    _seed_premium_plan_payment(
        user_id, charge_id, latest_charge_id="telegram-premium-newer-charge"
    )

    assert add_plan_tasks(
        user_id,
        ["Старый план"],
        horizon_days=90,
        idempotency_key=charge_id,
    ) == 0
    assert list_tasks(user_id) == []

def test_commercial_schema_additive_migrations_preserve_existing_rows(tmp_path, monkeypatch):
    import sqlite3

    db_path = str(tmp_path / "legacy-commercial.sqlite3")
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE subscriptions (user_id BIGINT PRIMARY KEY, plan TEXT NOT NULL, "
            "status TEXT NOT NULL, starts_at TEXT NOT NULL, expires_at TEXT NOT NULL, "
            "telegram_charge_id TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO subscriptions VALUES (1,'helper','active','2026-01-01',"
            "'2027-01-01','charge-old','2026-01-01')"
        )
        conn.execute(
            "CREATE TABLE payments (charge_id TEXT PRIMARY KEY,payload TEXT NOT NULL,"
            "user_id BIGINT NOT NULL,plan TEXT NOT NULL,currency TEXT NOT NULL,"
            "amount BIGINT NOT NULL,created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO payments VALUES ('charge-old','payload-old',1,'helper','XTR',300,'2026-01-01')"
        )
        conn.execute(
            "CREATE TABLE action_tasks (task_id TEXT PRIMARY KEY,user_id BIGINT NOT NULL,"
            "title TEXT NOT NULL,due_at TEXT NOT NULL,status TEXT NOT NULL,"
            "created_at TEXT NOT NULL,completed_at TEXT)"
        )
        conn.execute(
            "INSERT INTO action_tasks VALUES ('legacy-task',1,'Legacy task','2027-01-01','open','2026-01-01',NULL)"
        )
    init_commercial_db()
    with sqlite3.connect(db_path) as conn:
        subscription_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(subscriptions)")
        }
        payment_columns = {row[1] for row in conn.execute("PRAGMA table_info(payments)")}
        assert "auto_renew" in subscription_columns
        assert "status" in payment_columns
        task_columns = {row[1] for row in conn.execute("PRAGMA table_info(action_tasks)")}
        assert "schedule_locked" in task_columns
        assert "plan_id" in task_columns
        assert "supersedes_task_id" in task_columns
        assert conn.execute(
            "SELECT supersedes_task_id FROM action_tasks WHERE task_id='legacy-task'"
        ).fetchone()[0] is None
        assert conn.execute(
            "SELECT schedule_locked FROM action_tasks WHERE task_id='legacy-task'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT plan_id FROM action_tasks WHERE task_id='legacy-task'"
        ).fetchone()[0] == "legacy-1-2026-01-01"
        assert conn.execute(
            "SELECT plan FROM subscriptions WHERE user_id=1"
        ).fetchone()[0] == "helper"
        assert conn.execute(
            "SELECT status FROM payments WHERE charge_id='charge-old'"
        ).fetchone()[0] == "paid"



def test_yandex_ai_configuration_requires_api_key_and_folder(monkeypatch):
    from ai_assistant import ai_is_configured

    monkeypatch.setenv("AI_PROVIDER", "yandex")
    monkeypatch.setenv("AI_BASE_URL", "")
    monkeypatch.delenv("AI_API_KEY", raising=False)
    monkeypatch.delenv("AI_PROJECT_ID", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    assert not ai_is_configured()

    monkeypatch.setenv("AI_API_KEY", "test-key-not-a-real-secret")
    assert not ai_is_configured()
    monkeypatch.setenv("AI_PROJECT_ID", "test-folder")
    assert ai_is_configured()



def test_ai_global_monthly_limit_is_a_hard_ceiling(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "2")
    assert consume_ai_quota(1001, 10)
    assert consume_ai_quota(1002, 10)
    assert not consume_ai_quota(1003, 10)


def test_ai_usage_is_disabled_when_global_limit_is_zero(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "0")
    assert not consume_ai_quota(1001, 10)


def test_ai_ruble_budget_is_required_and_enforced(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")
    assert can_spend_ai_budget(100)
    assert not can_spend_ai_budget(101)
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "0")
    assert not can_spend_ai_budget(1)


def test_ai_cost_accounting_updates_monthly_usage(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    assert consume_ai_quota(2001, 5)
    record_ai_cost(2001, 1200, 250, 18)
    from storage import get_db
    with get_db() as conn:
        row = conn.execute(
            "SELECT input_tokens,output_tokens,cost_kopecks FROM ai_usage WHERE user_id=?",
            (2001,),
        ).fetchone()
    assert row["input_tokens"] == 1200
    assert row["output_tokens"] == 250
    assert row["cost_kopecks"] == 18
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "0.17")
    assert not can_spend_ai_budget(1)


def test_yandex_defaults_to_low_cost_flash_model(monkeypatch):
    from ai_assistant import _provider_config, estimate_max_cost_kopecks
    monkeypatch.setenv("AI_PROVIDER", "yandex")
    monkeypatch.setenv("AI_API_KEY", "test-key-not-a-real-secret")
    monkeypatch.setenv("AI_PROJECT_ID", "test-folder")
    monkeypatch.setenv("AI_BASE_URL", "")
    monkeypatch.delenv("AI_MODEL", raising=False)
    assert _provider_config()[3] == "gpt://test-folder/aliceai-llm-flash"
    assert estimate_max_cost_kopecks("Как составить бюджет?", {"balance_rub": 1000}) > 0


def test_unknown_ai_model_fails_closed(monkeypatch):
    from ai_assistant import ai_is_configured
    monkeypatch.setenv("AI_PROVIDER", "openai_compatible")
    monkeypatch.setenv("AI_API_KEY", "test-key-not-a-real-secret")
    monkeypatch.setenv("AI_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("AI_MODEL", "unpriced-model")
    assert not ai_is_configured()


def test_ai_request_reserves_budget_before_call_and_settles_actual_cost(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "2")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")
    assert reserve_ai_request(3001, 1, 60)
    # The reservation is already counted, so another request cannot exceed the budget.
    assert not reserve_ai_request(3002, 1, 41)
    settle_ai_request(3001, 60, 900, 200, 17)
    assert reserve_ai_request(3002, 1, 83)
    assert not reserve_ai_request(3003, 1, 1)


def test_failed_ai_request_keeps_conservative_reservation(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "2")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "0.50")
    assert reserve_ai_request(4001, 1, 50)
    # If the API times out, caller intentionally does not settle/release the reservation.
    assert not reserve_ai_request(4002, 1, 1)


def test_ai_usage_additive_migration_preserves_existing_counters(tmp_path, monkeypatch):
    import sqlite3

    db_path = str(tmp_path / "legacy-ai-usage.sqlite3")
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE ai_usage (user_id BIGINT NOT NULL, period TEXT NOT NULL, "
            "request_count BIGINT NOT NULL, PRIMARY KEY (user_id,period))"
        )
        conn.execute(
            "INSERT INTO ai_usage (user_id,period,request_count) VALUES (77,'2026-12',4)"
        )

    init_commercial_db()

    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_usage)")}
        row = conn.execute(
            "SELECT request_count,input_tokens,output_tokens,cost_kopecks "
            "FROM ai_usage WHERE user_id=77 AND period='2026-12'"
        ).fetchone()
    assert {"input_tokens", "output_tokens", "cost_kopecks"} <= columns
    assert row == (4, 0, 0, 0)


def test_subscription_refund_linkage_migrates_legacy_commercial_schema(
    tmp_path, monkeypatch
):
    db_path = str(tmp_path / "legacy-commercial.sqlite3")
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE subscriptions ("
            "user_id INTEGER PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL, "
            "starts_at TEXT NOT NULL, expires_at TEXT NOT NULL, "
            "telegram_charge_id TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE payments ("
            "charge_id TEXT PRIMARY KEY, payload TEXT NOT NULL, user_id INTEGER NOT NULL, "
            "plan TEXT NOT NULL, currency TEXT NOT NULL, amount INTEGER NOT NULL, "
            "created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO payments VALUES "
            "('legacy-charge','legacy-payload',777,'helper','XTR',300,'2026-12-01')"
        )
        legacy_expiry = (utc_now() + timedelta(days=30)).isoformat()
        conn.execute(
            "INSERT INTO subscriptions VALUES (?,?,?,?,?,?,?)",
            (
                777, "helper", "active", "2026-12-01T00:00:00+00:00",
                legacy_expiry, "legacy-charge", "2026-12-01",
            ),
        )

    init_commercial_db()

    payment = get_payment_by_charge_id("legacy-charge")
    subscription = get_subscription(777)
    assert payment["status"] == "paid"
    assert subscription["last_payment_charge_id"] == "legacy-charge"
    assert subscription["auto_renew"] == 1


def _seed_account_data():
    storage.init_db()
    with storage.get_db() as conn:
        conn.execute("INSERT INTO user_answers (user_id) VALUES (123)")
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id,answers_json,current_step) "
            "VALUES (123,'{}','income')"
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,updated_at) "
            "VALUES (123,'helper','active','2026-01-01','2027-01-01','charge-123',1,'2026-01-01')"
        )
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES ('charge-123','payload-123',123,'helper','XTR',300,'paid','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES ('charge-123',123,'payload-123','helper','XTR',300,'charge-123','2026-01-01','2027-01-01','enabled','active','2026-01-01','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,status,received_at) "
            "VALUES ('charge-123',123,'payload-123','XTR',300,0,0,'processed','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,reason,status,created_at) "
            "VALUES ('charge-123',123,'payload-123','XTR',300,0,0,'verified','resolved','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES ('charge-123',123,9001,'2026-01-01','completed')"
        )
        conn.execute("INSERT INTO payment_user_locks (user_id) VALUES (123)")
        conn.execute(
            "INSERT INTO payment_intents "
            "(payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES ('pending-123',123,'helper','XTR',300,'pending','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at) "
            "VALUES ('task-123',123,'Task','2027-01-01','open','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO user_reminders (user_id,enabled,next_at,updated_at) "
            "VALUES (123,1,'2027-01-01','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO task_schedule_events "
            "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
            "VALUES ('event-123','task-123',123,'2026-12-01','2027-01-01','manual','2026-12-01')"
        )
        conn.execute(
            "INSERT INTO ai_consents (user_id,consented_at) VALUES (123,'2026-01-01')"
        )
        conn.execute(
            "INSERT INTO terms_acceptances (user_id,accepted_at,version) "
            "VALUES (123,'2026-01-01','v1')"
        )
        conn.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) "
            "VALUES (123,'2026-01-01','2026-12-22')"
        )
        conn.execute(
            "INSERT INTO ai_usage (user_id,period,request_count) VALUES (123,'2026-01',1)"
        )
        conn.execute(
            "INSERT INTO ai_requests "
            "(request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES ('request-123',123,'2026-01',10,'reserved','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO ai_request_reconciliation_confirmations "
            "(request_id,admin_id,created_at,status,outcome,input_tokens,output_tokens,actual_cost_kopecks) "
            "VALUES ('request-123',9001,'2026-01-01','pending',NULL,NULL,NULL,NULL)"
        )
        conn.execute(
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,risk_level) "
            "VALUES ('snapshot-123',123,'2026-01-01',100000,50000,'medium')"
        )
        conn.execute(
            "INSERT INTO action_plan_revisions (plan_id,user_id,source,created_at,new_task_count) "
            "VALUES ('plan-123',123,'diagnostic','2026-01-01',1)"
        )
        conn.execute(
            "INSERT INTO plan_diagnostic_links "
            "(plan_id,user_id,snapshot_id,recorded_at,income_kopecks,balance_kopecks,risk_level) "
            "VALUES ('plan-123',123,'snapshot-123','2026-01-01',100000,50000,'medium')"
        )
        conn.execute(
            "INSERT INTO task_reminders (task_id,user_id,enabled,next_at) "
            "VALUES ('task-123',123,1,'2027-01-01')"
        )
        conn.execute(
            "INSERT INTO expense_breakdowns (user_id,data_json,updated_at,expires_at) "
            "VALUES (123,'{}','2026-01-01','2026-02-01')"
        )
        conn.execute(
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,auto_renew,created_at,status) "
            "VALUES ('recovery-123',123,9001,1,'2026-01-01','pending')"
        )
        conn.commit()


def test_account_deletion_is_atomic_and_retains_payment_ledger(commercial_db):
    _seed_account_data()

    assert mark_subscription_cancelled(123, "charge-123") is True
    delete_account_data(123)

    with storage.get_db() as conn:
        for table in (
            "user_answers", "diagnostic_progress", "task_schedule_events", "action_tasks", "user_reminders",
            "task_reminders", "action_plan_revisions", "plan_diagnostic_links", "expense_breakdowns",
            "ai_consents", "ai_usage", "ai_requests", "terms_acceptances", "privacy_acceptances",
            "payment_intents", "payment_recovery_confirmations", "financial_snapshots",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=123"
            ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_request_reconciliation_confirmations "
            "WHERE request_id='request-123'"
        ).fetchone()[0] == 0
        subscription = conn.execute(
            "SELECT status,auto_renew FROM subscriptions WHERE user_id=123"
        ).fetchone()
        assert tuple(subscription) == ("cancelled", 0)
        assert conn.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=123"
        ).fetchone()[0] == 1
        for table in (
            "telegram_subscription_chains",
            "telegram_payment_events",
            "confirmed_payment_reviews",
            "subscription_cancel_confirmations",
            "payment_user_locks",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=123"
            ).fetchone()[0] == 1
        chain = conn.execute(
            "SELECT auto_renew FROM telegram_subscription_chains WHERE initial_charge_id='charge-123'"
        ).fetchone()
        assert chain["auto_renew"] == "disabled"


def test_account_deletion_rolls_back_every_table_on_failure(commercial_db, monkeypatch):
    _seed_account_data()
    original_execute = commercial_storage._execute

    def fail_before_profile_delete(conn, query, params=()):
        if query.startswith("DELETE FROM user_answers"):
            raise sqlite3.OperationalError("simulated failure")
        return original_execute(conn, query, params)

    monkeypatch.setattr(commercial_storage, "_execute", fail_before_profile_delete)

    with pytest.raises(sqlite3.OperationalError, match="simulated failure"):
        delete_account_data(123)

    with storage.get_db() as conn:
        for table in (
            "user_answers", "diagnostic_progress", "task_schedule_events", "action_tasks", "user_reminders",
            "task_reminders", "action_plan_revisions", "plan_diagnostic_links", "expense_breakdowns",
            "ai_consents", "ai_usage", "ai_requests", "terms_acceptances", "payment_intents",
            "payment_recovery_confirmations", "financial_snapshots",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=123"
            ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_request_reconciliation_confirmations "
            "WHERE request_id='request-123'"
        ).fetchone()[0] == 1
        subscription = conn.execute(
            "SELECT status,auto_renew FROM subscriptions WHERE user_id=123"
        ).fetchone()
        assert tuple(subscription) == ("active", 1)
        assert conn.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=123"
        ).fetchone()[0] == 1


def test_telegram_subscription_updates_only_change_matching_subscription(commercial_db):
    expiry = utc_now() + timedelta(days=30)
    create_payment_intent(4321, "helper", 300, "payload-first")
    assert activate_subscription(
        charge_id="charge-first",
        payload="payload-first",
        user_id=4321,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    assert sync_subscription_auto_renew("payload-first", 4321, False)
    assert get_subscription(4321)["auto_renew"] == 0
    assert sync_subscription_auto_renew("payload-first", 4321, True)
    assert get_subscription(4321)["auto_renew"] == 1

    sync_subscription_auto_renew("payload-first", 4321, False)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE subscriptions SET expires_at=? WHERE user_id=4321",
            ((utc_now() - timedelta(seconds=1)).isoformat(),),
        )
        conn.commit()
    create_payment_intent(4321, "premium", 500, "payload-second")
    assert activate_subscription(
        charge_id="charge-second",
        payload="payload-second",
        user_id=4321,
        plan="premium",
        currency="XTR",
        amount=500,
        expires_at=expiry + timedelta(days=30),
    )
    # A late event for the previous invoice must not change the new subscription.
    assert not sync_subscription_auto_renew("payload-first", 4321, False)
    assert get_subscription(4321)["telegram_charge_id"] == "charge-second"
    assert get_subscription(4321)["auto_renew"] == 1
    assert sync_subscription_auto_renew("payload-second", 4321, False)
    assert get_subscription(4321)["auto_renew"] == 0


def test_subscription_webhook_sync_requires_matching_entitlement_and_chain(commercial_db):
    user_id = 4322
    payload = "webhook-atomic-payload"
    charge_id = "webhook-atomic-charge"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )

    with storage.get_db() as conn:
        storage._execute(
            conn, "DELETE FROM subscriptions WHERE user_id=?", (user_id,)
        )
        conn.commit()

    assert sync_subscription_auto_renew(payload, user_id, False) is False
    assert list_telegram_subscription_chains(user_id)[0]["auto_renew"] == "enabled"


def test_expired_active_subscription_is_still_found_for_cancellation(commercial_db):
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,updated_at) "
            "VALUES (321,'helper','active','2025-01-01','2025-02-01','charge-expired',1,'2025-01-01')"
        )
        conn.commit()

    subscription = get_subscription_for_cancellation(321)

    assert subscription is not None
    assert subscription["telegram_charge_id"] == "charge-expired"
    assert subscription["auto_renew"] == 1


def test_ai_request_ledger_settles_exactly_once(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")

    request_id = begin_ai_request(9091, 5, 60, "2026-12")
    assert request_id
    pending = list_pending_ai_requests()
    assert len(pending) == 1
    assert pending[0]["request_id"] == request_id
    assert pending[0]["reserve_kopecks"] == 60

    assert settle_ai_request_by_id(request_id, 120, 30, 17)
    assert not settle_ai_request_by_id(request_id, 120, 30, 17)
    assert not fail_ai_request_by_id(request_id)

    with storage.get_db() as conn:
        usage = conn.execute(
            "SELECT request_count,input_tokens,output_tokens,cost_kopecks "
            "FROM ai_usage WHERE user_id=9091 AND period='2026-12'"
        ).fetchone()
        ledger = conn.execute(
            "SELECT status,input_tokens,output_tokens,actual_cost_kopecks "
            "FROM ai_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
    assert tuple(usage) == (1, 120, 30, 17)
    assert tuple(ledger) == ("settled", 120, 30, 17)
    assert list_pending_ai_requests() == []


def test_ai_request_ledger_failure_releases_reservation_once(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "0.50")

    request_id = begin_ai_request(9092, 5, 50, "2026-12")
    assert request_id
    assert fail_ai_request_by_id(request_id)
    assert not fail_ai_request_by_id(request_id)
    assert not settle_ai_request_by_id(request_id, 1, 1, 1)

    with storage.get_db() as conn:
        usage = conn.execute(
            "SELECT request_count,cost_kopecks FROM ai_usage "
            "WHERE user_id=9092 AND period='2026-12'"
        ).fetchone()
        ledger = conn.execute(
            "SELECT status,actual_cost_kopecks FROM ai_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
    assert tuple(usage) == (1, 0)
    assert tuple(ledger) == ("failed", 0)
    assert list_pending_ai_requests() == []


def test_ai_reservation_settlement_uses_original_period(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")
    assert reserve_ai_request(9090, 5, 60, "2026-12")
    # Settle after the calendar month has changed: the original period is explicit.
    settle_ai_request(9090, 60, 100, 20, 15, "2026-12")
    with storage.get_db() as conn:
        december = conn.execute(
            "SELECT cost_kopecks,input_tokens,output_tokens FROM ai_usage "
            "WHERE user_id=9090 AND period='2026-12'"
        ).fetchone()
        january = conn.execute(
            "SELECT COUNT(*) FROM ai_usage WHERE user_id=9090 AND period='2027-01'"
        ).fetchone()[0]
    assert tuple(december) == (15, 100, 20)
    assert january == 0


def test_telegram_payment_event_inbox_is_idempotent_and_tracks_review(commercial_db):
    payload = "inbox-payload-1"
    event = {
        "charge_id": "inbox-charge-1",
        "payload": payload,
        "user_id": 8801,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": utc_now() + timedelta(days=30),
    }

    assert record_telegram_payment_event(**event) is True
    assert record_telegram_payment_event(**event) is False
    assert get_telegram_payment_event_status("inbox-charge-1") == "received"
    assert mark_telegram_payment_event_review(
        "inbox-charge-1", "activation interrupted"
    ) is True
    assert get_telegram_payment_event_status("inbox-charge-1") == "needs_review"

    rows = list_pending_telegram_payment_events()
    assert len(rows) == 1
    assert rows[0]["charge_id"] == "inbox-charge-1"
    assert "payload" not in rows[0].keys()
    assert rows[0]["status"] == "needs_review"
    assert rows[0]["failure_reason"] == "activation interrupted"

    # Review state alone is not proof that the paid entitlement was committed.
    assert mark_telegram_payment_event_processed("inbox-charge-1") is False
    assert get_telegram_payment_event_status("inbox-charge-1") == "needs_review"

    assert create_payment_intent(8801, "helper", 300, payload)
    assert activate_subscription(
        charge_id="inbox-charge-1",
        payload=payload,
        user_id=8801,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=event["expires_at"],
    )
    assert mark_telegram_payment_event_processed("inbox-charge-1") is True
    assert mark_telegram_payment_event_processed("inbox-charge-1") is True
    assert list_pending_telegram_payment_events() == []
    # Redelivery of the same event cannot downgrade its processed state.
    assert record_telegram_payment_event(**event) is False
    assert list_pending_telegram_payment_events() == []


def test_get_telegram_payment_event_returns_exact_durable_record(commercial_db):
    event = {
        "charge_id": "inbox-lookup-charge",
        "payload": "inbox-lookup-payload",
        "user_id": 8803,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": False,
        "expires_at": utc_now() + timedelta(days=30),
    }
    assert record_telegram_payment_event(**event)
    row = get_telegram_payment_event(event["charge_id"])
    assert row["charge_id"] == event["charge_id"]
    assert row["user_id"] == event["user_id"]
    assert row["payload"] == event["payload"]
    assert row["is_recurring"] == 1
    assert row["is_first_recurring"] == 0
    assert row["status"] == "received"
    assert get_telegram_payment_event("missing-charge") is None


def test_telegram_payment_event_rejects_charge_id_collision(commercial_db):
    base = {
        "charge_id": "inbox-charge-collision",
        "payload": "inbox-payload-collision",
        "user_id": 8802,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": utc_now() + timedelta(days=30),
    }
    assert record_telegram_payment_event(**base) is True
    conflicting = {**base, "amount": 500}
    with pytest.raises(ValueError, match="conflicts"):
        record_telegram_payment_event(**conflicting)


def test_confirmed_renewal_recovery_extends_exact_chain_atomically(commercial_db):
    user_id = 8821
    _seed_test_open_fence(user_id)
    payload = "recovery-renewal-payload"
    first_charge = "recovery-renewal-first"
    renewal_charge = "recovery-renewal-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    first_event = {
        "charge_id": first_charge,
        "payload": payload,
        "user_id": user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": first_expiry,
    }
    assert record_telegram_payment_event(**first_event)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=first_expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payments SET recurring_consent_version=?,"
            "recurring_consent_text_hash=?,recurring_consent_accepted_at=?,"
            "recurring_consent_action_id=?,recurring_consent_period_days=? "
            "WHERE charge_id=?",
            (
                "2026-12-29-v1", "c" * 64, utc_now().isoformat(),
                "renewal-consent-action", 30, first_charge,
            ),
        )
        conn.commit()

    renewal_event = {
        "charge_id": renewal_charge,
        "payload": payload,
        "user_id": user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": False,
        "expires_at": renewal_expiry,
    }
    assert record_telegram_payment_event(**renewal_event)
    assert mark_telegram_payment_event_review(
        renewal_charge, "simulated interrupted renewal activation"
    )
    assert record_confirmed_payment_for_review(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=renewal_expiry,
        reason="Simulated interrupted renewal activation",
    )

    candidate = prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001)
    assert candidate is not None
    assert candidate["is_first_recurring"] == 0
    assert claim_payment_recovery_confirmation(renewal_charge, 9001, True, bot_identity='test-bot')
    assert recover_confirmed_renewal_payment(renewal_charge, 9001, bot_identity='test-bot')

    subscription = get_subscription(user_id)
    assert subscription["telegram_charge_id"] == first_charge
    assert subscription["last_payment_charge_id"] == renewal_charge
    assert subscription["expires_at"] == renewal_expiry.isoformat()
    assert subscription["auto_renew"] == 1
    chain = get_telegram_subscription_chain(first_charge)
    assert chain["initial_charge_id"] == first_charge
    assert chain["last_charge_id"] == renewal_charge
    assert chain["expires_at"] == renewal_expiry.isoformat()
    assert chain["auto_renew"] == "enabled"
    assert get_telegram_payment_event_status(renewal_charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    assert list_payment_recovery_confirmations() == []
    assert not claim_payment_recovery_confirmation(renewal_charge, 9001, True, bot_identity='test-bot')
    with pytest.raises(ValueError, match="not confirmed"):
        recover_confirmed_renewal_payment(renewal_charge, 9001, bot_identity='test-bot')
    assert get_subscription(user_id)["expires_at"] == renewal_expiry.isoformat()


def test_renewal_recovery_rejects_non_extending_expiry(commercial_db):
    user_id = 8822
    _seed_test_open_fence(user_id)
    payload = "recovery-renewal-reject-payload"
    first_charge = "recovery-renewal-reject-first"
    renewal_charge = "recovery-renewal-reject-next"
    first_expiry = utc_now() + timedelta(days=20)

    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=first_expiry,
    )
    assert record_telegram_payment_event(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=first_expiry,
    )
    assert mark_telegram_payment_event_review(renewal_charge, "simulated")
    assert record_confirmed_payment_for_review(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=first_expiry,
        reason="Non-extending renewal test",
    )
    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is None
    assert get_subscription(user_id)["last_payment_charge_id"] == first_charge
    assert get_telegram_payment_event_status(renewal_charge) == "needs_review"


def test_renewal_recovery_rejects_multiple_chains_for_same_payload(commercial_db):
    user_id = 8823
    _seed_test_open_fence(user_id)
    payload = "recovery-ambiguous-payload"
    first_charge = "recovery-ambiguous-first"
    renewal_charge = "recovery-ambiguous-renewal"
    expiry = utc_now() + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        now = utc_now().isoformat()
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'unknown','review_required',?,?)",
            (
                "recovery-ambiguous-extra", user_id, payload, "helper", "XTR",
                300, "recovery-ambiguous-extra", now, expiry.isoformat(), now, now,
            ),
        )
        conn.commit()

    renewal_expiry = expiry + timedelta(days=30)
    assert record_telegram_payment_event(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=renewal_expiry,
    )
    assert mark_telegram_payment_event_review(renewal_charge, "ambiguous chain test")
    assert record_confirmed_payment_for_review(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=renewal_expiry,
        reason="Ambiguous chain test",
    )
    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is None
    assert get_subscription(user_id)["last_payment_charge_id"] == first_charge
    assert get_telegram_payment_event_status(renewal_charge) == "needs_review"


def test_standard_renewal_rejects_non_extending_expiry(commercial_db):
    user_id = 8824
    payload = "stale-renewal-payload"
    first_charge = "stale-renewal-first"
    stale_charge = "stale-renewal-old"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    with pytest.raises(ValueError, match="does not extend"):
        activate_subscription(
            charge_id=stale_charge,
            payload=payload,
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry,
            is_first_recurring=False,
        )
    assert get_payment_by_charge_id(stale_charge) is None
    current = get_subscription(user_id)
    assert current["telegram_charge_id"] == first_charge
    assert current["last_payment_charge_id"] == first_charge
    assert current["expires_at"] == expiry.isoformat()


def test_delayed_renewal_preserves_previously_disabled_auto_renew(commercial_db):
    user_id = 8825
    payload = "cancelled-before-renewal-payload"
    first_charge = "cancelled-before-renewal-first"
    renewal_charge = "cancelled-before-renewal-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=first_expiry,
    )
    mark_subscription_cancelled(user_id, first_charge)
    assert get_subscription(user_id)["auto_renew"] == 0

    assert activate_subscription(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=renewal_expiry,
        is_first_recurring=False,
    )
    subscription = get_subscription(user_id)
    assert subscription["expires_at"] == renewal_expiry.isoformat()
    assert subscription["last_payment_charge_id"] == renewal_charge
    assert subscription["auto_renew"] == 0
    chain = get_telegram_subscription_chain(first_charge)
    assert chain["auto_renew"] == "disabled"
    assert chain["last_charge_id"] == renewal_charge


def test_unresolved_payment_activity_blocks_new_checkout_until_reconciled(commercial_db):
    user_id = 8826
    payload = "unresolved-activity-payload"
    charge = "unresolved-activity-charge"
    expiry = utc_now() + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert has_unresolved_payment_activity(user_id)

    # The inbox cannot be cleared until the exact paid entitlement is durable.
    assert mark_telegram_payment_event_processed(charge) is False
    assert has_unresolved_payment_activity(user_id)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert mark_telegram_payment_event_processed(charge)
    assert not has_unresolved_payment_activity(user_id)

    assert record_confirmed_payment_for_review(
        charge_id="unresolved-review-charge",
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="Manual review guard test",
    )
    assert has_unresolved_payment_activity(user_id)


def test_orphan_stars_refund_marker_blocks_checkout_until_refunded(commercial_db):
    charge = "orphan-refund-marker"
    user_id = 8827
    payload = "orphan-refund-payload"
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,1,0,'authorized_restore',?)",
            (user_id, utc_now().isoformat()),
        )
        conn.commit()
    assert record_orphan_star_payment_for_refund(charge, user_id, payload, 777)
    assert record_orphan_star_payment_for_refund(charge, user_id, payload, 777)
    with pytest.raises(ValueError, match="conflicts with the local payment ledger"):
        record_orphan_star_payment_for_refund(charge, user_id, "different-payload", 777)
    payment = get_payment_by_charge_id(charge)
    assert payment["plan"] == "unmatched"
    assert payment["status"] == "paid"
    # Currency and amount are intentionally not exposed by the public getter.
    # Verify the durable ledger fields directly without widening that API.
    with storage.get_db() as conn:
        ledger_payment = conn.execute(
            "SELECT currency,amount FROM payments WHERE charge_id=?",
            (charge,),
        ).fetchone()
    assert ledger_payment["currency"] == "XTR"
    assert ledger_payment["amount"] == 777
    assert get_subscription(user_id) is None
    assert has_unresolved_payment_activity(user_id)

    assert mark_payment_refund_pending(charge)
    assert mark_payment_refunded(charge)
    assert get_payment_by_charge_id(charge)["status"] == "refunded"
    assert not has_unresolved_payment_activity(user_id)


def test_orphan_stars_refund_marker_is_rejected_after_account_close_fence(commercial_db):
    user_id = 8830
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,1,0,'authorized_restore',?)",
            (user_id, utc_now().isoformat()),
        )
        conn.commit()

    commercial_storage.begin_account_close(user_id)

    with pytest.raises(AuthorizationFenceConflict, match="blocked by the authorization fence"):
        record_orphan_star_payment_for_refund(
            "orphan-after-close", user_id, "orphan-payload", 500
        )
    assert get_payment_by_charge_id("orphan-after-close") is None


def test_orphan_stars_refund_marker_serializes_before_concurrent_account_close(commercial_db):
    user_id = 8831
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,1,0,'authorized_restore',?)",
            (user_id, utc_now().isoformat()),
        )
        conn.commit()

    manager = commercial_storage._payment_recovery_transaction_manager()
    close_started = Event()

    def close_account():
        close_started.set()
        return commercial_storage.begin_account_close(user_id)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with manager.payment_refund_unit_of_work() as uow:
            fence = uow.authorization_fence.lock_authorization_fence(user_id)
            assert fence.dispatch_blocked is False
            uow.payment.lock_payment_scope(user_id)
            assert uow.refund.record_orphan_star_payment_for_refund(
                charge_id="orphan-before-close",
                user_id=user_id,
                payload="orphan-before-close-payload",
                amount=650,
                now=utc_now(),
            )
            close_future = executor.submit(close_account)
            assert close_started.wait(timeout=2)

        closed_fence = close_future.result(timeout=5)
        assert closed_fence.dispatch_blocked is True

    payment = get_payment_by_charge_id("orphan-before-close")
    assert payment is not None
    assert payment["plan"] == "unmatched"
    assert payment["status"] == "paid"
    with storage.get_db() as conn:
        fence = conn.execute(
            "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert fence["dispatch_blocked"] == 1
    assert fence["reason"] == "account_close"


def test_stale_payment_event_reconciles_only_when_exact_entitlement_exists(commercial_db):
    user_id = 8828
    payload = "stale-inbox-payload"
    charge = "stale-inbox-charge"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    renewal_charge = "stale-inbox-later-renewal"
    renewal_expiry = expiry + timedelta(days=30)
    assert activate_subscription(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=renewal_expiry,
        is_first_recurring=False,
    )
    before = get_subscription(user_id)
    assert get_telegram_payment_event_status(charge) == "received"

    assert reconcile_payment_event_as_processed(charge)
    assert get_telegram_payment_event_status(charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    after = get_subscription(user_id)
    assert after["expires_at"] == before["expires_at"]
    assert after["last_payment_charge_id"] == before["last_payment_charge_id"]
    assert not reconcile_payment_event_as_processed(charge)


def test_stale_payment_event_reconciliation_refuses_without_entitlement(commercial_db):
    user_id = 8829
    payload = "stale-inbox-no-entitlement"
    charge = "stale-inbox-no-entitlement-charge"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert not reconcile_payment_event_as_processed(charge)
    assert get_telegram_payment_event_status(charge) == "received"
    assert get_subscription(user_id) is None


def test_plan_calendar_and_history_preserve_completed_tasks_when_replanning(commercial_db, monkeypatch):
    from datetime import timedelta

    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    moments = iter([base, base + timedelta(days=1), base + timedelta(days=2)])
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: next(moments))
    user_id = 55201

    assert add_plan_tasks(user_id, ["Составить бюджет", "Проверить расходы"], 30) == 2
    first_plan = get_plan_calendar(user_id)
    assert len(first_plan) == 2
    assert complete_task(user_id, first_plan[0]["task_id"]) is True

    assert add_plan_tasks(user_id, ["Повторно оценить бюджет"], 30) == 1
    current = get_plan_calendar(user_id)
    assert len(current) == 1
    assert current[0]["title"] == "Повторно оценить бюджет"
    assert current[0]["status"] == "open"

    history = get_plan_history(user_id)
    assert len(history) == 1
    assert history[0]["total"] == 2
    assert history[0]["completed"] == 1


def test_user_confirmed_archived_task_carry_forward_preserves_archive_and_locks_new_date(
    commercial_db, monkeypatch
):
    from datetime import datetime, timezone
    import commercial_storage

    base = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55213

    assert add_plan_tasks(user_id, ["Сверить расходы", "Проверить долги"], 30) == 2
    old_tasks = get_plan_calendar(user_id)
    carried_source = old_tasks[0]
    completed_source = old_tasks[1]
    assert complete_task(user_id, completed_source["task_id"]) is True

    assert add_plan_tasks(user_id, ["Новый приоритет"], 30) == 1
    archived = get_archived_open_tasks(user_id)
    assert [task["task_id"] for task in archived] == [carried_source["task_id"]]

    new_task_id = carry_forward_archived_task(
        user_id, carried_source["task_id"], 7
    )
    assert new_task_id
    current = get_plan_calendar(user_id)
    carried = next(task for task in current if task["task_id"] == new_task_id)
    assert carried["title"] == carried_source["title"]
    assert carried["status"] == "open"
    assert carried["due_at"] == (base + timedelta(days=7)).isoformat()
    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT schedule_locked,supersedes_task_id FROM action_tasks WHERE task_id=?",
            (new_task_id,),
        ).fetchone()
        old_row = storage._execute(
            conn, "SELECT status FROM action_tasks WHERE task_id=?",
            (carried_source["task_id"],),
        ).fetchone()
    assert row["schedule_locked"] == 1
    assert row["supersedes_task_id"] == carried_source["task_id"]
    assert old_row["status"] == "archived"
    assert get_archived_open_tasks(user_id) == []
    assert carry_forward_archived_task(user_id, carried_source["task_id"], 7) is None


def test_plan_revision_records_previous_open_done_and_new_task_counts(commercial_db, monkeypatch):
    from datetime import datetime, timezone
    import commercial_storage

    base = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55212

    assert add_plan_tasks(user_id, ["Первая задача", "Вторая задача"], 30) == 2
    first = get_plan_calendar(user_id)
    assert complete_task(user_id, first[0]["task_id"]) is True

    assert add_plan_tasks(user_id, ["Новый приоритет"], 30) == 1
    history = get_plan_history(user_id)
    assert len(history) == 1
    revision = history[0]
    assert revision["next_revision_source"] == "manual_rebuild"
    assert revision["previous_open_count"] == 1
    assert revision["previous_done_count"] == 1
    assert revision["new_task_count"] == 1
    assert revision["total"] == 2
    assert revision["completed"] == 1


def test_plan_history_keeps_distinct_generations_with_identical_created_at(commercial_db, monkeypatch):
    from datetime import datetime, timezone
    import commercial_storage

    same_moment = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: same_moment)
    user_id = 55211

    assert add_plan_tasks(user_id, ["Первый план — бюджет", "Первый план — расходы"], 30) == 2
    first_tasks = get_plan_calendar(user_id)
    first_plan_id = first_tasks[0]["plan_id"]
    assert {task["plan_id"] for task in first_tasks} == {first_plan_id}
    assert add_plan_tasks(user_id, ["Второй план — долги"], 30) == 1
    second_plan_id = get_plan_calendar(user_id)[0]["plan_id"]

    history = get_plan_history(user_id)
    assert first_plan_id != second_plan_id
    assert len(history) == 1
    assert history[0]["plan_id"] == first_plan_id
    assert history[0]["total"] == 2
    assert history[0]["completed"] == 0

    assert add_plan_tasks(user_id, ["Третий план — резерв"], 30) == 1
    history = get_plan_history(user_id)
    assert len(history) == 2
    assert {item["plan_id"] for item in history} == {first_plan_id, second_plan_id}


def test_plan_task_rescheduling_updates_only_open_task(commercial_db, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import commercial_storage

    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55202

    assert add_plan_tasks(user_id, ["Проверить бюджет"], 30) == 1
    task = get_plan_calendar(user_id)[0]
    assert reschedule_task(user_id, task["task_id"], 7) is True
    moved = get_plan_calendar(user_id)[0]
    assert moved["due_at"] == (base + timedelta(days=7)).isoformat()

    assert complete_task(user_id, task["task_id"]) is True
    assert reschedule_task(user_id, task["task_id"], 3) is False
    with pytest.raises(ValueError, match="between 1 and 30"):
        reschedule_task(user_id, task["task_id"], 0)


def test_task_reminders_follow_due_date_reschedule_and_completion(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55205

    assert add_plan_tasks(user_id, ["Проверить бюджет"], 30) == 1
    task = get_plan_calendar(user_id)[0]
    set_reminders(user_id, True)
    with storage.get_db() as conn:
        storage._execute(
            conn,
            "UPDATE task_reminders SET next_at=? WHERE task_id=? AND user_id=?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], user_id),
        )
        conn.commit()

    due = get_due_task_reminders()
    assert len(due) == 1
    assert due[0]["task_id"] == task["task_id"]
    assert is_task_reminder_due(user_id, task["task_id"]) is True

    set_reminders(user_id, False)
    assert get_due_task_reminders() == []
    assert is_task_reminder_due(user_id, task["task_id"]) is False
    set_reminders(user_id, True)
    assert is_task_reminder_due(user_id, task["task_id"]) is True

    advance_task_reminder(user_id, task["task_id"])
    assert is_task_reminder_due(user_id, task["task_id"]) is False
    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT next_at,last_sent_at FROM task_reminders WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()
    assert row["next_at"] == (base + timedelta(hours=24)).isoformat()
    assert row["last_sent_at"] == base.isoformat()

    assert reschedule_task(user_id, task["task_id"], 5) is True
    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT next_at,last_sent_at,enabled FROM task_reminders WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()
    assert row["next_at"] == (base + timedelta(days=5)).isoformat()
    assert row["last_sent_at"] is None
    assert row["enabled"] == 1

    assert complete_task(user_id, task["task_id"]) is True
    assert is_task_reminder_due(user_id, task["task_id"]) is False
    with storage.get_db() as conn:
        row = storage._execute(
            conn, "SELECT enabled FROM task_reminders WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()
    assert row["enabled"] == 0


def test_task_reminders_backfill_and_privacy_erasure(commercial_db):
    user_id = 55206
    assert add_plan_tasks(user_id, ["Сверить расходы"], 30) == 1
    task = get_plan_calendar(user_id)[0]

    with storage.get_db() as conn:
        storage._execute(
            conn, "DELETE FROM task_reminders WHERE task_id=?", (task["task_id"],)
        )
        conn.commit()

    init_commercial_db()
    with storage.get_db() as conn:
        restored = storage._execute(
            conn, "SELECT task_id,next_at FROM task_reminders WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()
    assert restored["task_id"] == task["task_id"]
    assert restored["next_at"] == task["due_at"]

    revoke_privacy_consent(user_id)
    with storage.get_db() as conn:
        remaining = storage._execute(
            conn, "SELECT COUNT(*) AS count FROM task_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
        remaining_revisions = storage._execute(
            conn, "SELECT COUNT(*) AS count FROM action_plan_revisions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        remaining_plan_diagnostics = storage._execute(
            conn, "SELECT COUNT(*) AS count FROM plan_diagnostic_links WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert remaining["count"] == 0
    assert remaining_revisions["count"] == 0
    assert remaining_plan_diagnostics["count"] == 0


def test_repeated_diagnostic_archives_old_plan_and_keeps_completion_history(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55204
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    first = UserAnswers(
        user_id=user_id,
        income=70_000,
        essential_expenses=28_000,
        discretionary_expenses=9_000,
        debt_payment=5_000,
        savings=35_000,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_progress(first, "stability")
    first_titles = ["Первый план: бюджет", "Первый план: расходы"]
    assert finalize_diagnostic(first, diagnose(first), first_titles) is True
    first_tasks = list_tasks(user_id)
    assert len(first_tasks) == 2
    first_plan_id = get_plan_calendar(user_id)[0]["plan_id"]
    assert {task["plan_id"] for task in get_plan_calendar(user_id)} == {first_plan_id}
    assert complete_task(user_id, first_tasks[0]["task_id"]) is True

    second = UserAnswers(
        user_id=user_id,
        income=95_000,
        essential_expenses=35_000,
        discretionary_expenses=8_000,
        debt_payment=12_000,
        savings=60_000,
        has_overdue=True,
        income_stability="нестабильный",
        current_step="complete",
    )
    storage.save_progress(second, "stability")
    assert finalize_diagnostic(second, diagnose(second), ["Новый приоритет"]) is True

    second_plan_id = get_plan_calendar(user_id)[0]["plan_id"]
    history = get_plan_history(user_id)
    assert first_plan_id != second_plan_id
    assert len(history) == 1
    assert history[0]["plan_id"] == first_plan_id
    assert history[0]["total"] == 2
    assert history[0]["completed"] == 1
    assert history[0]["next_revision_source"] == "diagnostic_refresh"
    assert history[0]["previous_open_count"] == 1
    assert history[0]["previous_done_count"] == 1
    assert history[0]["new_task_count"] == 1
    assert history[0]["diagnostic_income_kopecks"] == 7_000_000
    assert history[0]["diagnostic_recorded_at"] == base.isoformat()
    assert history[0]["diagnostic_risk_level"] == str(diagnose(first).level)
    assert history[0]["diagnostic_snapshot_id"]
    assert [task["title"] for task in list_tasks(user_id)] == ["Новый приоритет"]


def test_finalize_diagnostic_commits_profile_snapshot_and_tasks_once(commercial_db):
    user_id = 55101
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    result = diagnose(answers)
    titles = list(result.plan)

    assert finalize_diagnostic(answers, result, titles, horizon_days=30) is True
    assert storage.get_user(user_id) == answers
    assert storage.get_progress(user_id) is None
    assert len(get_financial_snapshots(user_id, limit=20)) == 1
    assert len(list_tasks(user_id)) == len(titles)

    # A retry after Telegram delivery failure must not create another snapshot
    # or replace tasks (including any task already marked done).
    existing_tasks = list_tasks(user_id)
    if existing_tasks:
        complete_task(user_id, existing_tasks[0]["task_id"])
    after_completion = list_tasks(user_id)
    assert finalize_diagnostic(answers, result, titles, horizon_days=30) is False
    assert len(get_financial_snapshots(user_id, limit=20)) == 1
    assert list_tasks(user_id) == after_completion


def test_finalize_diagnostic_accepts_tenth_answer_and_deduplication_metadata(commercial_db):
    user_id = 55106
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)

    persisted_answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        income_stability="stable",
        current_step="complete",
    )
    storage.save_progress(persisted_answers, "stability", 987654)

    final_answers = replace(persisted_answers, income_stability="нестабильный")
    final_answers.current_step = "complete"
    result = diagnose(final_answers)

    assert finalize_diagnostic(final_answers, result, list(result.plan)) is True
    assert storage.get_user(user_id) == final_answers
    assert storage.get_progress(user_id) is None
    assert len(get_financial_snapshots(user_id, limit=20)) == 1


def test_finalize_diagnostic_rejects_invalid_tenth_answer(commercial_db):
    user_id = 55107
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    answers = UserAnswers(user_id=user_id, income=80_000, current_step="complete")
    answers.income_stability = "maybe"
    result = diagnose(UserAnswers(user_id=user_id, income=80_000))

    with pytest.raises(ValueError, match="Final income stability answer is invalid"):
        finalize_diagnostic(answers, result, list(result.plan))

    assert storage.get_progress(user_id) is None
    assert storage.get_user(user_id).current_step == "start"
    assert get_financial_snapshots(user_id, limit=20) == []


def test_finalize_diagnostic_rolls_back_profile_progress_snapshot_and_tasks_on_failure(
    commercial_db
):
    user_id = 55102
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    old_task = add_plan_tasks(user_id, ["Существующая задача"])
    assert old_task == 1

    answers = UserAnswers(
        user_id=user_id,
        income=90_000,
        essential_expenses=30_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=60_000,
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    result = diagnose(answers)
    # Finalization writes through the SQLite UoW capability directly, not
    # commercial_storage._execute. Inject the failure at the database boundary
    # so the test exercises the real transaction and rollback path.
    with storage.get_db() as conn:
        conn.execute(
            "CREATE TRIGGER reject_diagnostic_task_insert "
            "BEFORE INSERT ON action_tasks "
            "BEGIN SELECT RAISE(ABORT,'simulated task insert failure'); END"
        )
        conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="simulated task insert failure"):
        finalize_diagnostic(answers, result, list(result.plan), horizon_days=30)
    assert storage.get_user(user_id) == previous
    restored_progress = storage.get_progress(user_id)
    assert restored_progress is not None
    assert restored_progress.income_kopecks == answers.income_kopecks
    assert restored_progress.current_step == "stability"
    assert get_financial_snapshots(user_id, limit=20) == []
    tasks = list_tasks(user_id)
    assert len(tasks) == 1
    assert tasks[0]["title"] == "Существующая задача"


def test_finalize_diagnostic_refuses_progress_not_at_final_question(commercial_db):
    user_id = 55103
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    answers = UserAnswers(
        user_id=user_id,
        income=90_000,
        essential_expenses=30_000,
        current_step="complete",
    )
    storage.save_progress(answers, "income")
    result = diagnose(answers)

    with pytest.raises(storage.StorageError, match="final questionnaire step"):
        finalize_diagnostic(answers, result, list(result.plan))

    assert storage.get_user(user_id) == previous
    assert storage.get_progress(user_id).current_step == "income"
    assert get_financial_snapshots(user_id, limit=20) == []


def test_finalize_diagnostic_rejects_answers_that_differ_from_persisted_progress(commercial_db):
    import json

    user_id = 55104
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    result = diagnose(answers)

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        payload = json.loads(row["answers_json"])
        payload["income_kopecks"] += 100
        storage._execute(
            conn,
            "UPDATE diagnostic_progress SET answers_json=? WHERE user_id=?",
            (json.dumps(payload), user_id),
        )
        conn.commit()

    with pytest.raises(storage.StorageError, match="do not match persisted progress"):
        finalize_diagnostic(answers, result, list(result.plan))

    assert storage.get_user(user_id) == previous
    restored = storage.get_progress(user_id)
    assert restored is not None
    assert restored.income_kopecks == answers.income_kopecks + 100
    assert get_financial_snapshots(user_id, limit=20) == []


def test_finalize_diagnostic_rejects_corrupt_persisted_progress_without_mutation(commercial_db):
    user_id = 55105
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    result = diagnose(answers)

    with storage.get_db() as conn:
        storage._execute(
            conn,
            "UPDATE diagnostic_progress SET answers_json=? WHERE user_id=?",
            ("{broken json", user_id),
        )
        conn.commit()

    with pytest.raises(storage.StorageError, match="cannot be verified safely"):
        finalize_diagnostic(answers, result, list(result.plan))

    assert storage.get_user(user_id) == previous
    with pytest.raises(storage.ProgressDataError):
        storage.get_progress(user_id)  # The invalid source row is retained for review.
    assert get_financial_snapshots(user_id, limit=20) == []


def test_new_diagnostic_keeps_previous_profile_and_cancel_preserves_it(commercial_db):
    user_id = 55201
    previous = UserAnswers(
        user_id=user_id,
        income=75_000,
        essential_expenses=30_000,
        discretionary_expenses=8_000,
        debt_payment=6_000,
        savings=40_000,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_user(previous)
    old_task_count = add_plan_tasks(user_id, ["Старый план: проверить расходы"])
    assert old_task_count == 1

    unfinished = UserAnswers(
        user_id=user_id,
        income=95_000,
        essential_expenses=35_000,
        discretionary_expenses=12_000,
        debt_payment=9_000,
        savings=55_000,
        current_step="complete",
    )
    storage.save_progress(unfinished, "income")

    # Starting a new questionnaire changes only diagnostic_progress.
    assert storage.get_user(user_id) == previous
    assert storage.get_progress(user_id).income_kopecks == unfinished.income_kopecks

    # /cancel removes the unfinished run, not the last completed profile or its plan.
    storage.delete_progress(user_id)
    assert storage.get_progress(user_id) is None
    assert storage.get_user(user_id) == previous
    tasks = list_tasks(user_id)
    assert len(tasks) == 1
    assert tasks[0]["title"] == "Старый план: проверить расходы"


def test_second_completed_diagnostic_replaces_open_plan_without_mixing_runs(commercial_db):
    user_id = 55202
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    first = UserAnswers(
        user_id=user_id,
        income=70_000,
        essential_expenses=28_000,
        discretionary_expenses=9_000,
        debt_payment=5_000,
        savings=35_000,
        income_stability="стабильный",
        current_step="complete",
    )
    first_titles = ["Первый план: задача A", "Первый план: задача B"]
    storage.save_progress(first, "stability")
    assert finalize_diagnostic(first, diagnose(first), first_titles) is True

    first_tasks = list_tasks(user_id)
    assert len(first_tasks) == 2
    assert all(len(task["task_id"]) == 32 for task in first_tasks)
    completed_id = first_tasks[0]["task_id"]
    assert complete_task(user_id, completed_id)

    previous_profile = storage.get_user(user_id)
    second = UserAnswers(
        user_id=user_id,
        income=110_000,
        essential_expenses=40_000,
        discretionary_expenses=7_000,
        debt_payment=15_000,
        savings=80_000,
        has_overdue=True,
        income_stability="нестабильный",
        current_step="complete",
    )
    second_titles = ["Второй план: приоритет 1", "Второй план: приоритет 2"]
    storage.save_progress(second, "stability")

    # An unfinished second run must not overwrite the first completed profile.
    assert storage.get_user(user_id) == previous_profile
    assert storage.get_progress(user_id).income_kopecks == second.income_kopecks

    assert finalize_diagnostic(second, diagnose(second), second_titles) is True
    assert storage.get_user(user_id) == second
    assert storage.get_progress(user_id) is None
    assert len(get_financial_snapshots(user_id, limit=20)) == 2

    tasks = list_tasks(user_id)
    assert {task["title"] for task in tasks} == set(second_titles)
    assert all(task["status"] == "open" for task in tasks)
    assert task_progress(user_id) == (0, len(second_titles))
    with storage.get_db() as conn:
        archived = storage._execute(
            conn,
            "SELECT task_id,title,status FROM action_tasks WHERE user_id=? "
            "AND status IN ('archived','archived_done') ORDER BY title",
            (user_id,),
        ).fetchall()
    assert {task["title"] for task in archived} == set(first_titles)
    assert {task["task_id"] for task in archived} == {task["task_id"] for task in first_tasks}
    assert {task["status"] for task in archived} == {"archived", "archived_done"}
    assert sum(task["status"] == "archived_done" for task in archived) == 1
    assert not complete_task(user_id, completed_id)
    assert task_progress(user_id) == (0, len(second_titles))


def test_get_subscription_treats_legacy_naive_expiry_as_utc(commercial_db, monkeypatch):
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: now)
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,updated_at) "
            "VALUES (654,'helper','active','2026-12-01','2026-12-23T12:00:00','legacy-future',1,'2026-12-01')"
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,updated_at) "
            "VALUES (655,'helper','active','2026-12-01','2026-12-21T12:00:00','legacy-expired',1,'2026-12-01')"
        )
        conn.commit()

    assert get_subscription(654) is not None
    assert get_subscription(655) is None


def test_ai_request_manual_reconciliation_settles_exactly_once(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "2.00")
    request_id = begin_ai_request(9901, 5, 80, "2026-12")
    assert request_id
    prepared = prepare_ai_request_reconciliation(request_id, 9001)
    assert prepared is not None
    assert claim_ai_request_reconciliation(request_id, 9001, "settled", 120, 45, 37)
    assert not claim_ai_request_reconciliation(request_id, 9001, "settled", 120, 45, 37)
    assert reconcile_ai_request(request_id, 9001, "settled", 120, 45, 37)
    assert not reconcile_ai_request(request_id, 9001, "settled", 120, 45, 37)
    with storage.get_db() as conn:
        usage = conn.execute(
            "SELECT request_count,input_tokens,output_tokens,cost_kopecks "
            "FROM ai_usage WHERE user_id=9901 AND period='2026-12'"
        ).fetchone()
        ledger = conn.execute(
            "SELECT status,input_tokens,output_tokens,actual_cost_kopecks "
            "FROM ai_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        confirmation = conn.execute(
            "SELECT status FROM ai_request_reconciliation_confirmations WHERE request_id=?",
            (request_id,),
        ).fetchone()
    assert tuple(usage) == (1, 120, 45, 37)
    assert tuple(ledger) == ("settled", 120, 45, 37)
    assert confirmation["status"] == "completed"


def test_ai_request_manual_reconciliation_failed_releases_only_reserve(commercial_db, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "2.00")
    request_id = begin_ai_request(9902, 5, 80, "2026-12")
    assert request_id
    assert prepare_ai_request_reconciliation(request_id, 9001) is not None
    assert not claim_ai_request_reconciliation(request_id, 9001, "failed", 1, 0, 0)
    assert claim_ai_request_reconciliation(request_id, 9001, "failed")
    assert reconcile_ai_request(request_id, 9001, "failed")
    with storage.get_db() as conn:
        usage = conn.execute(
            "SELECT request_count,input_tokens,output_tokens,cost_kopecks "
            "FROM ai_usage WHERE user_id=9902 AND period='2026-12'"
        ).fetchone()
        ledger = conn.execute(
            "SELECT status,actual_cost_kopecks FROM ai_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
    assert tuple(usage) == (1, 0, 0, 0)
    assert tuple(ledger) == ("failed", 0)


def test_ai_request_manual_reconciliation_requires_same_admin_and_fresh_confirmation(
    commercial_db, monkeypatch
):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "2.00")
    request_id = begin_ai_request(9903, 5, 50, "2026-12")
    assert request_id
    assert prepare_ai_request_reconciliation(request_id, 9001) is not None
    assert not claim_ai_request_reconciliation(request_id, 9002, "failed")
    with storage.get_db() as conn:
        stale = (utc_now() - timedelta(minutes=11)).isoformat()
        conn.execute(
            "UPDATE ai_request_reconciliation_confirmations SET created_at=? WHERE request_id=?",
            (stale, request_id),
        )
        conn.commit()
    assert not claim_ai_request_reconciliation(request_id, 9001, "failed")
    assert prepare_ai_request_reconciliation(request_id, 9001) is not None
    assert claim_ai_request_reconciliation(request_id, 9001, "failed")
    assert not prepare_ai_request_reconciliation(request_id, 9001)


def test_ai_request_manual_reconciliation_fails_closed_if_usage_reserve_mismatch(
    commercial_db, monkeypatch
):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "2.00")
    request_id = begin_ai_request(9904, 5, 50, "2026-12")
    assert request_id
    assert prepare_ai_request_reconciliation(request_id, 9001) is not None
    assert claim_ai_request_reconciliation(request_id, 9001, "failed")
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE ai_usage SET cost_kopecks=0 WHERE user_id=9904 AND period='2026-12'"
        )
        conn.commit()
    assert not reconcile_ai_request(request_id, 9001, "failed")
    with storage.get_db() as conn:
        ledger = conn.execute(
            "SELECT status FROM ai_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        confirmation = conn.execute(
            "SELECT status FROM ai_request_reconciliation_confirmations WHERE request_id=?",
            (request_id,),
        ).fetchone()
    assert ledger["status"] == "reserved"
    assert confirmation["status"] == "processing"



def test_ai_request_settlement_fails_closed_when_usage_reserve_is_missing_or_short(
    commercial_db, monkeypatch
):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "2.00")

    short_id = begin_ai_request(9910, 5, 80, "2026-12")
    missing_id = begin_ai_request(9911, 5, 70, "2026-12")
    assert short_id and missing_id

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE ai_usage SET cost_kopecks=79 WHERE user_id=9910 AND period='2026-12'"
        )
        conn.execute(
            "DELETE FROM ai_usage WHERE user_id=9911 AND period='2026-12'"
        )
        conn.commit()

    assert not settle_ai_request_by_id(short_id, 100, 20, 15)
    assert not settle_ai_request_by_id(missing_id, 100, 20, 15)

    with storage.get_db() as conn:
        short_ledger = conn.execute(
            "SELECT status,input_tokens,actual_cost_kopecks FROM ai_requests WHERE request_id=?",
            (short_id,),
        ).fetchone()
        missing_ledger = conn.execute(
            "SELECT status,input_tokens,actual_cost_kopecks FROM ai_requests WHERE request_id=?",
            (missing_id,),
        ).fetchone()
        short_usage = conn.execute(
            "SELECT cost_kopecks,input_tokens FROM ai_usage WHERE user_id=9910 AND period='2026-12'"
        ).fetchone()

    assert tuple(short_ledger) == ("reserved", 0, None)
    assert missing_ledger["status"] == "reserved"
    assert tuple(short_usage) == (79, 0)
    assert {row["request_id"] for row in list_pending_ai_requests()} >= {short_id, missing_id}


def test_renewal_rejects_conflicting_original_chain_without_extending_access(commercial_db):
    user_id = 918273
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, "renewal-chain-original")
    assert activate_subscription(
        charge_id="renewal-chain-original-charge",
        payload="renewal-chain-original",
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE telegram_subscription_chains SET invoice_payload=? "
            "WHERE initial_charge_id=?",
            ("different-payload", "renewal-chain-original-charge"),
        )
        conn.commit()

    with pytest.raises(ValueError, match="conflicts with the original subscription chain"):
        activate_subscription(
            charge_id="renewal-chain-conflicting-renewal",
            payload="renewal-chain-original",
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry + timedelta(days=30),
            is_first_recurring=False,
        )

    current = get_subscription(user_id)
    assert current["telegram_charge_id"] == "renewal-chain-original-charge"
    assert current["last_payment_charge_id"] == "renewal-chain-original-charge"
    assert datetime.fromisoformat(current["expires_at"]) == expiry
    assert get_payment_by_charge_id("renewal-chain-conflicting-renewal") is None

 
def test_stale_payment_event_reconciliation_refuses_payment_in_refund_pending(commercial_db):
    user_id = 8830
    payload = "stale-inbox-refund-pending"
    charge = "stale-inbox-refund-pending-charge"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert mark_payment_refund_pending(charge)
    assert not reconcile_payment_event_as_processed(charge)
    assert get_telegram_payment_event_status(charge) == "received"
    assert get_subscription(user_id)["status"] == "active"


def test_reminder_interval_is_persistent_and_controls_daily_and_task_repeats(commercial_db):
    user_id = 7811
    assert get_reminder_interval_hours(user_id) == 24
    assert set_reminder_interval_hours(user_id, 72)
    assert get_reminder_interval_hours(user_id) == 72
    set_reminders(user_id, True)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT next_at,interval_hours FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
        assert row["interval_hours"] == 72
        assert datetime.fromisoformat(row["next_at"]).astimezone(ZoneInfo("UTC")).strftime("%H:%M") == "09:00"
        conn.execute(
            "INSERT INTO action_tasks (task_id,user_id,title,due_at,status,created_at) "
            "VALUES ('interval-task',?,'Проверить бюджет',?,'open',?)",
            (user_id, (utc_now()-timedelta(days=1)).isoformat(), utc_now().isoformat()),
        )
        conn.execute(
            "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
            "VALUES ('interval-task',?,1,?,?)",
            (user_id, utc_now().isoformat(), (utc_now()-timedelta(hours=1)).isoformat()),
        )
        conn.commit()
    advance_task_reminder(user_id, "interval-task")
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT next_at,last_sent_at FROM task_reminders WHERE task_id='interval-task'"
        ).fetchone()
    assert datetime.fromisoformat(row["next_at"]) - datetime.fromisoformat(row["last_sent_at"]) == timedelta(hours=72)
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT schedule_revision FROM task_reminders WHERE task_id='interval-task'"
        ).fetchone()[0] == 2
    with pytest.raises(ValueError):
        set_reminder_interval_hours(user_id, 36)


def test_daily_reminder_advance_uses_configured_interval(commercial_db, monkeypatch):
    user_id = 7812
    fixed_now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: fixed_now)
    set_reminder_interval_hours(user_id, 48)
    set_reminders(user_id, True)
    advance_reminder(user_id)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT next_at,interval_hours FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert row["interval_hours"] == 48
    # 09:00 UTC is three hours earlier than the fixed noon reference.
    assert datetime.fromisoformat(row["next_at"]) == fixed_now + timedelta(hours=45)
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()[0] == 2


def test_legacy_user_reminders_schema_gets_default_interval_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "legacy-reminders.sqlite3"))
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    storage.init_db()
    with storage.get_db() as conn:
        conn.execute(
            "CREATE TABLE user_reminders ("
            "user_id BIGINT PRIMARY KEY,enabled INTEGER NOT NULL,"
            "next_at TEXT NOT NULL,updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO user_reminders (user_id,enabled,next_at,updated_at) VALUES (1,1,?,?)",
            (utc_now().isoformat(), utc_now().isoformat()),
        )
        conn.commit()
    init_commercial_db()
    assert get_reminder_interval_hours(1) == 24
    settings = commercial_storage.get_reminder_settings(1)
    assert settings == {"interval_hours": 24, "timezone_name": "UTC", "daily_time": "09:00"}
    with storage.get_db() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(user_reminders)")}
    assert {"interval_hours", "timezone_name", "daily_time"}.issubset(columns)

def test_first_payment_recovery_uses_confirmation_state_after_user_lock(
    commercial_db, monkeypatch
):
    user_id = 8817
    payload = "recovery-lock-reread-payload"
    charge = "recovery-lock-reread-charge"
    expiry = utc_now() + timedelta(days=30)
    _seed_recoverable_confirmed_first_payment(user_id, payload, charge, expiry)
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')

    # Change the persisted operator choice immediately after the payment-scope
    # lock is acquired. Recovery must read the confirmation only after this point.
    original_lock = sqlite_payment_capabilities.SQLitePaymentTransactionCapability.lock_payment_scope

    def change_choice_after_lock(capability, locked_user_id):
        original_lock(capability, locked_user_id)
        assert locked_user_id == user_id
        capability._connection.execute(
            "UPDATE payment_recovery_confirmations SET auto_renew=0 "
            "WHERE charge_id=?",
            (charge,),
        )

    monkeypatch.setattr(
        sqlite_payment_capabilities.SQLitePaymentTransactionCapability,
        "lock_payment_scope",
        change_choice_after_lock,
    )

    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    subscription = get_subscription(user_id)
    assert subscription["auto_renew"] == 0
    chain = get_telegram_subscription_chain(charge)
    assert chain["auto_renew"] == "disabled"

def test_reminder_schedule_uses_selected_iana_timezone_and_local_time(commercial_db):
    user_id = 7813
    assert set_reminder_timezone(user_id, "Europe/Riga")
    assert set_reminder_daily_time(user_id, "08:30")
    set_reminders(user_id, True)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT next_at,timezone_name,daily_time FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
    local_next = datetime.fromisoformat(row["next_at"]).astimezone(ZoneInfo("Europe/Riga"))
    assert row["timezone_name"] == "Europe/Riga"
    assert row["daily_time"] == "08:30"
    assert local_next.strftime("%H:%M") == "08:30"
    with pytest.raises(ValueError):
        set_reminder_timezone(user_id, "Mars/Olympus")
    with pytest.raises(ValueError):
        set_reminder_daily_time(user_id, "25:61")



def test_daily_reminder_schedule_normalizes_nonexistent_dst_local_time(commercial_db):
    now = datetime(2027, 3, 27, 12, 0, tzinfo=timezone.utc)
    next_at = commercial_storage._next_daily_reminder_at(
        now, 24, "Europe/Riga", "03:30"
    )
    local_next = next_at.astimezone(ZoneInfo("Europe/Riga"))
    assert local_next.date().isoformat() == "2027-03-28"
    assert local_next.strftime("%H:%M") == "04:30"




@pytest.mark.parametrize("invalid_titles", [[], [" "], [None], ["x" * 501]])
def test_invalid_replacement_plan_does_not_archive_existing_tasks(commercial_db, invalid_titles):
    user_id = 773301
    assert add_plan_tasks(user_id, ["Существующая задача"], 30) == 1
    before = get_plan_calendar(user_id)

    with pytest.raises(ValueError):
        add_plan_tasks(user_id, invalid_titles, 30)

    after = get_plan_calendar(user_id)
    assert len(after) == 1
    assert after[0]["task_id"] == before[0]["task_id"]
    assert after[0]["title"] == "Существующая задача"
    assert after[0]["status"] == "open"
    assert get_plan_history(user_id) == []


def test_finalize_diagnostic_keeps_all_tasks_and_exact_90_day_checkpoints(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55301
    _seed_open_authorization_fence(user_id)
    accept_privacy_consent(user_id)
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    titles = [f"Приоритетное действие {index}" for index in range(1, 13)]
    titles.extend([
        "Контрольная точка 30 дней: пересмотри бюджет и отметь изменения.",
        "Контрольная точка 60 дней: проверь динамику долгов и резерва.",
        "Контрольная точка 90 дней: повтори диагностику и обнови план.",
    ])

    assert finalize_diagnostic(answers, diagnose(answers), titles, horizon_days=90) is True
    tasks = get_plan_calendar(user_id)
    assert len(tasks) == len(titles)
    by_title = {task["title"]: task for task in tasks}
    assert set(by_title) == set(titles)
    for day in (30, 60, 90):
        title = next(title for title in titles if f"Контрольная точка {day} дней:" in title)
        assert datetime.fromisoformat(by_title[title]["due_at"]) == base + timedelta(days=day)


def test_plan_checkpoint_cannot_exceed_selected_horizon():
    with pytest.raises(ValueError, match="exceeds the selected plan horizon"):
        commercial_storage._plan_task_due_days(
            ["Контрольная точка 60 дней: повторная проверка"], 30
        )


def test_adaptive_calendar_moves_overdue_actions_but_preserves_milestones_and_manual_dates(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    clock = [base]
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: clock[0])
    user_id = 55231
    titles = [
        "Составить бюджет",
        "Проверить расходы",
        "Сверить обязательные платежи",
        "Контрольная точка 30 дней: пересмотри бюджет",
        "Подготовить резерв",
    ]
    assert add_plan_tasks(user_id, titles, 30) == len(titles)
    original = {task["title"]: task for task in get_plan_calendar(user_id)}
    clock[0] = base + timedelta(days=25)

    changed = rebalance_overdue_tasks(user_id)
    assert changed >= 2
    assert rebalance_overdue_tasks(user_id) == 0
    updated = {task["title"]: task for task in get_plan_calendar(user_id)}
    assert datetime.fromisoformat(updated["Составить бюджет"]["due_at"]) >= clock[0]
    assert datetime.fromisoformat(updated["Проверить расходы"]["due_at"]) > datetime.fromisoformat(updated["Составить бюджет"]["due_at"])
    assert updated["Контрольная точка 30 дней: пересмотри бюджет"]["due_at"] == original["Контрольная точка 30 дней: пересмотри бюджет"]["due_at"]

    manual_user = 55232
    assert add_plan_tasks(manual_user, ["Задача с ручным сроком"], 30) == 1
    manual = get_plan_calendar(manual_user)[0]
    assert reschedule_task(manual_user, manual["task_id"], 7) is True
    manual_due = get_plan_calendar(manual_user)[0]["due_at"]
    clock[0] += timedelta(days=10)
    assert rebalance_overdue_tasks(manual_user) == 0
    assert get_plan_calendar(manual_user)[0]["due_at"] == manual_due
    with storage.get_db() as conn:
        lock = conn.execute(
            "SELECT schedule_locked FROM action_tasks WHERE task_id=?",
            (manual["task_id"],),
        ).fetchone()
    assert lock["schedule_locked"] == 1



def test_adaptive_calendar_does_not_collide_with_manual_locked_date(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55233
    assert add_plan_tasks(user_id, ["Просроченная задача", "Задача с ручным сроком"], 30) == 2
    tasks = {task["title"]: task for task in get_plan_calendar(user_id)}
    overdue_id = tasks["Просроченная задача"]["task_id"]
    locked_id = tasks["Задача с ручным сроком"]["task_id"]
    overdue_at = (base - timedelta(days=2)).isoformat()
    locked_at = (base + timedelta(days=1, hours=6)).isoformat()
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE action_tasks SET due_at=? WHERE user_id=? AND task_id=?",
            (overdue_at, user_id, overdue_id),
        )
        conn.execute(
            "UPDATE action_tasks SET due_at=?,schedule_locked=1 WHERE user_id=? AND task_id=?",
            (locked_at, user_id, locked_id),
        )
        conn.commit()

    assert rebalance_overdue_tasks(user_id) == 0
    updated = {task["task_id"]: task for task in get_plan_calendar(user_id)}
    assert updated[overdue_id]["due_at"] == overdue_at
    assert updated[locked_id]["due_at"] == locked_at
    assert datetime.fromisoformat(updated[overdue_id]["due_at"]).date() != datetime.fromisoformat(updated[locked_id]["due_at"]).date()



def test_adaptive_calendar_does_not_stack_multiple_overdue_tasks_before_locked_date(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 55234
    assert add_plan_tasks(
        user_id,
        ["Просроченная задача 1", "Просроченная задача 2", "Закреплённая задача"],
        30,
    ) == 3
    tasks = {task["title"]: task for task in get_plan_calendar(user_id)}
    first_id = tasks["Просроченная задача 1"]["task_id"]
    second_id = tasks["Просроченная задача 2"]["task_id"]
    locked_id = tasks["Закреплённая задача"]["task_id"]
    first_old = (base - timedelta(days=3)).isoformat()
    second_old = (base - timedelta(days=2)).isoformat()
    locked_at = (base + timedelta(days=2)).isoformat()
    with storage.get_db() as conn:
        conn.execute("UPDATE action_tasks SET due_at=? WHERE task_id=?", (first_old, first_id))
        conn.execute("UPDATE action_tasks SET due_at=? WHERE task_id=?", (second_old, second_id))
        conn.execute(
            "UPDATE action_tasks SET due_at=?,schedule_locked=1 WHERE task_id=?",
            (locked_at, locked_id),
        )
        conn.commit()

    assert rebalance_overdue_tasks(user_id) == 1
    updated = {task["task_id"]: task for task in get_plan_calendar(user_id)}
    assert updated[locked_id]["due_at"] == locked_at
    assert updated[first_id]["due_at"] == (base + timedelta(days=1)).isoformat()
    assert updated[second_id]["due_at"] == second_old



def test_plan_adherence_distinguishes_on_time_late_and_overdue_tasks(commercial_db):
    user_id = 78201
    now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    due_yesterday = (now - timedelta(days=1)).isoformat()
    due_tomorrow = (now + timedelta(days=1)).isoformat()
    on_time_due = (now - timedelta(days=2)).isoformat()
    on_time_completed = (now - timedelta(days=2) - timedelta(hours=1)).isoformat()
    late_completed = (now - timedelta(hours=12)).isoformat()

    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at,completed_at) "
            "VALUES "
            "('adherence-on-time',?,'Выполнено вовремя',?,'done',?,?),"
            "('adherence-late',?,'Выполнено с опозданием',?,'done',?,?),"
            "('adherence-overdue',?,'Просрочено',?,'open',?,NULL),"
            "('adherence-upcoming',?,'Предстоит',?,'open',?,NULL)",
            (
                user_id, on_time_due, now.isoformat(), on_time_completed,
                user_id, due_yesterday, now.isoformat(), late_completed,
                user_id, due_yesterday, now.isoformat(),
                user_id, due_tomorrow, now.isoformat(),
            ),
        )
        conn.commit()

    assert get_plan_adherence(user_id, now) == {
        "completed_on_time": 1,
        "completed_late": 1,
        "open_overdue": 1,
        "open_upcoming": 1,
        "average_late_days": 0.5,
    }


def test_plan_adherence_ignores_malformed_legacy_timestamps(commercial_db):
    user_id = 78202
    now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at,completed_at) "
            "VALUES ('adherence-invalid',?,'Старая запись','not-a-date','open',?,NULL)",
            (user_id, now.isoformat()),
        )
        conn.commit()
    assert get_plan_adherence(user_id, now) == {
        "completed_on_time": 0,
        "completed_late": 0,
        "open_overdue": 0,
        "open_upcoming": 0,
        "average_late_days": 0.0,
    }



def test_task_schedule_history_records_repeated_manual_reschedules(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    clock = [base]
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: clock[0])
    user_id = 78203
    assert add_plan_tasks(user_id, ["Проверить бюджет"], 30) == 1
    task = get_plan_calendar(user_id)[0]

    assert reschedule_task(user_id, task["task_id"], 7) is True
    first_due = (base + timedelta(days=7)).isoformat()
    clock[0] += timedelta(seconds=1)
    assert reschedule_task(user_id, task["task_id"], 14) is True

    history = get_task_schedule_history(user_id, task["task_id"])
    assert history is not None
    assert history["task"]["title"] == "Проверить бюджет"
    assert len(history["events"]) == 2
    assert [event["source"] for event in history["events"]] == ["manual", "manual"]
    assert history["events"][0]["old_due_at"] == task["due_at"]
    assert history["events"][0]["new_due_at"] == first_due
    assert history["events"][1]["old_due_at"] == first_due
    assert history["events"][1]["new_due_at"] == (clock[0] + timedelta(days=14)).isoformat()
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT task_revision FROM action_tasks WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT schedule_revision FROM task_reminders WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()[0] == 3


def test_task_schedule_history_is_scoped_to_owner_and_valid_id(commercial_db):
    user_id = 78204
    assert add_plan_tasks(user_id, ["Личная задача"], 30) == 1
    task = get_plan_calendar(user_id)[0]
    assert get_task_schedule_history(user_id + 1, task["task_id"]) is None
    with pytest.raises(ValueError, match="Invalid task identifier"):
        get_task_schedule_history(user_id, "../not-an-id")



def test_repeatedly_rescheduled_tasks_detects_only_active_manual_repeats(commercial_db, monkeypatch):
    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = 78205
    assert add_plan_tasks(user_id, ["Часто переносимая", "Обычная"], 30) == 2
    tasks = {task["title"]: task for task in get_plan_calendar(user_id)}
    repeated = tasks["Часто переносимая"]
    ordinary = tasks["Обычная"]

    assert reschedule_task(user_id, repeated["task_id"], 5)
    assert reschedule_task(user_id, repeated["task_id"], 10)
    assert reschedule_task(user_id, ordinary["task_id"], 7)
    assert complete_task(user_id, ordinary["task_id"])

    found = get_repeatedly_rescheduled_tasks(user_id)
    assert len(found) == 1
    assert found[0]["task_id"] == repeated["task_id"]
    assert found[0]["change_count"] == 2
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT task_revision FROM action_tasks WHERE task_id=?",
            (repeated["task_id"],),
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT schedule_revision FROM task_reminders WHERE task_id=?",
            (repeated["task_id"],),
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT task_revision FROM action_tasks WHERE task_id=?",
            (ordinary["task_id"],),
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT schedule_revision FROM task_reminders WHERE task_id=?",
            (ordinary["task_id"],),
        ).fetchone()[0] == 3


def test_repeated_reschedule_query_rejects_unsafe_limits(commercial_db):
    with pytest.raises(ValueError, match="threshold"):
        get_repeatedly_rescheduled_tasks(78206, min_count=1)
    with pytest.raises(ValueError, match="result limit"):
        get_repeatedly_rescheduled_tasks(78206, limit=0)


def test_operational_queue_summary_counts_oldest_items_without_mutation(commercial_db):
    old_time = (utc_now() - timedelta(hours=5)).isoformat()
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,status,received_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("ops-charge", 123, "ops-payload", "XTR", 100, 0, 0, "needs_review", old_time),
        )
        conn.execute(
            "INSERT INTO ai_requests (request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES (?,?,?,?,?,?)",
            ("ops-ai-request", 123, "2026-12", 50, "reserved", old_time),
        )
        conn.execute(
            "INSERT INTO payments (charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("ops-refund", "ops-refund-payload", 123, "helper", "XTR", 100, "refund_pending", old_time),
        )
        conn.execute(
            "INSERT INTO payment_intents (payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("ops-expired-payload", 123, "helper", "XTR", 100, "expired", old_time),
        )
        conn.commit()

    before = {
        "event": get_telegram_payment_event_status("ops-charge"),
        "payment": get_payment_by_charge_id("ops-refund")["status"],
    }
    summary = {item["queue"]: item for item in get_operational_queue_summary()}

    assert set(summary) == {
        "payment_events", "payment_reviews", "refunds_pending",
        "payment_recovery", "subscription_cancellation", "ai_requests",
        "ai_reconciliation", "subscription_chains_review", "payment_intents",
        "expired_payment_intents",
    }
    assert summary["payment_events"]["count"] == 1
    assert summary["payment_events"]["oldest_at"] == old_time
    assert summary["ai_requests"]["count"] == 1
    assert summary["refunds_pending"]["count"] == 1
    assert summary["payment_reviews"]["count"] == 0
    assert summary["expired_payment_intents"]["count"] == 1
    assert summary["expired_payment_intents"]["oldest_at"] == old_time
    assert before == {
        "event": "needs_review",
        "payment": "refund_pending",
    }


def test_unresolved_external_operation_query_is_bounded_read_only_and_minimal(commercial_db):
    old_time = (utc_now() - timedelta(hours=2)).isoformat()
    new_time = utc_now().isoformat()
    with storage.get_db() as conn:
        conn.executemany(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "fingerprint_hash,fingerprint_schema_version,status,attempt_count,"
            "fencing_version,created_at,envelope_created_at,updated_at,completed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                ("00000000-0000-0000-0000-000000000001", "operational", "create_invoice", "telegram", 123456, "generation-123456", "0" * 64, 1, "unknown", 0, 0, old_time, old_time, old_time, None),
                ("00000000-0000-0000-0000-000000000002", "operational", "refund", "telegram", 654321, "generation-654321", "1" * 64, 1, "needs_review", 0, 0, new_time, new_time, new_time, None),
                ("00000000-0000-0000-0000-000000000003", "operational", "cancel", "telegram", 111111, "generation-111111", "2" * 64, 1, "succeeded", 0, 0, old_time, old_time, old_time, old_time),
            ],
        )
        conn.commit()

    result = list_unresolved_external_operations(limit=1)

    assert result["count"] == 2
    assert result["limit"] == 1
    assert len(result["items"]) == 1
    assert result["items"][0]["operation_id"] == "00000000-0000-0000-0000-000000000001"
    assert result["items"][0]["status"] == "unknown"
    assert set(result["items"][0]) == {
        "operation_id", "domain", "operation_type", "provider", "status", "created_at", "updated_at",
    }
    assert "user_id" not in result["items"][0]
    assert "payload" not in result["items"][0]


def test_unresolved_external_operation_query_rejects_unsafe_limits(commercial_db):
    with pytest.raises(ValueError, match="between 1 and 100"):
        list_unresolved_external_operations(limit=0)
    with pytest.raises(ValueError, match="between 1 and 100"):
        list_unresolved_external_operations(limit=101)
    with pytest.raises(ValueError, match="between 1 and 100"):
        list_unresolved_external_operations(limit=True)


def test_privacy_revoke_retains_payment_audit_records_and_subscription(commercial_db):
    user_id = 78123
    charge_id = "privacy-retained-charge"
    payload = "privacy-retained-payload"
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) "
            "VALUES (?, '2026-12-23','test-v1')",
            (user_id,),
        )
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,'helper','XTR',300,'paid','2026-12-23')",
            (charge_id,payload,user_id),
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (?,'helper','active','2026-12-23','2027-01-22',?,1,?,'2026-12-23')",
            (user_id,charge_id,charge_id),
        )
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (?,?,?,'helper','XTR',300,?,'2026-12-23','2027-01-22','enabled','active','2026-12-23','2026-12-23')",
            (charge_id,user_id,payload,charge_id),
        )
        conn.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,status,received_at) "
            "VALUES (?,?,?,'XTR',300,0,0,'processed','2026-12-23')",
            (charge_id,user_id,payload),
        )
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,reason,status,created_at) "
            "VALUES (?,?,?,'XTR',300,0,0,'verified','resolved','2026-12-23')",
            (charge_id,user_id,payload),
        )
        conn.execute(
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES (?,?,9001,'2026-12-23','completed')",
            (charge_id,user_id),
        )
        conn.execute(
            "INSERT INTO payment_user_locks (user_id) VALUES (?)",
            (user_id,),
        )
        conn.commit()

    revoke_privacy_consent(user_id)

    with storage.get_db() as conn:
        for table in (
            "payments",
            "subscriptions",
            "telegram_subscription_chains",
            "telegram_payment_events",
            "confirmed_payment_reviews",
            "subscription_cancel_confirmations",
            "payment_user_locks",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=?",
                (user_id,),
            ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT version FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        ).fetchone() is None



@pytest.mark.parametrize(
    ("outcome", "input_tokens", "output_tokens", "actual_cost_kopecks"),
    [
        ("settled", 120, 45, 37),
        ("failed", 0, 0, 0),
    ],
)
def test_ai_request_manual_reconciliation_postgres_locks_request_before_confirmation(
    monkeypatch, outcome, input_tokens, output_tokens, actual_cost_kopecks
):
    class FakeCursor:
        def __init__(self, row=None, rowcount=-1):
            self.row = row
            self.rowcount = rowcount

        def fetchone(self):
            return self.row

    class FakeConnection:
        def __init__(self):
            self.statements = []
            self.committed = False

        def execute(self, query, params=()):
            normalized = " ".join(query.split())
            self.statements.append(normalized)
            if normalized.startswith(
                "SELECT user_id,period,reserve_kopecks,status FROM ai_requests"
            ):
                return FakeCursor({
                    "user_id": 9905,
                    "period": "2026-12",
                    "reserve_kopecks": 80,
                    "status": "reserved",
                })
            if normalized.startswith(
                "SELECT admin_id,status,outcome,input_tokens,output_tokens,actual_cost_kopecks "
                "FROM ai_request_reconciliation_confirmations"
            ):
                return FakeCursor({
                    "admin_id": 9001,
                    "status": "processing",
                    "outcome": outcome,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "actual_cost_kopecks": actual_cost_kopecks,
                })
            if normalized.startswith("SELECT cost_kopecks FROM ai_usage"):
                return FakeCursor({"cost_kopecks": 80})
            if normalized.startswith("UPDATE "):
                return FakeCursor(rowcount=1)
            raise AssertionError(f"Unexpected SQL in fake PostgreSQL test: {normalized}")

        def commit(self):
            self.committed = True

    class FakeConnectionContext:
        def __init__(self, connection):
            self.connection = connection

        def __enter__(self):
            return self.connection

        def __exit__(self, exc_type, exc, traceback):
            return False

    connection = FakeConnection()
    monkeypatch.setattr(commercial_storage, "_backend", lambda: "postgres")
    monkeypatch.setattr(storage, "_backend", lambda: "postgres")
    monkeypatch.setattr(
        commercial_storage, "get_db", lambda: FakeConnectionContext(connection)
    )

    assert reconcile_ai_request(
        "ai-reconcile-postgres-order",
        9001,
        outcome,
        input_tokens,
        output_tokens,
        actual_cost_kopecks,
    )

    selects = [statement for statement in connection.statements if statement.startswith("SELECT ")]
    assert "FROM ai_requests WHERE request_id=%s FOR UPDATE" in selects[0]
    assert (
        "FROM ai_request_reconciliation_confirmations WHERE request_id=%s FOR UPDATE"
        in selects[1]
    )
    assert "FROM ai_usage WHERE user_id=%s AND period=%s FOR UPDATE" in selects[2]
    assert connection.committed





def _seed_recoverable_confirmed_renewal_payment(
    user_id, payload, first_charge, renewal_charge, first_expiry,
    renewal_expiry, *, with_consent,
):
    _seed_test_open_fence(user_id)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=first_charge, payload=payload, user_id=user_id,
        currency="XTR", amount=300, is_recurring=True,
        is_first_recurring=True, expires_at=first_expiry,
    )
    assert activate_subscription(
        charge_id=first_charge, payload=payload, user_id=user_id,
        plan="helper", currency="XTR", amount=300, expires_at=first_expiry,
    )
    if with_consent:
        with storage.get_db() as conn:
            conn.execute(
                "UPDATE payments SET recurring_consent_version=?,"
                "recurring_consent_text_hash=?,recurring_consent_accepted_at=?,"
                "recurring_consent_action_id=?,recurring_consent_period_days=? "
                "WHERE charge_id=?",
                (
                    "2026-12-29-v1", "d" * 64, utc_now().isoformat(),
                    "renewal-recovery-consent", 30, first_charge,
                ),
            )
            conn.commit()

    assert record_telegram_payment_event(
        charge_id=renewal_charge, payload=payload, user_id=user_id,
        currency="XTR", amount=300, is_recurring=True,
        is_first_recurring=False, expires_at=renewal_expiry,
    )
    assert mark_telegram_payment_event_review(
        renewal_charge, "simulated interrupted renewal activation"
    )
    assert record_confirmed_payment_for_review(
        charge_id=renewal_charge, payload=payload, user_id=user_id,
        currency="XTR", amount=300, is_recurring=True,
        is_first_recurring=False, expires_at=renewal_expiry,
        reason="Simulated interrupted renewal activation",
    )


def test_cross_user_update_id_conflict_blocks_provider_receipt_recovery(commercial_db):
    user_id = 8903
    payload = "recovery-cross-user-conflict-payload"
    charge = "recovery-cross-user-conflict-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="active", update_id=8203,
        status="processed", chain_initial_charge_id=charge,
    )

    # Telegram update_id is unique per bot, so a collision attributed to
    # another user must still quarantine the original user's receipt.
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO telegram_subscription_update_conflicts "
            "(bot_identity,update_id,user_id,incoming_fingerprint,received_at) "
            "VALUES (?,?,?,?,?)",
            ("test-bot", 8203, user_id + 1, "c" * 64, utc_now().isoformat()),
        )
        conn.commit()

    assert not claim_payment_recovery_confirmation(
        charge, 9001, True, bot_identity="test-bot"
    )


def test_renewal_recovery_rejects_pending_provider_receipt_without_chain_identity(commercial_db):
    user_id = 8901
    payload = "renewal-provider-missing-chain-payload"
    first_charge = "renewal-provider-missing-chain-first"
    renewal_charge = "renewal-provider-missing-chain-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)
    _seed_recoverable_confirmed_renewal_payment(
        user_id, payload, first_charge, renewal_charge,
        first_expiry, renewal_expiry, with_consent=True,
    )
    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="active", update_id=8201
    )

    assert not claim_payment_recovery_confirmation(
        renewal_charge, 9001, True, bot_identity="test-bot"
    )
    assert get_subscription(user_id)["expires_at"] == first_expiry.isoformat()


def test_renewal_recovery_accepts_provider_receipt_with_exact_chain_identity(commercial_db):
    user_id = 8902
    payload = "renewal-provider-exact-chain-payload"
    first_charge = "renewal-provider-exact-chain-first"
    renewal_charge = "renewal-provider-exact-chain-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)
    _seed_recoverable_confirmed_renewal_payment(
        user_id, payload, first_charge, renewal_charge,
        first_expiry, renewal_expiry, with_consent=True,
    )
    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is not None
    _record_recovery_subscription_receipt(
        user_id, payload, state="active", update_id=8202,
        chain_initial_charge_id=first_charge,
    )

    assert claim_payment_recovery_confirmation(
        renewal_charge, 9001, True, bot_identity="test-bot"
    )
    assert recover_confirmed_renewal_payment(
        renewal_charge, 9001, bot_identity="test-bot"
    )
    assert get_subscription(user_id)["auto_renew"] == 1
    assert get_subscription(user_id)["last_payment_charge_id"] == renewal_charge


def test_renewal_recovery_cannot_enable_auto_renew_without_original_consent(commercial_db):
    user_id = 8891
    payload = "renewal-no-consent-payload"
    first_charge = "renewal-no-consent-first"
    renewal_charge = "renewal-no-consent-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)
    _seed_recoverable_confirmed_renewal_payment(
        user_id, payload, first_charge, renewal_charge,
        first_expiry, renewal_expiry, with_consent=False,
    )

    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is not None
    assert not claim_payment_recovery_confirmation(renewal_charge, 9001, True, bot_identity='test-bot')
    assert claim_payment_recovery_confirmation(renewal_charge, 9001, False, bot_identity='test-bot')
    assert recover_confirmed_renewal_payment(renewal_charge, 9001, bot_identity='test-bot')

    subscription = get_subscription(user_id)
    assert subscription["last_payment_charge_id"] == renewal_charge
    assert subscription["expires_at"] == renewal_expiry.isoformat()
    assert subscription["auto_renew"] == 0
    chain = get_telegram_subscription_chain(first_charge)
    assert chain["last_charge_id"] == renewal_charge
    assert chain["auto_renew"] == "disabled"
    assert get_telegram_payment_event_status(renewal_charge) == "processed"


def test_renewal_recovery_is_blocked_when_privacy_revoke_wins(commercial_db):
    user_id = 8892
    payload = "renewal-revoke-payload"
    first_charge = "renewal-revoke-first"
    renewal_charge = "renewal-revoke-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)
    _seed_recoverable_confirmed_renewal_payment(
        user_id, payload, first_charge, renewal_charge,
        first_expiry, renewal_expiry, with_consent=True,
    )

    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is not None
    assert claim_payment_recovery_confirmation(renewal_charge, 9001, True, bot_identity='test-bot')
    commercial_storage.revoke_privacy_consent(user_id)

    with pytest.raises(ValueError, match="blocked by the authorization fence"):
        recover_confirmed_renewal_payment(renewal_charge, 9001, bot_identity='test-bot')
    subscription = get_subscription(user_id)
    assert subscription["expires_at"] == first_expiry.isoformat()
    assert subscription["last_payment_charge_id"] == first_charge
    assert get_telegram_payment_event_status(renewal_charge) == "needs_review"
    assert len(list_confirmed_payment_reviews(user_id)) == 1
    assert list_payment_recovery_confirmations() == []


def test_privacy_revoke_transaction_serializes_before_first_payment_recovery(commercial_db, monkeypatch):
    from sqlite_payment_capabilities import create_sqlite_transaction_manager

    user_id = 8893
    payload = "recovery-revoke-race-payload"
    charge = "recovery-revoke-race-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')

    fence_written = Event()
    recovery_begin_attempted = Event()
    allow_revoke_commit = Event()

    def revoke_privacy():
        with commercial_storage._user_data_transaction_manager().user_data_unit_of_work() as uow:
            uow.lifecycle.revoke_privacy_consent_for_user(
                user_id=user_id, now=utc_now()
            )
            fence_written.set()
            if not allow_revoke_commit.wait(timeout=10):
                raise TimeoutError("test did not release privacy-revoke transaction")

    class RecoveryConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql == "BEGIN IMMEDIATE":
                recovery_begin_attempted.set()
            return super().execute(sql, parameters)

    def recovery_connection():
        connection = sqlite3.connect(storage.DB_PATH, factory=RecoveryConnection)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(
        commercial_storage,
        "_payment_recovery_transaction_manager",
        lambda: create_sqlite_transaction_manager(recovery_connection),
    )

    def recover_payment():
        if not fence_written.wait(timeout=10):
            raise TimeoutError("privacy-revoke fence was not written")
        return recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')

    with ThreadPoolExecutor(max_workers=2) as pool:
        revoke_future = pool.submit(revoke_privacy)
        assert fence_written.wait(timeout=10)
        recovery_future = pool.submit(recover_payment)
        assert recovery_begin_attempted.wait(timeout=10)
        assert not recovery_future.done()
        allow_revoke_commit.set()
        revoke_future.result(timeout=10)
        with pytest.raises(ValueError, match="blocked by the authorization fence"):
            recovery_future.result(timeout=10)

    with storage.get_db() as conn:
        fence = conn.execute(
            "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        assert tuple(fence) == (1, "privacy_revoke")
        assert conn.execute(
            "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge,),
        ).fetchone()[0] == "needs_review"
        assert conn.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=?",
            (charge,),
        ).fetchone()[0] == "needs_review"
        assert conn.execute(
            "SELECT COUNT(*) FROM subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge,),
        ).fetchone()[0] == 0



def test_payment_recovery_does_not_reassign_confirmation_to_a_different_owner(commercial_db):
    user_id = 8894
    payload = "recovery-owner-conflict-payload"
    charge = "recovery-owner-conflict-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,created_at,status) "
            "VALUES (?,?,? ,?,'pending')",
            (charge, user_id + 1, 9002, utc_now().isoformat()),
        )
        conn.commit()

    assert prepare_payment_recovery_confirmation(charge, 9001) is None
    with storage.get_db() as conn:
        confirmation = conn.execute(
            "SELECT user_id,admin_id,status,auto_renew "
            "FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge,),
        ).fetchone()
    assert tuple(confirmation) == (user_id + 1, 9002, "pending", None)
    assert get_subscription(user_id) is None



def test_renewal_recovery_is_blocked_after_account_close_fence(commercial_db):
    user_id = 8895
    payload = "renewal-close-payload"
    first_charge = "renewal-close-first"
    renewal_charge = "renewal-close-next"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)
    _seed_recoverable_confirmed_renewal_payment(
        user_id, payload, first_charge, renewal_charge,
        first_expiry, renewal_expiry, with_consent=True,
    )

    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is not None
    assert claim_payment_recovery_confirmation(renewal_charge, 9001, True, bot_identity='test-bot')
    commercial_storage.begin_account_close(user_id)

    with pytest.raises(ValueError, match="blocked by the authorization fence"):
        recover_confirmed_renewal_payment(renewal_charge, 9001, bot_identity='test-bot')
    subscription = get_subscription(user_id)
    assert subscription["expires_at"] == first_expiry.isoformat()
    assert subscription["last_payment_charge_id"] == first_charge
    assert get_telegram_payment_event_status(renewal_charge) == "needs_review"
    assert len(list_confirmed_payment_reviews(user_id)) == 1



def test_all_payment_recovery_write_entrypoints_fail_closed_without_postgres_adapter(monkeypatch):
    monkeypatch.setattr(commercial_storage, "_backend", lambda: "postgres")
    monkeypatch.setattr(
        commercial_storage,
        "get_db",
        lambda: pytest.fail("PostgreSQL recovery must fail before opening a database connection"),
    )
    operations = (
        (prepare_payment_recovery_confirmation, ("recovery-charge", 9001), {}),
        (
            claim_payment_recovery_confirmation,
            ("recovery-charge", 9001, False),
            {"bot_identity": "test-bot"},
        ),
        (release_payment_recovery_confirmation, ("recovery-charge", 9001), {}),
        (
            recover_confirmed_first_payment,
            ("recovery-charge", 9001),
            {"bot_identity": "test-bot"},
        ),
        (prepare_payment_renewal_recovery_confirmation, ("renewal-charge", 9001), {}),
        (
            recover_confirmed_renewal_payment,
            ("renewal-charge", 9001),
            {"bot_identity": "test-bot"},
        ),
    )

    for operation, args, kwargs in operations:
        with pytest.raises(
            storage.StorageError,
            match="PostgreSQL payment recovery adapter is not implemented",
        ):
            operation(*args, **kwargs)



def test_recovery_wins_serialization_before_privacy_revoke(commercial_db, monkeypatch):
    from sqlite_payment_capabilities import (
        SQLitePaymentRecoveryCapability,
        create_sqlite_transaction_manager,
    )

    user_id = 8896
    payload = "recovery-wins-revoke-payload"
    charge = "recovery-wins-revoke-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    assert claim_payment_recovery_confirmation(charge, 9001, True, bot_identity='test-bot')

    recovery_mutated = Event()
    allow_recovery_commit = Event()
    revoke_begin_attempted = Event()
    original_recover = SQLitePaymentRecoveryCapability.recover_first_payment

    def recover_then_pause(self, **kwargs):
        result = original_recover(self, **kwargs)
        recovery_mutated.set()
        if not allow_recovery_commit.wait(timeout=10):
            raise TimeoutError("test did not release recovery transaction")
        return result

    class LifecycleConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql == "BEGIN IMMEDIATE":
                revoke_begin_attempted.set()
            return super().execute(sql, parameters)

    def lifecycle_connection():
        connection = sqlite3.connect(storage.DB_PATH, factory=LifecycleConnection)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(
        SQLitePaymentRecoveryCapability, "recover_first_payment", recover_then_pause
    )
    monkeypatch.setattr(
        commercial_storage,
        "_user_data_transaction_manager",
        lambda: create_sqlite_transaction_manager(lifecycle_connection),
    )

    with ThreadPoolExecutor(max_workers=2) as pool:
        recovery_future = pool.submit(
            recover_confirmed_first_payment, charge, 9001, bot_identity="test-bot"
        )
        assert recovery_mutated.wait(timeout=10)
        revoke_future = pool.submit(commercial_storage.revoke_privacy_consent, user_id)
        assert revoke_begin_attempted.wait(timeout=10)
        assert not revoke_future.done()
        allow_recovery_commit.set()
        assert recovery_future.result(timeout=10) is True
        revoke_future.result(timeout=10)

    with storage.get_db() as conn:
        fence = conn.execute(
            "SELECT dispatch_blocked,reason FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        assert tuple(fence) == (1, "privacy_revoke")
        assert conn.execute(
            "SELECT status FROM subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchone()[0] == "active"
        assert conn.execute(
            "SELECT status FROM payments WHERE charge_id=?",
            (charge,),
        ).fetchone()[0] == "paid"
        assert conn.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=?",
            (charge,),
        ).fetchone()[0] == "processed"
        assert conn.execute(
            "SELECT status FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge,),
        ).fetchone()[0] == "resolved"


def test_two_concurrent_recovery_claims_consume_one_confirmation(commercial_db):
    user_id = 8897
    payload = "recovery-double-claim-payload"
    charge = "recovery-double-claim-charge"
    _seed_recoverable_confirmed_first_payment(
        user_id, payload, charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(charge, 9001) is not None

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = [
            pool.submit(
                claim_payment_recovery_confirmation,
                charge,
                9001,
                True,
                bot_identity="test-bot",
            )
            for _ in range(2)
        ]
        outcomes = [future.result(timeout=10) for future in claims]

    assert sorted(outcomes) == [False, True]
    pending = list_payment_recovery_confirmations()
    assert len(pending) == 1
    assert pending[0]["charge_id"] == charge
    assert pending[0]["status"] == "processing"
    assert recover_confirmed_first_payment(charge, 9001, bot_identity='test-bot')
    assert get_telegram_payment_event_status(charge) == "processed"
    assert list_payment_recovery_confirmations() == []



def test_recovery_prepare_is_blocked_after_privacy_revoke_for_first_and_renewal(commercial_db):
    first_user = 8898
    first_payload = "prepare-revoke-first-payload"
    first_charge = "prepare-revoke-first-charge"
    _seed_recoverable_confirmed_first_payment(
        first_user, first_payload, first_charge, utc_now() + timedelta(days=30)
    )

    renewal_user = 8899
    renewal_payload = "prepare-revoke-renewal-payload"
    renewal_first_charge = "prepare-revoke-renewal-first"
    renewal_charge = "prepare-revoke-renewal-next"
    renewal_first_expiry = utc_now() + timedelta(days=20)
    _seed_recoverable_confirmed_renewal_payment(
        renewal_user, renewal_payload, renewal_first_charge, renewal_charge,
        renewal_first_expiry, renewal_first_expiry + timedelta(days=30),
        with_consent=True,
    )

    commercial_storage.revoke_privacy_consent(first_user)
    commercial_storage.revoke_privacy_consent(renewal_user)

    assert prepare_payment_recovery_confirmation(first_charge, 9001) is None
    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is None
    assert list_payment_recovery_confirmations() == []


def test_recovery_claim_is_blocked_after_account_close_for_first_and_renewal(commercial_db):
    first_user = 8900
    first_payload = "claim-close-first-payload"
    first_charge = "claim-close-first-charge"
    _seed_recoverable_confirmed_first_payment(
        first_user, first_payload, first_charge, utc_now() + timedelta(days=30)
    )
    assert prepare_payment_recovery_confirmation(first_charge, 9001) is not None

    renewal_user = 8901
    renewal_payload = "claim-close-renewal-payload"
    renewal_first_charge = "claim-close-renewal-first"
    renewal_charge = "claim-close-renewal-next"
    renewal_first_expiry = utc_now() + timedelta(days=20)
    _seed_recoverable_confirmed_renewal_payment(
        renewal_user, renewal_payload, renewal_first_charge, renewal_charge,
        renewal_first_expiry, renewal_first_expiry + timedelta(days=30),
        with_consent=True,
    )
    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001) is not None

    commercial_storage.begin_account_close(first_user)
    commercial_storage.begin_account_close(renewal_user)

    assert not claim_payment_recovery_confirmation(first_charge, 9001, False, bot_identity='test-bot')
    assert not claim_payment_recovery_confirmation(renewal_charge, 9001, True, bot_identity='test-bot')
    pending = {row["charge_id"]: row for row in list_payment_recovery_confirmations()}
    assert pending[first_charge]["status"] == "pending"
    assert pending[first_charge]["auto_renew"] is None
    assert pending[renewal_charge]["status"] == "pending"
    assert pending[renewal_charge]["auto_renew"] is None
