"""Commercial features storage: subscriptions, payments, action plans and reminders.

All timestamps are UTC ISO-8601 strings. No payment is considered successful
until a verified Telegram successful_payment update is received.
"""
from __future__ import annotations

import uuid
import os
import json
import re
import sqlite3
from dataclasses import asdict
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from datetime import datetime, timedelta, timezone, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from models import MAX_MONEY_KOPECKS
from task_schedule import rebalance_overdue_tasks_in_transaction as _rebalance_overdue_tasks_in_transaction

from storage import (
    get_db, _execute, _backend, _save_user_record, _validate_progress_payload,
    StorageError, DB_PATH,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _user_data_transaction_manager():
    """Build the approved SQLite lifecycle UoW; unsupported backends fail closed."""
    if _backend() != "sqlite":
        raise StorageError(
            "PostgreSQL user-data lifecycle adapter is not implemented; operation refused"
        )
    from sqlite_payment_capabilities import create_sqlite_transaction_manager

    db_path = os.getenv("SQLITE_DB_PATH", DB_PATH).strip() or DB_PATH
    return create_sqlite_transaction_manager(
        lambda: sqlite3.connect(db_path)
    )


def begin_account_close(user_id: int):
    """Persist ACCOUNT_CLOSE before any Telegram cancellation request."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        return uow.lifecycle.begin_account_close_for_user(
            user_id=user_id,
            now=utc_now(),
        )


def get_account_close_subscription_state(user_id: int):
    """Return the exact active subscription and its provider-chain state."""
    with get_db() as conn:
        subscription = _execute(
            conn,
            "SELECT * FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return None
        chain = _execute(
            conn,
            "SELECT auto_renew,state FROM telegram_subscription_chains "
            "WHERE user_id=? AND initial_charge_id=?",
            (user_id, subscription["telegram_charge_id"]),
        ).fetchone()
    return {
        "subscription": subscription,
        "chain_auto_renew": chain["auto_renew"] if chain is not None else None,
        "chain_state": chain["state"] if chain is not None else None,
    }


def finalize_account_close(user_id: int, cancellation) -> None:
    """Erase local account data only after the account-close fence and proof exist."""
    from transaction_uow import AccountCloseCancellationReceipt
    from user_authorization_fence import (
        AuthorizationFenceReason,
        AuthorizationFenceTransition,
    )

    if not isinstance(cancellation, AccountCloseCancellationReceipt):
        raise TypeError("cancellation must be an AccountCloseCancellationReceipt")
    if cancellation.user_id != user_id:
        raise ValueError("cancellation receipt does not match the account owner")
    now = utc_now()
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        if (
            not fence.dispatch_blocked
            or fence.reason is not AuthorizationFenceReason.ACCOUNT_CLOSE
        ):
            raise RuntimeError("account-close fence is missing or not blocked")
        transition = AuthorizationFenceTransition(
            user_id=user_id,
            expected_version=fence.authorization_version,
            reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
            dispatch_blocked=True,
            updated_at=now,
        )
        uow.lifecycle.close_account(
            transition=transition,
            cancellation=cancellation,
            now=now,
        )


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def init_commercial_db() -> None:
    with get_db() as conn:
        statements = [
            "CREATE TABLE IF NOT EXISTS payment_intents ("
            "payload TEXT PRIMARY KEY, user_id BIGINT NOT NULL, plan TEXT NOT NULL, "
            "currency TEXT NOT NULL, amount BIGINT NOT NULL, status TEXT NOT NULL, "
            "created_at TEXT NOT NULL, checkout_claimed_at TEXT, checkout_query_id TEXT)",
            "CREATE TABLE IF NOT EXISTS payment_user_locks ("
            "user_id BIGINT PRIMARY KEY)",
            "CREATE TABLE IF NOT EXISTS payments ("
            "charge_id TEXT PRIMARY KEY, payload TEXT NOT NULL, user_id BIGINT NOT NULL, "
            "plan TEXT NOT NULL, currency TEXT NOT NULL, amount BIGINT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'paid', created_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS telegram_subscription_chains ("
            "initial_charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, "
            "invoice_payload TEXT NOT NULL, plan TEXT NOT NULL, currency TEXT NOT NULL, "
            "amount BIGINT NOT NULL, last_charge_id TEXT NOT NULL, starts_at TEXT NOT NULL, "
            "expires_at TEXT, auto_renew TEXT NOT NULL DEFAULT 'unknown', "
            "state TEXT NOT NULL DEFAULT 'unknown', review_reason TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_subscription_chains_user_state "
            "ON telegram_subscription_chains(user_id,state)",
            "CREATE INDEX IF NOT EXISTS idx_subscription_chains_user_payload "
            "ON telegram_subscription_chains(user_id,invoice_payload)",
            "CREATE INDEX IF NOT EXISTS idx_subscription_chains_last_charge "
            "ON telegram_subscription_chains(last_charge_id)",
            "CREATE TABLE IF NOT EXISTS subscription_cancel_confirmations ("
            "initial_charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, "
            "admin_id BIGINT NOT NULL, created_at TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'pending')",
            "CREATE TABLE IF NOT EXISTS confirmed_payment_reviews ("
            "charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, payload TEXT NOT NULL, "
            "currency TEXT NOT NULL, amount BIGINT NOT NULL, is_recurring INTEGER NOT NULL, "
            "is_first_recurring INTEGER, expires_at TEXT, reason TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'needs_review', created_at TEXT NOT NULL, "
            "resolved_at TEXT)",
            "CREATE TABLE IF NOT EXISTS telegram_payment_events ("
            "charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, payload TEXT NOT NULL, "
            "currency TEXT NOT NULL, amount BIGINT NOT NULL, is_recurring INTEGER NOT NULL, "
            "is_first_recurring INTEGER, expires_at TEXT, status TEXT NOT NULL DEFAULT 'received', "
            "failure_reason TEXT, received_at TEXT NOT NULL, processed_at TEXT)",
            "CREATE INDEX IF NOT EXISTS idx_telegram_payment_events_status_received "
            "ON telegram_payment_events(status,received_at)",
            "CREATE TABLE IF NOT EXISTS payment_recovery_confirmations ("
            "charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, admin_id BIGINT NOT NULL, "
            "auto_renew INTEGER, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending')",
            "CREATE TABLE IF NOT EXISTS subscriptions ("
            "user_id BIGINT PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL, "
            "starts_at TEXT NOT NULL, expires_at TEXT NOT NULL, "
            "telegram_charge_id TEXT NOT NULL, auto_renew INTEGER NOT NULL DEFAULT 1, "
            "last_payment_charge_id TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS financial_snapshots ("
            "snapshot_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, recorded_at TEXT NOT NULL, "
            "income_kopecks BIGINT NOT NULL, balance_kopecks BIGINT NOT NULL, "
            "debt_ratio TEXT, reserve_months TEXT, risk_level TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS action_tasks ("
            "task_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, title TEXT NOT NULL, "
            "due_at TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, "
            "completed_at TEXT, schedule_locked INTEGER NOT NULL DEFAULT 0, "
            "plan_id TEXT NOT NULL DEFAULT '', supersedes_task_id TEXT)",
            "CREATE TABLE IF NOT EXISTS task_schedule_events ("
            "event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, user_id BIGINT NOT NULL, "
            "old_due_at TEXT NOT NULL, new_due_at TEXT NOT NULL, source TEXT NOT NULL, "
            "created_at TEXT NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_task_schedule_events_user_task "
            "ON task_schedule_events(user_id,task_id,created_at)",
            "CREATE TABLE IF NOT EXISTS action_plan_revisions ("
            "plan_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, "
            "previous_plan_id TEXT, source TEXT NOT NULL, created_at TEXT NOT NULL, "
            "previous_open_count BIGINT NOT NULL DEFAULT 0, "
            "previous_done_count BIGINT NOT NULL DEFAULT 0, "
            "new_task_count BIGINT NOT NULL DEFAULT 0)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_action_plan_revisions_previous "
            "ON action_plan_revisions(previous_plan_id) WHERE previous_plan_id IS NOT NULL",
            "CREATE TABLE IF NOT EXISTS plan_diagnostic_links ("
            "plan_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, snapshot_id TEXT NOT NULL, "
            "recorded_at TEXT NOT NULL, income_kopecks BIGINT NOT NULL, "
            "balance_kopecks BIGINT NOT NULL, debt_ratio TEXT, reserve_months TEXT, "
            "risk_level TEXT NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_plan_diagnostic_links_user "
            "ON plan_diagnostic_links(user_id,recorded_at)",
            "CREATE TABLE IF NOT EXISTS user_reminders ("
            "user_id BIGINT PRIMARY KEY, enabled INTEGER NOT NULL, "
            "next_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "interval_hours INTEGER NOT NULL DEFAULT 24, "
            "timezone_name TEXT NOT NULL DEFAULT 'UTC', "
            "daily_time TEXT NOT NULL DEFAULT '09:00')",
            "CREATE TABLE IF NOT EXISTS task_reminders ("
            "task_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, enabled INTEGER NOT NULL, "
            "next_at TEXT NOT NULL, last_sent_at TEXT)",
            "CREATE INDEX IF NOT EXISTS idx_task_reminders_due "
            "ON task_reminders(enabled,next_at)",
            "CREATE TABLE IF NOT EXISTS ai_consents ("
            "user_id BIGINT PRIMARY KEY, consented_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS privacy_acceptances ("
            "user_id BIGINT PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS terms_acceptances ("
            "user_id BIGINT PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS ai_usage ("
            "user_id BIGINT NOT NULL, period TEXT NOT NULL, request_count BIGINT NOT NULL, "
            "input_tokens BIGINT NOT NULL DEFAULT 0, output_tokens BIGINT NOT NULL DEFAULT 0, "
            "cost_kopecks BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, period))",
            "CREATE TABLE IF NOT EXISTS expense_breakdowns ("
            "user_id BIGINT PRIMARY KEY, data_json TEXT NOT NULL, "
            "updated_at TEXT NOT NULL, expires_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS ai_request_reconciliation_confirmations ("
            "request_id TEXT PRIMARY KEY, admin_id BIGINT NOT NULL, created_at TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'pending', outcome TEXT, input_tokens BIGINT, "
            "output_tokens BIGINT, actual_cost_kopecks BIGINT)",
            "CREATE TABLE IF NOT EXISTS ai_requests ("
            "request_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, period TEXT NOT NULL, "
            "reserve_kopecks BIGINT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, "
            "settled_at TEXT, input_tokens BIGINT NOT NULL DEFAULT 0, "
            "output_tokens BIGINT NOT NULL DEFAULT 0, actual_cost_kopecks BIGINT)",
        ]
        for statement in statements:
            _execute(conn, statement)

        # Backfill reminders for open tasks created before task-level scheduling
        # was introduced. Existing user-level opt-in still gates every delivery.
        _execute(
            conn,
            "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
            "SELECT task_id,user_id,1,due_at,NULL FROM action_tasks "
            "WHERE status='open' ON CONFLICT(task_id) DO NOTHING",
        )

        # Additive migrations keep test/development databases created by an
        # earlier draft compatible without dropping or rebuilding user data.
        if _backend() == "postgres":
            subscription_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='subscriptions'",
                ).fetchall()
            }
            intent_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='payment_intents'",
                ).fetchall()
            }
            payment_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='payments'",
                ).fetchall()
            }
            ai_usage_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='ai_usage'",
                ).fetchall()
            }
            payment_recovery_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='payment_recovery_confirmations'",
                ).fetchall()
            }
            user_reminder_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='user_reminders'",
                ).fetchall()
            }
            action_task_columns = {
                row["column_name"] for row in _execute(
                    conn,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='action_tasks'",
                ).fetchall()
            }
        else:
            subscription_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(subscriptions)"
                ).fetchall()
            }
            intent_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(payment_intents)"
                ).fetchall()
            }
            payment_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(payments)"
                ).fetchall()
            }
            ai_usage_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(ai_usage)"
                ).fetchall()
            }
            payment_recovery_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(payment_recovery_confirmations)"
                ).fetchall()
            }
            user_reminder_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(user_reminders)"
                ).fetchall()
            }
            action_task_columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(action_tasks)"
                ).fetchall()
            }
        if "schedule_locked" not in action_task_columns:
            _execute(
                conn,
                "ALTER TABLE action_tasks ADD COLUMN schedule_locked INTEGER NOT NULL DEFAULT 0",
            )
        if "plan_id" not in action_task_columns:
            _execute(
                conn,
                "ALTER TABLE action_tasks ADD COLUMN plan_id TEXT NOT NULL DEFAULT ''",
            )
        if "supersedes_task_id" not in action_task_columns:
            _execute(
                conn,
                "ALTER TABLE action_tasks ADD COLUMN supersedes_task_id TEXT",
            )
        _execute(
            conn,
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_action_tasks_supersedes "
            "ON action_tasks(supersedes_task_id) WHERE supersedes_task_id IS NOT NULL",
        )
        # Older rows had no explicit plan key. Their shared creation timestamp
        # is the best available grouping key and is backfilled once.
        _execute(
            conn,
            "UPDATE action_tasks SET plan_id='legacy-' || CAST(user_id AS TEXT) || '-' || created_at "
            "WHERE plan_id=''",
        )
        if "interval_hours" not in user_reminder_columns:
            _execute(
                conn,
                "ALTER TABLE user_reminders ADD COLUMN interval_hours INTEGER NOT NULL DEFAULT 24",
            )
        if "timezone_name" not in user_reminder_columns:
            _execute(
                conn,
                "ALTER TABLE user_reminders ADD COLUMN timezone_name TEXT NOT NULL DEFAULT 'UTC'",
            )
        if "daily_time" not in user_reminder_columns:
            _execute(
                conn,
                "ALTER TABLE user_reminders ADD COLUMN daily_time TEXT NOT NULL DEFAULT '09:00'",
            )
        if "user_id" not in payment_recovery_columns:
            _execute(
                conn,
                "ALTER TABLE payment_recovery_confirmations ADD COLUMN user_id BIGINT",
            )
        if "auto_renew" not in payment_recovery_columns:
            _execute(
                conn,
                "ALTER TABLE payment_recovery_confirmations ADD COLUMN auto_renew INTEGER",
            )
        if "checkout_claimed_at" not in intent_columns:
            _execute(
                conn,
                "ALTER TABLE payment_intents ADD COLUMN checkout_claimed_at TEXT",
            )
        if "checkout_query_id" not in intent_columns:
            _execute(
                conn,
                "ALTER TABLE payment_intents ADD COLUMN checkout_query_id TEXT",
            )
        if "auto_renew" not in subscription_columns:
            _execute(
                conn,
                "ALTER TABLE subscriptions ADD COLUMN auto_renew INTEGER NOT NULL DEFAULT 1",
            )
        if "last_payment_charge_id" not in subscription_columns:
            _execute(
                conn,
                "ALTER TABLE subscriptions ADD COLUMN last_payment_charge_id "
                "TEXT NOT NULL DEFAULT ''",
            )
        # Backfill legacy active subscriptions from their latest paid charge.
        # telegram_charge_id remains the original charge required by Telegram
        # to cancel recurring billing; last_payment_charge_id tracks entitlement.
        if "status" not in payment_columns:
            _execute(
                conn,
                "ALTER TABLE payments ADD COLUMN status TEXT NOT NULL DEFAULT 'paid'",
            )
        _execute(
            conn,
            "UPDATE subscriptions SET last_payment_charge_id = COALESCE(("
            "SELECT charge_id FROM payments WHERE payments.user_id=subscriptions.user_id "
            "AND payments.status='paid' ORDER BY created_at DESC LIMIT 1),'') "
            "WHERE last_payment_charge_id='' AND status='active'",
        )
        for column, sql_type in (
            ("input_tokens", "BIGINT NOT NULL DEFAULT 0"),
            ("output_tokens", "BIGINT NOT NULL DEFAULT 0"),
            ("cost_kopecks", "BIGINT NOT NULL DEFAULT 0"),
        ):
            if column not in ai_usage_columns:
                _execute(conn, f"ALTER TABLE ai_usage ADD COLUMN {column} {sql_type}")
        conn.commit()


def create_payment_intent(user_id: int, plan: str, amount: int, payload: str) -> bool:
    """Atomically allow at most one live invoice/checkout per user."""
    now_dt = utc_now()
    now = _iso(now_dt)
    cutoff = _iso(now_dt - timedelta(minutes=30))
    checkout_cutoff = _iso(now_dt - timedelta(minutes=10))
    with get_db() as conn:
        # The per-user lock row serializes competing invoice creation in both
        # SQLite and PostgreSQL. PostgreSQL additionally locks it explicitly.
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()

        _execute(
            conn,
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=? AND status='pending' AND created_at<=?",
            (user_id, cutoff),
        )
        _execute(
            conn,
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=? AND status='checkout' AND checkout_claimed_at<=?",
            (user_id, checkout_cutoff),
        )
        pending = _execute(
            conn,
            "SELECT payload FROM payment_intents "
            "WHERE user_id=? AND status IN ('pending','checkout') LIMIT 1",
            (user_id,),
        ).fetchone()
        if pending is not None:
            conn.commit()
            return False
        _execute(
            conn,
            "INSERT INTO payment_intents "
            "(payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,?,?,'pending',?)",
            (payload, user_id, plan, "XTR", amount, now),
        )
        conn.commit()
        return True


def mark_payment_intent_failed(payload: str) -> bool:
    """Close an invoice intent when Telegram invoice-link creation failed."""
    with get_db() as conn:
        updated = _execute(
            conn,
            "UPDATE payment_intents SET status='failed' "
            "WHERE payload=? AND status='pending'",
            (payload,),
        )
        conn.commit()
        return updated.rowcount == 1


def get_payment_intent(payload: str):
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT * FROM payment_intents WHERE payload = ?",
            (payload,),
        ).fetchone()


def claim_payment_intent_for_checkout(
    payload: str,
    user_id: int,
    currency: str,
    amount: int,
    query_id: str,
) -> bool:
    """Atomically claim a first-payment checkout for a short lease.

    A repeated delivery of the same pre-checkout query is idempotent. A
    different query cannot claim the same invoice while the lease is live.
    """
    now = utc_now()
    now_text = _iso(now)
    checkout_cutoff = _iso(now - timedelta(minutes=10))
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()

        _execute(
            conn,
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=? AND status='checkout' AND checkout_claimed_at<=?",
            (user_id, checkout_cutoff),
        )
        intent = _execute(
            conn,
            "SELECT status,created_at,checkout_claimed_at,checkout_query_id "
            "FROM payment_intents WHERE payload=? AND user_id=? "
            "AND currency=? AND amount=?",
            (payload, user_id, currency, amount),
        ).fetchone()
        if intent is None:
            conn.commit()
            return False

        if (
            intent["status"] == "checkout"
            and intent["checkout_query_id"] == query_id
        ):
            conn.commit()
            return True

        created_at = datetime.fromisoformat(intent["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        invoice_age = now - created_at.astimezone(timezone.utc)
        if not timedelta(0) <= invoice_age <= timedelta(minutes=30):
            conn.commit()
            return False

        reusable_expired_claim = (
            intent["status"] == "expired"
            and intent["checkout_claimed_at"] is not None
            and intent["checkout_claimed_at"] <= checkout_cutoff
        )
        if intent["status"] != "pending" and not reusable_expired_claim:
            conn.commit()
            return False

        other_live_intent = _execute(
            conn,
            "SELECT payload FROM payment_intents WHERE user_id=? "
            "AND payload<>? AND status IN ('pending','checkout') LIMIT 1",
            (user_id, payload),
        ).fetchone()
        if other_live_intent is not None:
            conn.commit()
            return False

        current_subscription = _execute(
            conn,
            "SELECT user_id FROM subscriptions WHERE user_id=? AND status='active' "
            "AND (auto_renew=1 OR expires_at>?)",
            (user_id, now_text),
        ).fetchone()
        if current_subscription is not None:
            conn.commit()
            return False

        updated = _execute(
            conn,
            "UPDATE payment_intents SET status='checkout',checkout_claimed_at=?,"
            "checkout_query_id=? WHERE payload=? AND user_id=?",
            (now_text, query_id, payload, user_id),
        )
        conn.commit()
        return updated.rowcount == 1


def activate_subscription(
    *,
    charge_id: str,
    payload: str,
    user_id: int,
    plan: str,
    currency: str,
    amount: int,
    expires_at: datetime,
    is_first_recurring: bool = True,
) -> bool:
    """Record a first recurring payment or a verified renewal exactly once."""
    now = utc_now()
    expiry = _iso(expires_at)
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()

        existing = _execute(
            conn, "SELECT charge_id FROM payments WHERE charge_id = ?", (charge_id,)
        ).fetchone()
        if existing:
            return False
        intent = _execute(
            conn,
            "SELECT user_id,plan,currency,amount,status FROM payment_intents "
            "WHERE payload = ?",
            (payload,),
        ).fetchone()
        if (
            intent is None
            or intent["user_id"] != user_id
            or intent["plan"] != plan
            or intent["currency"] != currency
            or intent["amount"] != amount
        ):
            raise ValueError("Payment does not match a valid payment intent")

        if is_first_recurring:
            # A successful_payment update is authoritative even if it arrives
            # after the local invoice TTL. Pre-checkout already approved the
            # payment; delayed delivery must not strand a confirmed charge.
            if intent["status"] not in {"pending", "expired", "checkout"}:
                raise ValueError("First recurring payment intent is not payable")
            current = _execute(
                conn,
                "SELECT user_id FROM subscriptions WHERE user_id=? AND status='active' "
                "AND (auto_renew=1 OR expires_at>?)",
                (user_id, _iso(now)),
            ).fetchone()
            if current is not None:
                raise ValueError("User already has an auto-renewing subscription")
        else:
            if intent["status"] != "paid":
                raise ValueError("Renewal does not match a paid first invoice")
            current = _execute(
                conn,
                "SELECT telegram_charge_id,expires_at,last_payment_charge_id,auto_renew FROM subscriptions "
                "WHERE user_id=? AND status='active'",
                (user_id,),
            ).fetchone()
            if current is None or not current["last_payment_charge_id"]:
                raise ValueError("Renewal has no matching active subscription")
            original = _execute(
                conn,
                "SELECT charge_id,created_at FROM payments WHERE charge_id=? AND payload=? "
                "AND user_id=? AND status='paid'",
                (current["telegram_charge_id"], payload, user_id),
            ).fetchone()
            if original is None:
                raise ValueError("Renewal does not match the original paid charge")
            latest_payment = _execute(
                conn,
                "SELECT charge_id FROM payments WHERE charge_id=? AND payload=? "
                "AND user_id=? AND status='paid'",
                (current["last_payment_charge_id"], payload, user_id),
            ).fetchone()
            if latest_payment is None:
                raise ValueError("Renewal does not follow the latest paid charge")
            current_expiry = datetime.fromisoformat(current["expires_at"])
            if current_expiry.tzinfo is None:
                current_expiry = current_expiry.replace(tzinfo=timezone.utc)
            if expiry <= current_expiry:
                raise ValueError("Renewal expiry does not extend the current subscription")
            chain_rows = _execute(
                conn,
                "SELECT initial_charge_id,last_charge_id,state,auto_renew FROM telegram_subscription_chains "
                "WHERE user_id=? AND invoice_payload=?",
                (user_id, payload),
            ).fetchall()
            if len(chain_rows) > 1:
                raise ValueError("Renewal payload maps to multiple subscription chains")
            initial_chain = _execute(
                conn,
                "SELECT initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
                "last_charge_id,state FROM telegram_subscription_chains "
                "WHERE initial_charge_id=?",
                (current["telegram_charge_id"],),
            ).fetchone()
            if initial_chain is not None and (
                initial_chain["user_id"] != user_id
                or initial_chain["invoice_payload"] != payload
                or initial_chain["plan"] != plan
                or initial_chain["currency"] != currency
                or initial_chain["amount"] != amount
            ):
                raise ValueError("Renewal conflicts with the original subscription chain")
            if (
                chain_rows
                and chain_rows[0]["initial_charge_id"] != current["telegram_charge_id"]
            ):
                raise ValueError("Renewal payload maps to a different subscription chain")
            if (
                initial_chain is not None
                and (
                    initial_chain["last_charge_id"] != current["last_payment_charge_id"]
                    or initial_chain["state"] != "active"
                )
            ):
                raise ValueError("Renewal subscription chain is not in a recoverable active state")

        _execute(
            conn,
            "INSERT INTO payments (charge_id,payload,user_id,plan,currency,amount,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (charge_id, payload, user_id, plan, currency, amount, _iso(now)),
        )
        if is_first_recurring:
            intent_updated = _execute(
                conn,
                "UPDATE payment_intents SET status='paid' "
                "WHERE payload=? AND status IN ('pending','expired','checkout')",
                (payload,),
            )
            if intent_updated.rowcount != 1:
                raise ValueError("First recurring payment intent changed before activation")
            subscription_insert = _execute(
                conn,
                "INSERT INTO subscriptions "
                "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,"
                "last_payment_charge_id,updated_at) "
                "VALUES (?,?, 'active',?,?,?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "plan=excluded.plan,status='active',starts_at=excluded.starts_at,"
                "expires_at=excluded.expires_at,telegram_charge_id=excluded.telegram_charge_id,"
                "last_payment_charge_id=excluded.last_payment_charge_id,"
                "auto_renew=1,updated_at=excluded.updated_at",
                (user_id, plan, _iso(now), expiry, charge_id, 1, charge_id, _iso(now)),
            )
            if subscription_insert.rowcount != 1:
                raise ValueError("Subscription entitlement was not written")
            chain_insert = _execute(
                conn,
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?) "
                "ON CONFLICT(initial_charge_id) DO NOTHING",
                (
                    charge_id, user_id, payload, plan, currency, amount, charge_id,
                    _iso(now), expiry, _iso(now), _iso(now),
                ),
            )
            if chain_insert.rowcount != 1:
                raise ValueError("Subscription chain was not created")
        else:
            subscription_update = _execute(
                conn,
                "UPDATE subscriptions SET expires_at=?,last_payment_charge_id=?,"
                "updated_at=? WHERE user_id=? AND telegram_charge_id=? AND status='active'",
                (expiry, charge_id, _iso(now), user_id, current["telegram_charge_id"]),
            )
            if subscription_update.rowcount != 1:
                raise ValueError("Active subscription changed before renewal was committed")
            chain_update = _execute(
                conn,
                "UPDATE telegram_subscription_chains SET last_charge_id=?,expires_at=?,"
                "state='active',review_reason=NULL,updated_at=? "
                "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
                (
                    charge_id, expiry, _iso(now), current["telegram_charge_id"],
                    user_id, payload,
                ),
            )
            if chain_update.rowcount == 0:
                if initial_chain is not None:
                    raise ValueError("Existing subscription chain could not be advanced")
                chain_insert = _execute(
                    conn,
                    "INSERT INTO telegram_subscription_chains "
                    "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                    "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?, 'active',?,?) "
                    "ON CONFLICT(initial_charge_id) DO NOTHING",
                    (
                        current["telegram_charge_id"], user_id, payload, plan, currency,
                        amount, charge_id, original["created_at"], expiry,
                        "enabled" if current["auto_renew"] else "disabled",
                        _iso(now), _iso(now),
                    ),
                )
                if chain_insert.rowcount != 1:
                    raise ValueError("Renewal subscription chain was not created")
        conn.commit()
        return True



def record_confirmed_payment_for_review(
    *,
    charge_id: str,
    payload: str,
    user_id: int,
    currency: str,
    amount: int,
    is_recurring: bool,
    is_first_recurring: bool | None,
    expires_at: datetime | None,
    reason: str,
) -> bool:
    """Persist a Telegram-confirmed payment that cannot safely activate access.

    The review ledger is authoritative for unmatched/ambiguous confirmations.
    When the local intent matches exactly, also record the charge in payments so
    the existing refund and financial audit tools can find it.
    """
    if not charge_id or not payload or type(user_id) is not int:
        raise ValueError("Invalid confirmed payment identity")
    if type(amount) is not int or amount <= 0 or not currency:
        raise ValueError("Invalid confirmed payment amount")
    if type(is_recurring) is not bool:
        raise ValueError("Invalid recurring flag")
    if is_first_recurring is not None and type(is_first_recurring) is not bool:
        raise ValueError("Invalid first recurring flag")
    now = utc_now()
    expiry_text = _iso(expires_at) if expires_at is not None else None
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()

        durable_event = _execute(
            conn,
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if durable_event is not None:
            exact_event_identity = (
                durable_event["user_id"] == user_id
                and durable_event["payload"] == payload
                and durable_event["currency"] == currency
                and durable_event["amount"] == amount
                and durable_event["is_recurring"] == (1 if is_recurring else 0)
                and durable_event["is_first_recurring"] == (
                    None if is_first_recurring is None else (1 if is_first_recurring else 0)
                )
                and durable_event["expires_at"] == expiry_text
            )
            if durable_event["status"] == "processed":
                conn.commit()
                return False
            if not exact_event_identity:
                _execute(
                    conn,
                    "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                    "WHERE charge_id=? AND user_id=? AND status IN ('received','needs_review')",
                    (reason[:500], charge_id, user_id),
                )
                conn.commit()
                return False

        refunded_payment = _execute(
            conn,
            "SELECT payload,user_id,currency,amount,status FROM payments WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if refunded_payment is not None and refunded_payment["status"] == "refunded":
            exact_refund_identity = (
                refunded_payment["payload"] == payload
                and refunded_payment["user_id"] == user_id
                and refunded_payment["currency"] == currency
                and refunded_payment["amount"] == amount
            )
            if exact_refund_identity:
                _execute(
                    conn,
                    "UPDATE telegram_payment_events SET status='processed',"
                    "failure_reason=NULL,processed_at=? "
                    "WHERE charge_id=? AND user_id=? AND status IN ('received','needs_review')",
                    (_iso(now), charge_id, user_id),
                )
            else:
                _execute(
                    conn,
                    "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                    "WHERE charge_id=? AND user_id=? AND status IN ('received','needs_review')",
                    (reason[:500], charge_id, user_id),
                )
            conn.commit()
            return False

        existing = _execute(
            conn,
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing is not None:
            exact_review_identity = (
                existing["user_id"] == user_id
                and existing["payload"] == payload
                and existing["currency"] == currency
                and existing["amount"] == amount
                and existing["is_recurring"] == (1 if is_recurring else 0)
                and existing["is_first_recurring"] == (
                    None if is_first_recurring is None else (1 if is_first_recurring else 0)
                )
                and existing["expires_at"] == expiry_text
            )
            if not exact_review_identity:
                if durable_event is not None:
                    _execute(
                        conn,
                        "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                        "WHERE charge_id=? AND status IN ('received','needs_review')",
                        (
                            "Existing confirmed payment review identity conflicts with durable Telegram event",
                            charge_id,
                        ),
                    )
                conn.commit()
                return False

            _execute(
                conn,
                "UPDATE confirmed_payment_reviews SET status='needs_review',reason=?,resolved_at=NULL "
                "WHERE charge_id=?",
                (reason[:500], charge_id),
            )
            if durable_event is not None:
                _execute(
                    conn,
                    "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                    "WHERE charge_id=? AND status IN ('received','needs_review')",
                    (reason[:500], charge_id),
                )
            conn.commit()
            return False

        intent = _execute(
            conn,
            "SELECT user_id,plan,currency,amount,status FROM payment_intents WHERE payload=?",
            (payload,),
        ).fetchone()
        intent_matches = (
            intent is not None
            and intent["user_id"] == user_id
            and intent["currency"] == currency
            and intent["amount"] == amount
            and intent["plan"] in {"helper", "premium"}
        )
        if intent_matches:
            if is_first_recurring is True:
                _execute(
                    conn,
                    "INSERT INTO telegram_subscription_chains "
                    "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                    "starts_at,expires_at,auto_renew,state,review_reason,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,'unknown','review_required',?,?,?) "
                    "ON CONFLICT(initial_charge_id) DO NOTHING",
                    (
                        charge_id, user_id, payload, intent["plan"], currency, amount,
                        charge_id, _iso(now), expiry_text, reason[:500], _iso(now), _iso(now),
                    ),
                )
            _execute(
                conn,
                "INSERT INTO payments "
                "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
                "VALUES (?,?,?,?,?,?, 'paid',?) ON CONFLICT(charge_id) DO NOTHING",
                (charge_id, payload, user_id, intent["plan"], currency, amount, _iso(now)),
            )
            if is_first_recurring and intent["status"] in {"pending", "expired", "checkout"}:
                _execute(
                    conn,
                    "UPDATE payment_intents SET status='paid' "
                    "WHERE payload=? AND status IN ('pending','expired','checkout')",
                    (payload,),
                )
        elif currency == "XTR":
            # Keep a refundable Stars ledger entry even when no trustworthy plan
            # can be assigned. This sentinel is not an entitlement or product plan.
            _execute(
                conn,
                "INSERT INTO payments "
                "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
                "VALUES (?,?,?,'unmatched',?,?,'paid',?) ON CONFLICT(charge_id) DO NOTHING",
                (charge_id, payload, user_id, currency, amount, _iso(now)),
            )

        _execute(
            conn,
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'needs_review',?)",
            (
                charge_id, user_id, payload, currency, amount, 1 if is_recurring else 0,
                None if is_first_recurring is None else (1 if is_first_recurring else 0),
                expiry_text, reason[:500], _iso(now),
            ),
        )
        if durable_event is not None:
            event_update = _execute(
                conn,
                "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                "WHERE charge_id=? AND status IN ('received','needs_review')",
                (reason[:500], charge_id),
            )
            if event_update.rowcount != 1:
                raise StorageError("Durable payment event changed before review promotion")
        conn.commit()
        return True


def list_confirmed_payment_reviews(user_id: int | None = None, limit: int = 100):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Review limit must be between 1 and 500")
    with get_db() as conn:
        if user_id is None:
            return _execute(
                conn,
                "SELECT charge_id,user_id,payload,currency,amount,is_recurring,"
                "is_first_recurring,expires_at,reason,status,created_at "
                "FROM confirmed_payment_reviews WHERE status='needs_review' "
                "ORDER BY created_at LIMIT ?",
                (limit,),
            ).fetchall()
        return _execute(
            conn,
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,"
            "is_first_recurring,expires_at,reason,status,created_at "
            "FROM confirmed_payment_reviews WHERE user_id=? AND status='needs_review' "
            "ORDER BY created_at LIMIT ?",
            (user_id, limit),
        ).fetchall()



def _payment_recovery_candidate(conn, charge_id: str):
    return _execute(
        conn,
        "SELECT r.charge_id,r.user_id,r.payload,r.currency,r.amount,r.is_recurring,"
        "r.is_first_recurring,r.expires_at,r.reason,r.status AS review_status,"
        "e.status AS event_status,e.user_id AS event_user_id,e.payload AS event_payload,"
        "e.currency AS event_currency,e.amount AS event_amount,"
        "e.is_recurring AS event_is_recurring,"
        "e.is_first_recurring AS event_is_first_recurring,e.expires_at AS event_expires_at,"
        "p.user_id AS payment_user_id,p.payload AS payment_payload,"
        "p.currency AS payment_currency,p.amount AS payment_amount,"
        "p.plan AS payment_plan,p.status AS payment_status,"
        "i.plan AS intent_plan,i.user_id AS intent_user_id,i.currency AS intent_currency,"
        "i.amount AS intent_amount,i.status AS intent_status "
        "FROM confirmed_payment_reviews r "
        "LEFT JOIN telegram_payment_events e ON e.charge_id=r.charge_id "
        "LEFT JOIN payments p ON p.charge_id=r.charge_id "
        "LEFT JOIN payment_intents i ON i.payload=r.payload "
        "WHERE r.charge_id=?",
        (charge_id,),
    ).fetchone()


def _first_payment_recovery_mode(candidate):
    """Classify exact first-payment evidence without granting access."""
    if (
        candidate is None
        or candidate["review_status"] != "needs_review"
        or candidate["currency"] != "XTR"
        or candidate["is_recurring"] != 1
        or candidate["is_first_recurring"] != 1
        or candidate["expires_at"] is None
        or candidate["event_status"] not in {"received", "needs_review"}
        or candidate["event_user_id"] != candidate["user_id"]
        or candidate["event_payload"] != candidate["payload"]
        or candidate["event_currency"] != candidate["currency"]
        or candidate["event_amount"] != candidate["amount"]
        or candidate["event_is_recurring"] != 1
        or candidate["event_is_first_recurring"] != 1
        or candidate["event_expires_at"] != candidate["expires_at"]
        or candidate["intent_plan"] not in {"helper", "premium"}
        or candidate["intent_user_id"] != candidate["user_id"]
        or candidate["intent_currency"] != candidate["currency"]
        or candidate["intent_amount"] != candidate["amount"]
    ):
        return None

    payment_fields = (
        candidate["payment_user_id"],
        candidate["payment_payload"],
        candidate["payment_currency"],
        candidate["payment_amount"],
        candidate["payment_plan"],
        candidate["payment_status"],
    )
    if all(value is None for value in payment_fields):
        if candidate["intent_status"] in {"pending", "checkout", "expired"}:
            return "missing_payment_record"
        return None

    exact_paid_payment = (
        candidate["payment_status"] == "paid"
        and candidate["payment_user_id"] == candidate["user_id"]
        and candidate["payment_payload"] == candidate["payload"]
        and candidate["payment_currency"] == candidate["currency"]
        and candidate["payment_amount"] == candidate["amount"]
        and candidate["payment_plan"] == candidate["intent_plan"]
    )
    if exact_paid_payment and candidate["intent_status"] == "paid":
        return "existing_payment_record"
    if exact_paid_payment and candidate["intent_status"] == "failed":
        return "existing_payment_record_failed_intent"
    return None


def _first_payment_recovery_chain_matches(conn, candidate) -> bool:
    """Require any existing first-payment chain to match its exact immutable receipt."""
    chain_rows = _execute(
        conn,
        "SELECT initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
        "last_charge_id,expires_at,state FROM telegram_subscription_chains "
        "WHERE user_id=? AND invoice_payload=?",
        (candidate["user_id"], candidate["payload"]),
    ).fetchall()
    if not chain_rows:
        return True
    if len(chain_rows) != 1:
        return False

    chain = chain_rows[0]
    return (
        chain["initial_charge_id"] == candidate["charge_id"]
        and chain["user_id"] == candidate["user_id"]
        and chain["invoice_payload"] == candidate["payload"]
        and chain["plan"] == candidate["intent_plan"]
        and chain["currency"] == candidate["currency"]
        and chain["amount"] == candidate["amount"]
        and chain["last_charge_id"] == candidate["charge_id"]
        and chain["expires_at"] == candidate["expires_at"]
        and chain["state"] in {"review_required", "active"}
    )


def prepare_payment_recovery_confirmation(charge_id: str, admin_id: int):
    """Prepare exact first-recurring recovery from a verified payment event."""
    if not charge_id or type(admin_id) is not int:
        raise ValueError("Invalid payment recovery identity")
    with get_db() as conn:
        candidate = _payment_recovery_candidate(conn, charge_id)
        recovery_mode = _first_payment_recovery_mode(candidate)
        if recovery_mode is None:
            return None
        if recovery_mode == "missing_payment_record":
            conflicting_payment = _execute(
                conn,
                "SELECT charge_id FROM payments WHERE user_id=? AND payload=? LIMIT 1",
                (candidate["user_id"], candidate["payload"]),
            ).fetchone()
            if conflicting_payment is not None:
                return None
        expiry = datetime.fromisoformat(candidate["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= utc_now():
            return None
        current = _execute(
            conn,
            "SELECT telegram_charge_id,expires_at,auto_renew,status FROM subscriptions WHERE user_id=?",
            (candidate["user_id"],),
        ).fetchone()
        if current is not None and current["status"] == "active":
            current_expiry = datetime.fromisoformat(current["expires_at"])
            if current_expiry.tzinfo is None:
                current_expiry = current_expiry.replace(tzinfo=timezone.utc)
            if current["auto_renew"] == 1 or current_expiry > utc_now():
                if not (
                    current["telegram_charge_id"] == charge_id
                    and current["expires_at"] == candidate["expires_at"]
                ):
                    return None
        if not _first_payment_recovery_chain_matches(conn, candidate):
            return None
        stale_cutoff = _iso(utc_now() - timedelta(minutes=10))
        _execute(
            conn,
            "UPDATE payment_recovery_confirmations SET status='pending',auto_renew=NULL "
            "WHERE charge_id=? AND status='processing' AND created_at<=? "
            "AND EXISTS (SELECT 1 FROM confirmed_payment_reviews "
            "WHERE confirmed_payment_reviews.charge_id=? "
            "AND confirmed_payment_reviews.status='needs_review')",
            (charge_id,stale_cutoff,charge_id),
        )
        created = _execute(
            conn,
            "INSERT INTO payment_recovery_confirmations (charge_id,user_id,admin_id,created_at,status) "
            "VALUES (?,?,?,?,'pending') ON CONFLICT(charge_id) DO UPDATE SET "
            "user_id=excluded.user_id,admin_id=excluded.admin_id,created_at=excluded.created_at,status='pending' "
            "WHERE payment_recovery_confirmations.status!='processing'",
            (charge_id, candidate["user_id"], admin_id, _iso(utc_now())),
        )
        conn.commit()
        if created.rowcount != 1:
            return None
        result = dict(candidate)
        result["recovery_mode"] = recovery_mode
        return result


def claim_payment_recovery_confirmation(
    charge_id: str, admin_id: int, auto_renew: bool
) -> bool:
    if not charge_id or type(admin_id) is not int or type(auto_renew) is not bool:
        return False
    cutoff = _iso(utc_now() - timedelta(minutes=10))
    with get_db() as conn:
        claimed = _execute(
            conn,
            "UPDATE payment_recovery_confirmations SET status='processing',auto_renew=?,created_at=? "
            "WHERE charge_id=? AND admin_id=? AND status='pending' AND created_at>=?",
            (1 if auto_renew else 0, _iso(utc_now()), charge_id, admin_id, cutoff),
        )
        conn.commit()
        return claimed.rowcount == 1


def list_payment_recovery_confirmations(limit: int = 100):
    """Read-only operator queue for pending or interrupted payment recoveries."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Recovery confirmation limit must be between 1 and 500")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT charge_id,user_id,admin_id,auto_renew,created_at,status "
            "FROM payment_recovery_confirmations "
            "ORDER BY created_at LIMIT ?",
            (limit,),
        ).fetchall()


def release_payment_recovery_confirmation(charge_id: str, admin_id: int) -> bool:
    """Return a failed recovery claim to pending only while its review is unresolved."""
    if not charge_id or type(admin_id) is not int:
        return False
    with get_db() as conn:
        released = _execute(
            conn,
            "UPDATE payment_recovery_confirmations SET status='pending' "
            "WHERE charge_id=? AND admin_id=? AND status='processing' "
            "AND EXISTS (SELECT 1 FROM confirmed_payment_reviews "
            "WHERE confirmed_payment_reviews.charge_id=? "
            "AND confirmed_payment_reviews.status='needs_review')",
            (charge_id,admin_id,charge_id),
        )
        conn.commit()
        return released.rowcount == 1


def recover_confirmed_first_payment(charge_id: str, admin_id: int) -> bool:
    """Atomically restore one exact, Telegram-confirmed first recurring subscription."""
    if not charge_id or type(admin_id) is not int:
        raise ValueError("Invalid payment recovery identity")
    with get_db() as conn:
        confirmation = _execute(
            conn,
            "SELECT admin_id,user_id,auto_renew,status FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if (
            confirmation is None
            or confirmation["admin_id"] != admin_id
            or confirmation["status"] != "processing"
            or confirmation["auto_renew"] not in (0, 1)
        ):
            raise ValueError("Payment recovery was not confirmed by this administrator")

        candidate = _payment_recovery_candidate(conn, charge_id)
        recovery_mode = _first_payment_recovery_mode(candidate)
        if recovery_mode is None:
            raise ValueError("Payment review evidence is missing or inconsistent")
        user_id = candidate["user_id"]
        if confirmation["user_id"] != user_id:
            raise ValueError("Payment recovery confirmation user does not match the payment")
        auto_renew = confirmation["auto_renew"]
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()

        # The confirmation can be released/reclaimed while the user lock is
        # being acquired. Lock and re-read it so the selected auto-renew state
        # belongs to this exact processing lease.
        confirmation_query = (
            "SELECT admin_id,user_id,auto_renew,status FROM payment_recovery_confirmations "
            "WHERE charge_id=?"
        )
        if _backend() == "postgres":
            confirmation_query += " FOR UPDATE"
        confirmation = _execute(conn, confirmation_query, (charge_id,)).fetchone()
        if (
            confirmation is None
            or confirmation["admin_id"] != admin_id
            or confirmation["user_id"] != user_id
            or confirmation["status"] != "processing"
            or confirmation["auto_renew"] not in (0, 1)
        ):
            raise ValueError("Payment recovery confirmation changed before processing")
        auto_renew = confirmation["auto_renew"]

        # Re-read every source under the user lock; preparation is not authority.
        candidate = _payment_recovery_candidate(conn, charge_id)
        recovery_mode = _first_payment_recovery_mode(candidate)
        if (
            recovery_mode is None
            or candidate["event_user_id"] != user_id
        ):
            raise ValueError("Payment evidence no longer meets recovery requirements")

        expiry = datetime.fromisoformat(candidate["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= utc_now():
            raise ValueError("Telegram-confirmed subscription period has already expired")

        current = _execute(
            conn,
            "SELECT telegram_charge_id,expires_at,auto_renew,status FROM subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if current is not None and current["status"] == "active" and (
            current["auto_renew"] == 1
            or (
                datetime.fromisoformat(current["expires_at"]).replace(tzinfo=timezone.utc)
                if datetime.fromisoformat(current["expires_at"]).tzinfo is None
                else datetime.fromisoformat(current["expires_at"])
            ) > utc_now()
        ):
            if not (
                current["telegram_charge_id"] == charge_id
                and current["expires_at"] == candidate["expires_at"]
            ):
                raise ValueError("User already has another active or auto-renewing subscription")

        if not _first_payment_recovery_chain_matches(conn, candidate):
            raise ValueError("First payment recovery chain identity is inconsistent")

        now = _iso(utc_now())
        if recovery_mode == "missing_payment_record":
            conflicting_payment = _execute(
                conn,
                "SELECT charge_id FROM payments WHERE user_id=? AND payload=? LIMIT 1",
                (user_id, candidate["payload"]),
            ).fetchone()
            if conflicting_payment is not None:
                raise ValueError("Another payment already exists for this invoice payload")
            payment_insert = _execute(
                conn,
                "INSERT INTO payments (charge_id,payload,user_id,plan,currency,amount,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    charge_id,candidate["payload"],user_id,candidate["intent_plan"],
                    candidate["currency"],candidate["amount"],now,
                ),
            )
            if payment_insert.rowcount != 1:
                raise ValueError("Payment ledger row was not created")
            intent_update = _execute(
                conn,
                "UPDATE payment_intents SET status='paid' "
                "WHERE payload=? AND user_id=? AND status IN ('pending','checkout','expired')",
                (candidate["payload"],user_id),
            )
            if intent_update.rowcount != 1:
                raise ValueError("Payment intent changed before recovery commit")
        elif recovery_mode == "existing_payment_record_failed_intent":
            intent_update = _execute(
                conn,
                "UPDATE payment_intents SET status='paid' "
                "WHERE payload=? AND user_id=? AND plan=? AND currency=? "
                "AND amount=? AND status='failed'",
                (
                    candidate["payload"],
                    user_id,
                    candidate["intent_plan"],
                    candidate["currency"],
                    candidate["amount"],
                ),
            )
            if intent_update.rowcount != 1:
                raise ValueError("Failed payment intent changed before recovery commit")

        subscription_insert = _execute(
            conn,
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,"
            "last_payment_charge_id,updated_at) VALUES (?,?, 'active',?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET plan=excluded.plan,status='active',"
            "starts_at=excluded.starts_at,expires_at=excluded.expires_at,"
            "telegram_charge_id=excluded.telegram_charge_id,auto_renew=excluded.auto_renew,"
            "last_payment_charge_id=excluded.last_payment_charge_id,updated_at=excluded.updated_at",
            (
                user_id,candidate["intent_plan"],now,candidate["expires_at"],
                charge_id,auto_renew,charge_id,now,
            ),
        )
        if subscription_insert.rowcount != 1:
            raise ValueError("Recovered subscription entitlement was not written")
        chain_update = _execute(
            conn,
            "UPDATE telegram_subscription_chains SET last_charge_id=?,expires_at=?,"
            "auto_renew=?,state='active',review_reason=NULL,updated_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
            (charge_id,candidate["expires_at"],"enabled" if auto_renew else "disabled",now,charge_id,user_id,candidate["payload"]),
        )
        if chain_update.rowcount == 0:
            chain_insert = _execute(
                conn,
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,?)",
                (
                    charge_id,user_id,candidate["payload"],candidate["intent_plan"],
                    candidate["currency"],candidate["amount"],charge_id,now,
                    candidate["expires_at"],"enabled" if auto_renew else "disabled",now,now,
                ),
            )
            if chain_insert.rowcount != 1:
                raise ValueError("Recovered subscription chain was not created")
        review = _execute(
            conn,
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=? AND status='needs_review'",
            (now,charge_id),
        )
        event = _execute(
            conn,
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now,charge_id),
        )
        confirmation_deleted = _execute(
            conn,
            "DELETE FROM payment_recovery_confirmations WHERE charge_id=? AND admin_id=? "
            "AND status='processing'",
            (charge_id,admin_id),
        )
        # Entitlement, chain, review, inbox and confirmation form one recovery.
        # Never commit access if any exact reconciliation record changed meanwhile.
        if (
            review.rowcount != 1
            or event.rowcount != 1
            or confirmation_deleted.rowcount != 1
        ):
            raise ValueError("Payment recovery records changed before commit")
        conn.commit()
        return True


def record_telegram_payment_event(
    *,
    charge_id: str,
    payload: str,
    user_id: int,
    currency: str,
    amount: int,
    is_recurring: bool,
    is_first_recurring: bool | None,
    expires_at: datetime | None,
) -> bool:
    """Durably record Telegram's confirmed payment before entitlement processing.

    Charge ID is the idempotency key. A repeated identical event is harmless;
    a conflicting event with the same charge ID is rejected for manual review.
    """
    if not charge_id or not payload or type(user_id) is not int:
        raise ValueError("Invalid Telegram payment event identity")
    if not currency or type(amount) is not int or amount <= 0:
        raise ValueError("Invalid Telegram payment event amount")
    if type(is_recurring) is not bool:
        raise ValueError("Invalid recurring flag")
    if is_first_recurring is not None and type(is_first_recurring) is not bool:
        raise ValueError("Invalid first recurring flag")
    expiry_text = _iso(expires_at) if expires_at is not None else None
    now = _iso(utc_now())
    with get_db() as conn:
        expected = (
            user_id, payload, currency, amount, 1 if is_recurring else 0,
            None if is_first_recurring is None else (1 if is_first_recurring else 0),
            expiry_text,
        )
        # The unique charge_id constraint is the concurrency boundary. Do not
        # SELECT first and then INSERT: two webhook deliveries can both observe
        # no row and race into a unique-key violation. The losing delivery
        # re-reads the winner and validates every immutable event field.
        inserted = _execute(
            conn,
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status,received_at) VALUES (?,?,?,?,?,?,?,?, 'received',?) "
            "ON CONFLICT(charge_id) DO NOTHING",
            (
                charge_id, user_id, payload, currency, amount,
                1 if is_recurring else 0,
                None if is_first_recurring is None else (1 if is_first_recurring else 0),
                expiry_text, now,
            ),
        )
        if inserted.rowcount == 1:
            conn.commit()
            return True

        existing = _execute(
            conn,
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at "
            "FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing is None:
            # Defensive fail-closed branch: a conflict must resolve to the
            # exact unique-key row before the webhook can be acknowledged.
            raise StorageError("Telegram payment event conflict could not be reconciled")
        actual = tuple(existing[key] for key in (
            "user_id", "payload", "currency", "amount", "is_recurring",
            "is_first_recurring", "expires_at",
        ))
        conn.commit()
        if actual != expected:
            raise ValueError("Telegram charge ID conflicts with an existing payment event")
        return False


def get_telegram_payment_event(charge_id: str):
    """Return the full durable inbox event for exact-charge manual reconciliation."""
    if not charge_id:
        return None
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,"
            "is_first_recurring,expires_at,status,failure_reason,received_at "
            "FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()


def get_telegram_payment_event_status(charge_id: str):
    """Return the durable inbox status for one Telegram charge, if recorded."""
    if not charge_id:
        return None
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        return row["status"] if row is not None else None


def mark_telegram_payment_event_review(charge_id: str, reason: str) -> bool:
    """Mark a durably received payment as requiring operator review."""
    if not charge_id or not reason:
        raise ValueError("Charge ID and review reason are required")
    with get_db() as conn:
        updated = _execute(
            conn,
            "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (reason[:500], charge_id),
        )
        conn.commit()
        return updated.rowcount == 1


def _has_exact_committed_payment_entitlement(
    conn,
    charge_id: str,
    event,
) -> bool:
    """Verify one inbox event against its paid intent, payment, subscription and chain.

    The caller must hold the per-user payment lock and pass the event re-read
    after acquiring it. This function performs no writes.
    """
    if (
        event is None
        or event["status"] not in {"received", "needs_review"}
        or event["currency"] != "XTR"
        or event["is_recurring"] != 1
        or event["is_first_recurring"] not in (0, 1)
        or event["expires_at"] is None
    ):
        return False

    payment = _execute(
        conn,
        "SELECT user_id,payload,plan,currency,amount,status,created_at "
        "FROM payments WHERE charge_id=?",
        (charge_id,),
    ).fetchone()
    if (
        payment is None
        or payment["user_id"] != event["user_id"]
        or payment["payload"] != event["payload"]
        or payment["currency"] != event["currency"]
        or payment["amount"] != event["amount"]
        or payment["status"] != "paid"
    ):
        return False

    intent = _execute(
        conn,
        "SELECT user_id,plan,currency,amount,status "
        "FROM payment_intents WHERE payload=?",
        (event["payload"],),
    ).fetchone()
    if (
        intent is None
        or intent["user_id"] != event["user_id"]
        or intent["plan"] != payment["plan"]
        or intent["currency"] != event["currency"]
        or intent["amount"] != event["amount"]
        or intent["status"] != "paid"
    ):
        return False

    review = _execute(
        conn,
        "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at "
        "FROM confirmed_payment_reviews WHERE charge_id=?",
        (charge_id,),
    ).fetchone()
    if review is not None and (
        review["user_id"] != event["user_id"]
        or review["payload"] != event["payload"]
        or review["currency"] != event["currency"]
        or review["amount"] != event["amount"]
        or review["is_recurring"] != event["is_recurring"]
        or review["is_first_recurring"] != event["is_first_recurring"]
        or review["expires_at"] != event["expires_at"]
    ):
        return False

    subscription = _execute(
        conn,
        "SELECT user_id,plan,status,telegram_charge_id,last_payment_charge_id,expires_at "
        "FROM subscriptions WHERE user_id=?",
        (event["user_id"],),
    ).fetchone()
    if (
        subscription is None
        or subscription["status"] != "active"
        or subscription["plan"] != payment["plan"]
        or not subscription["last_payment_charge_id"]
    ):
        return False

    chains = _execute(
        conn,
        "SELECT initial_charge_id,last_charge_id,plan,currency,amount,expires_at,state "
        "FROM telegram_subscription_chains WHERE user_id=? AND invoice_payload=?",
        (event["user_id"], event["payload"]),
    ).fetchall()
    if len(chains) != 1:
        return False
    chain = chains[0]
    if (
        chain["state"] != "active"
        or chain["initial_charge_id"] != subscription["telegram_charge_id"]
        or chain["last_charge_id"] != subscription["last_payment_charge_id"]
        or chain["plan"] != payment["plan"]
        or chain["currency"] != payment["currency"]
        or chain["amount"] != payment["amount"]
        or chain["expires_at"] is None
        or chain["expires_at"] != subscription["expires_at"]
    ):
        return False

    event_expiry = datetime.fromisoformat(event["expires_at"])
    chain_expiry = datetime.fromisoformat(chain["expires_at"])
    if event_expiry.tzinfo is None:
        event_expiry = event_expiry.replace(tzinfo=timezone.utc)
    if chain_expiry.tzinfo is None:
        chain_expiry = chain_expiry.replace(tzinfo=timezone.utc)
    if event_expiry > chain_expiry:
        return False

    if event["is_first_recurring"] == 1:
        if chain["initial_charge_id"] != charge_id:
            return False
    elif chain["initial_charge_id"] == charge_id:
        return False

    if chain["last_charge_id"] == charge_id:
        if chain["expires_at"] != event["expires_at"]:
            return False
    else:
        # A later renewal may have advanced the same verified chain before
        # this earlier inbox event is finalized.
        latest_payment = _execute(
            conn,
            "SELECT user_id,payload,plan,currency,amount,status,created_at "
            "FROM payments WHERE charge_id=?",
            (chain["last_charge_id"],),
        ).fetchone()
        if (
            latest_payment is None
            or latest_payment["user_id"] != event["user_id"]
            or latest_payment["payload"] != event["payload"]
            or latest_payment["plan"] != payment["plan"]
            or latest_payment["currency"] != payment["currency"]
            or latest_payment["amount"] != payment["amount"]
            or latest_payment["status"] != "paid"
            or latest_payment["created_at"] < payment["created_at"]
            or chain_expiry <= event_expiry
        ):
            return False

    return True


def mark_telegram_payment_event_processed(charge_id: str) -> bool:
    """Finalize an inbox event only when its exact paid entitlement is durable."""
    if not charge_id:
        raise ValueError("Charge ID is required")
    with get_db() as conn:
        event = _execute(
            conn,
            "SELECT user_id,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None:
            return False
        if event["status"] == "processed":
            conn.commit()
            return True
        if event["status"] not in {"received", "needs_review"}:
            return False

        # Serialize finalization with activation, renewal, refund and manual
        # reconciliation. Re-read all evidence after taking the same user lock.
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (event["user_id"],),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (event["user_id"],)).fetchone()

        event = _execute(
            conn,
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None or event["status"] == "processed":
            conn.commit()
            return event is not None
        if not _has_exact_committed_payment_entitlement(conn, charge_id, event):
            return False

        now = _iso(utc_now())
        updated = _execute(
            conn,
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now, charge_id),
        )
        if updated.rowcount != 1:
            existing = _execute(
                conn,
                "SELECT status FROM telegram_payment_events WHERE charge_id=?",
                (charge_id,),
            ).fetchone()
            conn.commit()
            return existing is not None and existing["status"] == "processed"
        conn.commit()
        return True


def list_pending_telegram_payment_events(limit: int = 100):
    """Read-only queue of payment events not yet durably processed."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Payment event limit must be between 1 and 500")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,"
            "is_first_recurring,expires_at,status,failure_reason,received_at "
            "FROM telegram_payment_events WHERE status IN ('received','needs_review') "
            "ORDER BY received_at LIMIT ?",
            (limit,),
        ).fetchall()


def list_telegram_subscription_chains(
    user_id: int | None = None,
    limit: int = 100,
):
    """Return chain ledger rows for diagnostics; never used to grant access."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Chain limit must be between 1 and 500")
    with get_db() as conn:
        if user_id is None:
            return _execute(
                conn,
                "SELECT * FROM telegram_subscription_chains "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return _execute(
            conn,
            "SELECT * FROM telegram_subscription_chains WHERE user_id=? "
            "ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()



def get_telegram_subscription_chain(initial_charge_id: str):
    if not initial_charge_id:
        return None
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT * FROM telegram_subscription_chains WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()


def prepare_chain_cancel_confirmation(
    initial_charge_id: str,
    user_id: int,
    admin_id: int,
) -> bool:
    """Create a short-lived second-step confirmation for one exact chain."""
    if not initial_charge_id or type(user_id) is not int or type(admin_id) is not int:
        raise ValueError("Invalid subscription cancellation identity")
    now = _iso(utc_now())
    with get_db() as conn:
        chain = _execute(
            conn,
            "SELECT user_id,auto_renew FROM telegram_subscription_chains "
            "WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()
        if (
            chain is None
            or chain["user_id"] != user_id
            or chain["auto_renew"] != "enabled"
        ):
            return False
        created = _execute(
            conn,
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES (?,?,?,?, 'pending') "
            "ON CONFLICT(initial_charge_id) DO UPDATE SET "
            "user_id=excluded.user_id,admin_id=excluded.admin_id,"
            "created_at=excluded.created_at,status='pending' "
            "WHERE subscription_cancel_confirmations.status!='processing'",
            (initial_charge_id, user_id, admin_id, now),
        )
        conn.commit()
        return created.rowcount == 1


def claim_chain_cancel_confirmation(
    initial_charge_id: str,
    admin_id: int,
) -> bool:
    """Atomically claim a pending confirmation; only one handler may call Telegram."""
    if not initial_charge_id or type(admin_id) is not int:
        return False
    cutoff = _iso(utc_now() - timedelta(minutes=10))
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT admin_id,created_at,status FROM subscription_cancel_confirmations "
            "WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()
        if (
            row is None
            or row["admin_id"] != admin_id
            or row["status"] != "pending"
            or row["created_at"] < cutoff
        ):
            return False
        claimed = _execute(
            conn,
            "UPDATE subscription_cancel_confirmations SET status='processing' "
            "WHERE initial_charge_id=? AND admin_id=? AND status='pending' AND created_at>=?",
            (initial_charge_id, admin_id, cutoff),
        )
        conn.commit()
        return claimed.rowcount == 1



def list_chain_cancel_confirmations(limit: int = 100):
    """Read-only operator queue for pending or uncertain chain cancellation attempts."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Confirmation limit must be between 1 and 500")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT initial_charge_id,user_id,admin_id,created_at,status "
            "FROM subscription_cancel_confirmations "
            "WHERE status IN ('pending','processing') ORDER BY created_at LIMIT ?",
            (limit,),
        ).fetchall()



def finish_chain_cancel_confirmation(
    initial_charge_id: str,
    admin_id: int,
) -> bool:
    with get_db() as conn:
        deleted = _execute(
            conn,
            "DELETE FROM subscription_cancel_confirmations "
            "WHERE initial_charge_id=? AND admin_id=? AND status='processing'",
            (initial_charge_id, admin_id),
        )
        conn.commit()
        return deleted.rowcount == 1


def mark_telegram_subscription_chain_cancelled(
    initial_charge_id: str,
    user_id: int,
) -> bool:
    """Record cancellation of auto-renewal for this exact chain; preserve expiry."""
    now = _iso(utc_now())
    with get_db() as conn:
        # Keep the entitlement row and the per-chain audit ledger in sync.
        # The exact original charge ID prevents touching a newer subscription.
        subscription = _execute(
            conn,
            "UPDATE subscriptions SET auto_renew=0,updated_at=? "
            "WHERE telegram_charge_id=? AND user_id=? AND status='active' AND auto_renew=1",
            (now, initial_charge_id, user_id),
        )
        chain = _execute(
            conn,
            "UPDATE telegram_subscription_chains SET auto_renew='disabled',updated_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND auto_renew='enabled'",
            (now, initial_charge_id, user_id),
        )
        # Both ledgers must move together. If either exact row is missing,
        # roll back the other UPDATE so a partial cancellation is never reported
        # as successful and the two sources cannot drift apart.
        if subscription.rowcount != 1 or chain.rowcount != 1:
            conn.rollback()
            return False
        conn.commit()
        return True


def get_subscription(user_id: int):
    with get_db() as conn:
        row = _execute(
            conn, "SELECT * FROM subscriptions WHERE user_id = ?", (user_id,)
        ).fetchone()
    if row is None:
        return None
    expires_at = datetime.fromisoformat(row["expires_at"])
    # Older SQLite records may contain naive ISO timestamps; interpret them as UTC.
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if row["status"] != "active" or expires_at <= utc_now():
        return None
    return row


def get_subscription_for_cancellation(user_id: int):
    """Return an active auto-renewing subscription even when its access has expired."""
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT * FROM subscriptions "
            "WHERE user_id=? AND status='active' AND auto_renew=1",
            (user_id,),
        ).fetchone()


def _plan_task_due_days(titles: list[str], horizon_days: int) -> list[int]:
    """Schedule ordinary actions across the horizon and keep explicit checkpoints exact."""
    if type(horizon_days) is not int or not 1 <= horizon_days <= 90:
        raise ValueError("Plan horizon must be between 1 and 90 days")
    checkpoint_pattern = re.compile(r"^Контрольная точка\s+(30|60|90)\s+дней:", re.IGNORECASE)
    due_days: list[int | None] = []
    ordinary_positions: list[int] = []
    for position, title in enumerate(titles):
        match = checkpoint_pattern.match(title.strip())
        if match:
            checkpoint_day = int(match.group(1))
            if checkpoint_day > horizon_days:
                raise ValueError("A plan checkpoint exceeds the selected plan horizon")
            due_days.append(checkpoint_day)
        else:
            due_days.append(None)
            ordinary_positions.append(position)
    ordinary_total = len(ordinary_positions)
    for index, position in enumerate(ordinary_positions, start=1):
        due_days[position] = max(1, round(index * horizon_days / ordinary_total))
    return [int(day) for day in due_days]


def finalize_diagnostic(
    answers, result, task_titles: list[str], horizon_days: int = 30
) -> bool:
    """Atomically commit profile, clear progress, record snapshot and create its plan.

    A retry after a successful commit is idempotent: the progress row is gone and
    the exact completed profile/snapshot pair proves that this run already committed.
    """
    if type(horizon_days) is not int or not 1 <= horizon_days <= 90:
        raise ValueError("Plan horizon must be between 1 and 90 days")
    if not isinstance(task_titles, list) or not task_titles or any(
        not isinstance(title, str) or not title.strip() or len(title.strip()) > 500
        for title in task_titles
    ):
        raise ValueError("Diagnostic plan titles must be non-empty strings of at most 500 characters")

    if answers.current_step != "complete":
        raise ValueError("Diagnostic answers are not marked complete")
    if not isinstance(answers.income_stability, str) or answers.income_stability.strip().casefold() not in {
        "stable", "unstable", "стабильный", "нестабильный", "нестабильная"
    }:
        raise ValueError("Final income stability answer is invalid")

    user_id = answers.user_id
    selected_titles = [title.strip() for title in task_titles]
    due_days_by_task = _plan_task_due_days(selected_titles, horizon_days)
    now = utc_now()
    now_iso = _iso(now)
    plan_id = uuid.uuid4().hex

    with get_db() as conn:
        progress = _execute(
            conn,
            "SELECT user_id,current_step,answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if progress is not None and progress["current_step"] != "stability":
            raise StorageError(
                "Saved diagnostic progress is not at the final questionnaire step"
            )
        if progress is not None:
            try:
                saved_answers = json.loads(progress["answers_json"])
                if not isinstance(saved_answers, dict):
                    raise ValueError("Progress payload must be a JSON object")
                _validate_progress_payload(
                    saved_answers, user_id, progress["current_step"]
                )
                last_message_id = saved_answers.pop("last_message_id", None)
                if last_message_id is not None and (
                    type(last_message_id) is not int or last_message_id <= 0
                ):
                    raise ValueError("Progress last_message_id is invalid")
                saved_answers["current_step"] = progress["current_step"]
                expected_answers = asdict(answers)
                expected_answers["current_step"] = progress["current_step"]
                # The final stability answer is supplied by the current message;
                # the durable progress row still contains the default from step 9.
                expected_answers["income_stability"] = saved_answers["income_stability"]
                if saved_answers != expected_answers:
                    raise StorageError(
                        "Submitted diagnostic answers do not match persisted progress"
                    )
            except StorageError:
                raise
            except (json.JSONDecodeError, TypeError, ValueError, KeyError, OverflowError) as exc:
                raise StorageError(
                    "Saved diagnostic progress cannot be verified safely"
                ) from exc
        if progress is None:
            profile = _execute(
                conn,
                "SELECT income_kopecks,essential_expenses_kopecks,"
                "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
                "has_overdue,tracks_expenses,has_budget,impulse_spending,income_stability,"
                "current_step FROM user_answers WHERE user_id=?",
                (user_id,),
            ).fetchone()
            expected_profile = (
                answers.income_kopecks,
                answers.essential_expenses_kopecks,
                answers.discretionary_expenses_kopecks,
                answers.debt_payment_kopecks,
                answers.savings_kopecks,
                bool(answers.has_overdue),
                bool(answers.tracks_expenses),
                bool(answers.has_budget),
                bool(answers.impulse_spending),
                answers.income_stability,
                "complete",
            )
            if profile is None or tuple(
                profile[field]
                for field in (
                    "income_kopecks", "essential_expenses_kopecks",
                    "discretionary_expenses_kopecks", "debt_payment_kopecks",
                    "savings_kopecks", "has_overdue", "tracks_expenses",
                    "has_budget", "impulse_spending", "income_stability",
                    "current_step",
                )
            ) != expected_profile:
                raise StorageError(
                    "No matching in-progress diagnostic or committed profile exists"
                )
            snapshot = _execute(
                conn,
                "SELECT snapshot_id FROM financial_snapshots WHERE user_id=? "
                "AND income_kopecks=? AND balance_kopecks=? AND risk_level=? "
                "ORDER BY recorded_at DESC LIMIT 1",
                (user_id, answers.income_kopecks, result.balance_kopecks, result.level),
            ).fetchone()
            if snapshot is None:
                raise StorageError(
                    "Completed profile exists without its diagnostic snapshot"
                )
            conn.commit()
            return False

        _save_user_record(conn, answers)
        deleted = _execute(
            conn,
            "DELETE FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        )
        if deleted.rowcount != 1:
            raise StorageError("Diagnostic progress changed during finalization")

        snapshot_id = uuid.uuid4().hex
        _execute(
            conn,
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) VALUES (?,?,?,?,?,?,?,?)",
            (
                snapshot_id,
                user_id,
                now_iso,
                answers.income_kopecks,
                result.balance_kopecks,
                str(result.debt_ratio) if result.debt_ratio is not None else None,
                str(result.reserve_months) if result.reserve_months is not None else None,
                str(result.level),
            ),
        )
        _execute(
            conn,
            "DELETE FROM financial_snapshots WHERE user_id=? AND snapshot_id NOT IN "
            "(SELECT snapshot_id FROM financial_snapshots WHERE user_id=? "
            "ORDER BY recorded_at DESC LIMIT 12)",
            (user_id, user_id),
        )
        previous_plan = _execute(
            conn,
            "SELECT plan_id,COUNT(*) AS total, "
            "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count, "
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_count "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done') "
            "GROUP BY plan_id ORDER BY MAX(created_at) DESC,plan_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        previous_plan_id = previous_plan["plan_id"] if previous_plan else None
        previous_open_count = int(previous_plan["open_count"] or 0) if previous_plan else 0
        previous_done_count = int(previous_plan["done_count"] or 0) if previous_plan else 0
        _execute(
            conn,
            "UPDATE action_tasks SET status=CASE WHEN status='done' "
            "THEN 'archived_done' ELSE 'archived' END "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        )
        _execute(
            conn,
            "UPDATE task_reminders SET enabled=0 WHERE user_id=?",
            (user_id,),
        )
        for title, due_days in zip(selected_titles, due_days_by_task):
            task_id = uuid.uuid4().hex
            due_at = _iso(now + timedelta(days=due_days))
            _execute(
                conn,
                "INSERT INTO action_tasks "
                "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id) "
                "VALUES (?,?,?,?, 'open',?,NULL,?)",
                (task_id, user_id, title, due_at, now_iso, plan_id),
            )
            _execute(
                conn,
                "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
                "VALUES (?,?,1,?,NULL)",
                (task_id, user_id, due_at),
            )
        _execute(
            conn,
            "INSERT INTO action_plan_revisions "
            "(plan_id,user_id,previous_plan_id,source,created_at,previous_open_count,"
            "previous_done_count,new_task_count) VALUES (?,?,?,?,?,?,?,?)",
            (
                plan_id, user_id, previous_plan_id, "diagnostic_refresh", now_iso,
                previous_open_count, previous_done_count, len(selected_titles),
            ),
        )
        _execute(
            conn,
            "INSERT INTO plan_diagnostic_links "
            "(plan_id,user_id,snapshot_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                plan_id, user_id, snapshot_id, now_iso, answers.income_kopecks,
                result.balance_kopecks,
                str(result.debt_ratio) if result.debt_ratio is not None else None,
                str(result.reserve_months) if result.reserve_months is not None else None,
                str(result.level),
            ),
        )
        conn.commit()
        return True


def record_financial_snapshot(user_id: int, answers, result) -> None:
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) VALUES (?,?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex,
                user_id,
                _iso(utc_now()),
                answers.income_kopecks,
                result.balance_kopecks,
                str(result.debt_ratio) if result.debt_ratio is not None else None,
                str(result.reserve_months) if result.reserve_months is not None else None,
                str(result.level),
            ),
        )
        _execute(
            conn,
            "DELETE FROM financial_snapshots WHERE user_id=? AND snapshot_id NOT IN "
            "(SELECT snapshot_id FROM financial_snapshots WHERE user_id=? "
            "ORDER BY recorded_at DESC LIMIT 12)",
            (user_id, user_id),
        )
        conn.commit()


def get_financial_snapshots(user_id: int, limit: int = 2):
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT recorded_at,income_kopecks,balance_kopecks,debt_ratio,"
            "reserve_months,risk_level FROM financial_snapshots "
            "WHERE user_id=? ORDER BY recorded_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()


def get_financial_snapshots_with_consent(user_id: int, limit: int = 2):
    """Read financial history under one same-user fence and current-consent UoW."""
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("financial history limit must be between 1 and 12")
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        acceptance = uow.privacy_consent.get_privacy_acceptance(user_id=user_id)
        if acceptance is None:
            return None
        return uow.financial_history.get_snapshots(
            user_id=user_id, privacy_version=acceptance.version, limit=limit
        )


def add_plan_tasks(
    user_id: int,
    titles: list[str],
    horizon_days: int = 30,
    *,
    idempotency_key: str | None = None,
) -> int:
    if type(horizon_days) is not int or not 1 <= horizon_days <= 90:
        raise ValueError("Plan horizon must be between 1 and 90 days")
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if not isinstance(titles, (list, tuple)) or not titles:
        raise ValueError("An action plan must contain at least one task")
    selected_titles = []
    for title in titles:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 500:
            raise ValueError("Every action-plan task must be a non-empty title of at most 500 characters")
        selected_titles.append(title.strip())
    due_days_by_task = _plan_task_due_days(selected_titles, horizon_days)

    if idempotency_key is not None:
        if (
            not isinstance(idempotency_key, str)
            or not idempotency_key
            or idempotency_key != idempotency_key.strip()
            or len(idempotency_key) > 512
        ):
            raise ValueError("idempotency_key must be canonical and bounded")
        plan_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"antibednost:premium-purchase-plan:v1:{user_id}:{idempotency_key}",
        ).hex
        revision_source = "premium_purchase"
    else:
        plan_id = uuid.uuid4().hex
        revision_source = "manual_rebuild"

    now = utc_now()
    now_text = _iso(now)
    created = 0
    with get_db() as conn:
        if idempotency_key is not None:
            paid_charge = _execute(
                conn,
                "UPDATE payments SET status=status WHERE charge_id=? AND user_id=? "
                "AND plan='premium' AND status='paid'",
                (idempotency_key, user_id),
            )
            if paid_charge.rowcount != 1:
                conn.commit()
                return 0

            latest_subscription = _execute(
                conn,
                "UPDATE subscriptions SET updated_at=updated_at "
                "WHERE user_id=? AND status='active' AND plan='premium' AND last_payment_charge_id=?",
                (user_id, idempotency_key),
            )
            if latest_subscription.rowcount != 1:
                conn.commit()
                return 0

            existing_revision = _execute(
                conn,
                "SELECT user_id,source,new_task_count FROM action_plan_revisions "
                "WHERE plan_id=?",
                (plan_id,),
            ).fetchone()
            if existing_revision is not None:
                existing_titles = [
                    row["title"] for row in _execute(
                        conn,
                        "SELECT title FROM action_tasks WHERE plan_id=? ORDER BY title,task_id",
                        (plan_id,),
                    ).fetchall()
                ]
                if (
                    existing_revision["user_id"] != user_id
                    or existing_revision["source"] != revision_source
                    or existing_revision["new_task_count"] != len(selected_titles)
                    or sorted(existing_titles) != sorted(selected_titles)
                ):
                    raise StorageError(
                        "Premium plan idempotency key is already bound to different plan content"
                    )
                conn.commit()
                return 0

            orphan_tasks = _execute(
                conn,
                "SELECT COUNT(*) AS count FROM action_tasks WHERE plan_id=?",
                (plan_id,),
            ).fetchone()
            if orphan_tasks is not None and orphan_tasks["count"]:
                raise StorageError(
                    "Premium plan idempotency key has task rows without a revision"
                )

        # Capture the previous generation before archiving it.
        previous_plan = _execute(
            conn,
            "SELECT plan_id,COUNT(*) AS total, "
            "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count, "
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_count "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done') "
            "GROUP BY plan_id ORDER BY MAX(created_at) DESC,plan_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        previous_plan_id = previous_plan["plan_id"] if previous_plan else None
        previous_open_count = int(previous_plan["open_count"] or 0) if previous_plan else 0
        previous_done_count = int(previous_plan["done_count"] or 0) if previous_plan else 0
        _execute(
            conn,
            "UPDATE action_tasks SET status=CASE WHEN status='done' "
            "THEN 'archived_done' ELSE 'archived' END "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        )
        _execute(
            conn,
            "UPDATE task_reminders SET enabled=0 WHERE user_id=?",
            (user_id,),
        )
        for title, due_days in zip(selected_titles, due_days_by_task):
            task_id = uuid.uuid4().hex
            due_at = now + timedelta(days=due_days)
            due_at_iso = _iso(due_at)
            _execute(
                conn,
                "INSERT INTO action_tasks "
                "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id) "
                "VALUES (?,?,?,?, 'open',?,NULL,?)",
                (task_id, user_id, title, due_at_iso, now_text, plan_id),
            )
            _execute(
                conn,
                "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
                "VALUES (?,?,1,?,NULL)",
                (task_id, user_id, due_at_iso),
            )
            created += 1
        _execute(
            conn,
            "INSERT INTO action_plan_revisions "
            "(plan_id,user_id,previous_plan_id,source,created_at,previous_open_count,"
            "previous_done_count,new_task_count) VALUES (?,?,?,?,?,?,?,?)",
            (
                plan_id, user_id, previous_plan_id, revision_source, now_text,
                previous_open_count, previous_done_count, created,
            ),
        )
        conn.commit()
    return created

def list_tasks(user_id: int):
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT task_id,title,due_at,status,completed_at FROM action_tasks "
            "WHERE user_id = ? AND status IN ('open','done') ORDER BY due_at,created_at",
            (user_id,),
        ).fetchall()


def complete_task(user_id: int, task_id: str) -> bool:
    with get_db() as conn:
        cursor = _execute(
            conn,
            "UPDATE action_tasks SET status='done',completed_at=? "
            "WHERE user_id=? AND task_id=? AND status='open'",
            (_iso(utc_now()), user_id, task_id),
        )
        if cursor.rowcount == 1:
            _execute(
                conn,
                "UPDATE task_reminders SET enabled=0 WHERE task_id=? AND user_id=?",
                (task_id, user_id),
            )
        conn.commit()
        return cursor.rowcount == 1


def rebalance_overdue_tasks(user_id: int) -> int:
    """Adapt overdue unlocked actions; completed, manually moved and milestone dates stay fixed."""
    now = utc_now()
    with get_db() as conn:
        changed = _rebalance_overdue_tasks_in_transaction(conn, user_id, now, _execute)
        conn.commit()
    return changed


def reschedule_task(user_id: int, task_id: str, days_from_today: int) -> bool:
    """Move one open task to a date 1–30 days from now using optimistic concurrency."""
    if type(days_from_today) is not int or not 1 <= days_from_today <= 30:
        raise ValueError("Task reschedule must be between 1 and 30 days")
    now = utc_now()
    new_due_at = _iso(now + timedelta(days=days_from_today))
    with get_db() as conn:
        current = _execute(
            conn,
            "SELECT due_at FROM action_tasks "
            "WHERE user_id=? AND task_id=? AND status='open'",
            (user_id, task_id),
        ).fetchone()
        if current is None:
            conn.commit()
            return False
        updated = _execute(
            conn,
            "UPDATE action_tasks SET due_at=?,schedule_locked=1 "
            "WHERE user_id=? AND task_id=? AND status='open' AND due_at=?",
            (new_due_at, user_id, task_id, current["due_at"]),
        )
        if updated.rowcount == 1:
            _execute(
                conn,
                "INSERT INTO task_schedule_events "
                "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
                "VALUES (?,?,?,?,?,'manual',?)",
                (uuid.uuid4().hex, task_id, user_id, current["due_at"], new_due_at, _iso(now)),
            )
            _execute(
                conn,
                "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
                "VALUES (?,?,1,?,NULL) ON CONFLICT(task_id) DO UPDATE SET "
                "user_id=excluded.user_id,enabled=1,next_at=excluded.next_at,last_sent_at=NULL",
                (task_id, user_id, new_due_at),
            )
        conn.commit()
        return updated.rowcount == 1


def get_repeatedly_rescheduled_tasks(user_id: int, min_count: int = 2, limit: int = 5):
    """List active tasks with repeated user-requested date changes."""
    if type(min_count) is not int or not 2 <= min_count <= 20:
        raise ValueError("Repeated reschedule threshold must be between 2 and 20")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Repeated reschedule result limit must be between 1 and 20")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT tasks.task_id,tasks.title,tasks.due_at,COUNT(events.event_id) AS change_count "
            "FROM action_tasks AS tasks JOIN task_schedule_events AS events "
            "ON events.task_id=tasks.task_id AND events.user_id=tasks.user_id "
            "WHERE tasks.user_id=? AND tasks.status='open' AND events.source='manual' "
            "GROUP BY tasks.task_id,tasks.title,tasks.due_at "
            "HAVING COUNT(events.event_id)>=? "
            "ORDER BY change_count DESC,tasks.due_at,tasks.task_id LIMIT ?",
            (user_id, min_count, limit),
        ).fetchall()


def get_task_schedule_history(user_id: int, task_id: str):
    """Return one owned task and its chronological schedule-change audit trail."""
    if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
        raise ValueError("Invalid task identifier")
    with get_db() as conn:
        task = _execute(
            conn,
            "SELECT task_id,title,status,due_at FROM action_tasks "
            "WHERE user_id=? AND task_id=?",
            (user_id, task_id),
        ).fetchone()
        if task is None:
            return None
        events = _execute(
            conn,
            "SELECT old_due_at,new_due_at,source,created_at FROM task_schedule_events "
            "WHERE user_id=? AND task_id=? ORDER BY created_at,event_id",
            (user_id, task_id),
        ).fetchall()
        return {"task": task, "events": events}


def get_plan_adherence(user_id: int, now: datetime | None = None) -> dict[str, int | float]:
    """Summarize active-plan execution against the currently scheduled due dates."""
    reference = now or utc_now()
    if reference.tzinfo is None:
        raise ValueError("Adherence reference time must be timezone-aware")
    with get_db() as conn:
        rows = _execute(
            conn,
            "SELECT due_at,status,completed_at FROM action_tasks "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        ).fetchall()

    completed_on_time = 0
    completed_late = 0
    open_overdue = 0
    open_upcoming = 0
    late_seconds = []
    for row in rows:
        try:
            due_at = datetime.fromisoformat(row["due_at"])
            if due_at.tzinfo is None:
                due_at = due_at.replace(tzinfo=timezone.utc)
            if row["status"] == "done":
                if not row["completed_at"]:
                    continue
                completed_at = datetime.fromisoformat(row["completed_at"])
                if completed_at.tzinfo is None:
                    completed_at = completed_at.replace(tzinfo=timezone.utc)
                delay = (completed_at - due_at).total_seconds()
                if delay > 0:
                    completed_late += 1
                    late_seconds.append(delay)
                else:
                    completed_on_time += 1
            elif due_at < reference:
                open_overdue += 1
            else:
                open_upcoming += 1
        except (TypeError, ValueError, OverflowError):
            continue

    average_late_days = (
        round(sum(late_seconds) / len(late_seconds) / 86400, 1)
        if late_seconds else 0.0
    )
    return {
        "completed_on_time": completed_on_time,
        "completed_late": completed_late,
        "open_overdue": open_overdue,
        "open_upcoming": open_upcoming,
        "average_late_days": average_late_days,
    }


def task_progress(user_id: int) -> tuple[int, int]:
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done "
            "FROM action_tasks WHERE user_id = ? AND status IN ('open','done')",
            (user_id,),
        ).fetchone()
    return int(row["done"] or 0), int(row["total"] or 0)


def get_plan_calendar(user_id: int):
    """Return the active plan's dated tasks; archived plans are intentionally excluded."""
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT task_id,title,due_at,status,completed_at,created_at,plan_id,supersedes_task_id "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done') "
            "ORDER BY due_at,created_at,task_id",
            (user_id,),
        ).fetchall()


def get_plan_history(user_id: int, limit: int = 5):
    """Summarize prior plan generations without discarding completed-task history."""
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Plan history limit must be between 1 and 20")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT tasks.plan_id,MIN(tasks.created_at) AS created_at,COUNT(*) AS total, "
            "SUM(CASE WHEN tasks.status='archived_done' THEN 1 ELSE 0 END) AS completed, "
            "MIN(tasks.due_at) AS first_due_at,MAX(tasks.due_at) AS last_due_at, "
            "revision.source AS next_revision_source,revision.created_at AS revised_at, "
            "revision.previous_open_count,revision.previous_done_count,revision.new_task_count, "
            "MAX(link.recorded_at) AS diagnostic_recorded_at, "
            "MAX(link.snapshot_id) AS diagnostic_snapshot_id, "
            "MAX(link.income_kopecks) AS diagnostic_income_kopecks, "
            "MAX(link.balance_kopecks) AS diagnostic_balance_kopecks, "
            "MAX(link.debt_ratio) AS diagnostic_debt_ratio, "
            "MAX(link.reserve_months) AS diagnostic_reserve_months, "
            "MAX(link.risk_level) AS diagnostic_risk_level "
            "FROM action_tasks AS tasks LEFT JOIN action_plan_revisions AS revision "
            "ON revision.previous_plan_id=tasks.plan_id "
            "LEFT JOIN plan_diagnostic_links AS link "
            "ON link.plan_id=tasks.plan_id AND link.user_id=tasks.user_id "
            "WHERE tasks.user_id=? AND tasks.status IN ('archived','archived_done') "
            "GROUP BY tasks.plan_id,revision.source,revision.created_at,"
            "revision.previous_open_count,revision.previous_done_count,revision.new_task_count "
            "ORDER BY created_at DESC,tasks.plan_id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()


def get_archived_open_tasks(user_id: int, limit: int = 30):
    """List unfinished archived tasks that have not already been carried forward."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Archived task limit must be between 1 and 100")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT archived.task_id,archived.plan_id,archived.title,archived.due_at,"
            "archived.created_at,archived.schedule_locked "
            "FROM action_tasks AS archived WHERE archived.user_id=? "
            "AND archived.status='archived' AND NOT EXISTS ("
            "SELECT 1 FROM action_tasks AS carried "
            "WHERE carried.supersedes_task_id=archived.task_id) "
            "ORDER BY archived.created_at DESC,archived.due_at,archived.task_id LIMIT ?",
            (user_id, limit),
        ).fetchall()


def carry_forward_archived_task(user_id: int, task_id: str, days_from_today: int):
    """Copy one user-confirmed unfinished archived task into the active plan."""
    if type(days_from_today) is not int or not 1 <= days_from_today <= 30:
        raise ValueError("Carried task due date must be between 1 and 30 days")
    if not isinstance(task_id, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", task_id):
        raise ValueError("Invalid archived task identifier")
    now = utc_now()
    now_iso = _iso(now)
    due_at = _iso(now + timedelta(days=days_from_today))
    new_task_id = uuid.uuid4().hex
    with get_db() as conn:
        archived = _execute(
            conn,
            "SELECT title FROM action_tasks WHERE user_id=? AND task_id=? "
            "AND status='archived'",
            (user_id, task_id),
        ).fetchone()
        if archived is None:
            conn.commit()
            return None
        active = _execute(
            conn,
            "SELECT plan_id FROM action_tasks WHERE user_id=? "
            "AND status IN ('open','done') ORDER BY created_at DESC,task_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if active is None:
            conn.commit()
            return None
        duplicate = _execute(
            conn,
            "SELECT 1 FROM action_tasks WHERE user_id=? AND plan_id=? "
            "AND status IN ('open','done') AND lower(trim(title))=lower(trim(?)) LIMIT 1",
            (user_id, active["plan_id"], archived["title"]),
        ).fetchone()
        if duplicate is not None:
            conn.commit()
            return None
        inserted = _execute(
            conn,
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at,completed_at,"
            "schedule_locked,plan_id,supersedes_task_id) "
            "VALUES (?,?,?,?,'open',?,NULL,1,?,?) "
            "ON CONFLICT DO NOTHING",
            (
                new_task_id, user_id, archived["title"], due_at, now_iso,
                active["plan_id"], task_id,
            ),
        )
        if inserted.rowcount != 1:
            conn.commit()
            return None
        _execute(
            conn,
            "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
            "VALUES (?,?,1,?,NULL)",
            (new_task_id, user_id, due_at),
        )
        conn.commit()
        return new_task_id


REMINDER_INTERVAL_OPTIONS = (24, 48, 72, 168)


def _next_daily_reminder_at(
    now: datetime, interval_hours: int, timezone_name: str, daily_time: str
) -> datetime:
    try:
        zone = ZoneInfo(timezone_name)
        target_time = time.fromisoformat(daily_time)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError("Invalid reminder timezone or local time") from exc
    local_now = now.astimezone(zone)
    candidate = datetime.combine(local_now.date(), target_time, tzinfo=zone)
    if candidate <= local_now:
        candidate = datetime.combine(
            local_now.date() + timedelta(days=interval_hours // 24),
            target_time,
            tzinfo=zone,
        )
    # ZoneInfo permits constructing a wall time inside a DST gap. Round-trip
    # through UTC to move such a nonexistent time to the first valid local time.
    normalized = candidate.astimezone(timezone.utc).astimezone(zone)
    if normalized.replace(tzinfo=None) != candidate.replace(tzinfo=None):
        candidate = normalized
    return candidate.astimezone(timezone.utc)


def get_reminder_settings(user_id: int) -> dict:
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT interval_hours,timezone_name,daily_time FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
    if row is None:
        return {"interval_hours": 24, "timezone_name": "UTC", "daily_time": "09:00"}
    return {
        "interval_hours": int(row["interval_hours"]),
        "timezone_name": row["timezone_name"],
        "daily_time": row["daily_time"],
    }


def get_reminder_settings_uow(user_id: int) -> dict:
    """Read reminder preferences through the current-consent USER_DATA UoW."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        settings = uow.reminder_settings.get_settings(
            user_id=user_id, privacy_version=PRIVACY_NOTICE_VERSION
        )
        if settings is None:
            raise PermissionError("current privacy consent is required for reminder settings")
        return {
            "interval_hours": settings.interval_hours,
            "timezone_name": settings.timezone_name,
            "daily_time": settings.daily_time,
            "enabled": settings.enabled,
        }


def update_reminder_settings_uow(
    user_id: int, *, enabled: bool | None = None,
    interval_hours: int | None = None, timezone_name: str | None = None,
    daily_time: str | None = None,
) -> dict | None:
    """Atomically update reminder preferences under consent and entitlement fences."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        settings = uow.reminder_settings.update_settings(
            user_id=user_id,
            privacy_version=PRIVACY_NOTICE_VERSION,
            now=utc_now(),
            enabled=enabled,
            interval_hours=interval_hours,
            timezone_name=timezone_name,
            daily_time=daily_time,
        )
        if settings is None:
            return None
        return {
            "interval_hours": settings.interval_hours,
            "timezone_name": settings.timezone_name,
            "daily_time": settings.daily_time,
            "enabled": settings.enabled,
        }


def get_reminder_interval_hours(user_id: int) -> int:
    return get_reminder_settings(user_id)["interval_hours"]


def _upsert_reminder_settings(conn, user_id: int, *, interval_hours: int, timezone_name: str, daily_time: str, now: datetime, enabled: int, next_at: datetime | str) -> None:
    _execute(
        conn,
        "INSERT INTO user_reminders (user_id,enabled,next_at,updated_at,interval_hours,timezone_name,daily_time) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
        "interval_hours=excluded.interval_hours,timezone_name=excluded.timezone_name,"
        "daily_time=excluded.daily_time,next_at=CASE WHEN user_reminders.enabled=1 "
        "THEN excluded.next_at ELSE user_reminders.next_at END,updated_at=excluded.updated_at",
        (user_id, enabled, _iso(next_at) if isinstance(next_at, datetime) else next_at,
         _iso(now), interval_hours, timezone_name, daily_time),
    )


def set_reminder_interval_hours(user_id: int, interval_hours: int) -> bool:
    if type(interval_hours) is not int or interval_hours not in REMINDER_INTERVAL_OPTIONS:
        raise ValueError("Reminder interval must be 24, 48, 72 or 168 hours")
    now = utc_now()
    with get_db() as conn:
        current = _execute(
            conn, "SELECT enabled,timezone_name,daily_time FROM user_reminders WHERE user_id=?", (user_id,)
        ).fetchone()
        enabled = int(current["enabled"]) if current is not None else 0
        timezone_name = current["timezone_name"] if current is not None else "UTC"
        daily_time = current["daily_time"] if current is not None else "09:00"
        next_at = _next_daily_reminder_at(now, interval_hours, timezone_name, daily_time) if enabled else _iso(now + timedelta(hours=interval_hours))
        _upsert_reminder_settings(conn,user_id,interval_hours=interval_hours,timezone_name=timezone_name,daily_time=daily_time,now=now,enabled=enabled,next_at=next_at)
        sent = _execute(
            conn,
            "SELECT tr.task_id,tr.last_sent_at FROM task_reminders tr "
            "JOIN action_tasks at ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
            "WHERE tr.user_id=? AND tr.enabled=1 AND tr.last_sent_at IS NOT NULL AND at.status='open'",
            (user_id,),
        ).fetchall()
        for reminder in sent:
            last_sent = datetime.fromisoformat(reminder["last_sent_at"])
            if last_sent.tzinfo is None:
                last_sent = last_sent.replace(tzinfo=timezone.utc)
            _execute(
                conn,
                "UPDATE task_reminders SET next_at=? WHERE task_id=? AND user_id=? AND enabled=1",
                (_iso(last_sent + timedelta(hours=interval_hours)), reminder["task_id"], user_id),
            )
        conn.commit()
    return True


def set_reminder_timezone(user_id: int, timezone_name: str) -> bool:
    if not isinstance(timezone_name, str) or not timezone_name.strip():
        raise ValueError("Reminder timezone is required")
    timezone_name = timezone_name.strip()
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Unknown IANA timezone") from exc
    now = utc_now()
    with get_db() as conn:
        current = _execute(
            conn, "SELECT enabled,interval_hours,daily_time FROM user_reminders WHERE user_id=?", (user_id,)
        ).fetchone()
        enabled = int(current["enabled"]) if current is not None else 0
        interval_hours = int(current["interval_hours"]) if current is not None else 24
        daily_time = current["daily_time"] if current is not None else "09:00"
        next_at = _next_daily_reminder_at(now,interval_hours,timezone_name,daily_time) if enabled else _iso(now + timedelta(hours=interval_hours))
        _upsert_reminder_settings(conn,user_id,interval_hours=interval_hours,timezone_name=timezone_name,daily_time=daily_time,now=now,enabled=enabled,next_at=next_at)
        conn.commit()
    return True


def set_reminder_daily_time(user_id: int, daily_time: str) -> bool:
    try:
        parsed_time = time.fromisoformat(daily_time)
    except (TypeError, ValueError) as exc:
        raise ValueError("Reminder time must use HH:MM") from exc
    if parsed_time.second or parsed_time.microsecond or parsed_time.tzinfo is not None:
        raise ValueError("Reminder time must use HH:MM without a timezone offset")
    daily_time = parsed_time.strftime("%H:%M")
    now = utc_now()
    with get_db() as conn:
        current = _execute(
            conn, "SELECT enabled,interval_hours,timezone_name FROM user_reminders WHERE user_id=?", (user_id,)
        ).fetchone()
        enabled = int(current["enabled"]) if current is not None else 0
        interval_hours = int(current["interval_hours"]) if current is not None else 24
        timezone_name = current["timezone_name"] if current is not None else "UTC"
        next_at = _next_daily_reminder_at(now,interval_hours,timezone_name,daily_time) if enabled else _iso(now + timedelta(hours=interval_hours))
        _upsert_reminder_settings(conn,user_id,interval_hours=interval_hours,timezone_name=timezone_name,daily_time=daily_time,now=now,enabled=enabled,next_at=next_at)
        conn.commit()
    return True


def set_reminders(user_id: int, enabled: bool) -> None:
    now = utc_now()
    with get_db() as conn:
        current = _execute(
            conn, "SELECT interval_hours,timezone_name,daily_time FROM user_reminders WHERE user_id=?", (user_id,)
        ).fetchone()
        interval_hours = int(current["interval_hours"]) if current is not None else 24
        timezone_name = current["timezone_name"] if current is not None else "UTC"
        daily_time = current["daily_time"] if current is not None else "09:00"
        next_at = _next_daily_reminder_at(now,interval_hours,timezone_name,daily_time) if enabled else _iso(now + timedelta(hours=interval_hours))
        _execute(
            conn,
            "INSERT INTO user_reminders (user_id,enabled,next_at,updated_at,interval_hours,timezone_name,daily_time) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "enabled=excluded.enabled,next_at=excluded.next_at,updated_at=excluded.updated_at",
            (user_id, 1 if enabled else 0, _iso(next_at) if isinstance(next_at, datetime) else next_at, _iso(now), interval_hours, timezone_name, daily_time),
        )
        conn.commit()


def get_due_reminders(limit: int = 100):
    now = _iso(utc_now())
    with get_db() as conn:
        rows = _execute(
            conn,
            "SELECT user_id FROM user_reminders WHERE enabled=1 AND next_at<=? "
            "ORDER BY next_at LIMIT ?",
            (now, limit),
        ).fetchall()
    return [int(row["user_id"]) for row in rows]


def is_reminder_due(user_id: int) -> bool:
    """Re-check reminder eligibility immediately before delivery."""
    now = _iso(utc_now())
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT user_id FROM user_reminders "
            "WHERE user_id=? AND enabled=1 AND next_at<=?",
            (user_id, now),
        ).fetchone()
    return row is not None


def advance_reminder(user_id: int) -> None:
    now = utc_now()
    with get_db() as conn:
        row = _execute(
            conn, "SELECT interval_hours,timezone_name,daily_time FROM user_reminders WHERE user_id=? AND enabled=1", (user_id,)
        ).fetchone()
        if row is None:
            return
        interval_hours = int(row["interval_hours"])
        next_at = _next_daily_reminder_at(now,interval_hours,row["timezone_name"],row["daily_time"])
        _execute(
            conn,
            "UPDATE user_reminders SET next_at=?,updated_at=? "
            "WHERE user_id=? AND enabled=1",
            (_iso(next_at), _iso(now), user_id),
        )
        conn.commit()


def get_due_task_reminders(limit: int = 100):
    """List due open-task reminders only for users who enabled reminders."""
    now = _iso(utc_now())
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT tr.task_id,tr.user_id,at.title,at.due_at "
            "FROM task_reminders tr "
            "JOIN action_tasks at ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
            "JOIN user_reminders ur ON ur.user_id=tr.user_id "
            "WHERE tr.enabled=1 AND ur.enabled=1 AND at.status='open' AND tr.next_at<=? "
            "ORDER BY tr.next_at,tr.user_id LIMIT ?",
            (now, limit),
        ).fetchall()


def is_task_reminder_due(user_id: int, task_id: str) -> bool:
    """Re-check eligibility immediately before delivering one task reminder."""
    now = _iso(utc_now())
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT tr.task_id FROM task_reminders tr "
            "JOIN action_tasks at ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
            "JOIN user_reminders ur ON ur.user_id=tr.user_id "
            "WHERE tr.user_id=? AND tr.task_id=? AND tr.enabled=1 AND ur.enabled=1 "
            "AND at.status='open' AND tr.next_at<=?",
            (user_id, task_id, now),
        ).fetchone()
    return row is not None


def advance_task_reminder(user_id: int, task_id: str) -> None:
    """Schedule the next reminder using the user's configured interval while the task remains open."""
    now = utc_now()
    with get_db() as conn:
        settings = _execute(
            conn, "SELECT interval_hours FROM user_reminders WHERE user_id=? AND enabled=1", (user_id,)
        ).fetchone()
        if settings is None:
            return
        interval_hours = int(settings["interval_hours"])
        _execute(
            conn,
            "UPDATE task_reminders SET next_at=?,last_sent_at=? "
            "WHERE user_id=? AND task_id=? AND enabled=1 "
            "AND EXISTS (SELECT 1 FROM action_tasks at WHERE at.task_id=task_reminders.task_id "
            "AND at.user_id=task_reminders.user_id AND at.status='open')",
            (_iso(now + timedelta(hours=interval_hours)), _iso(now), user_id, task_id),
        )
        conn.commit()


def set_ai_consent(user_id: int) -> None:
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO ai_consents (user_id,consented_at) VALUES (?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET consented_at=excluded.consented_at",
            (user_id, _iso(utc_now())),
        )
        conn.commit()


def has_ai_consent(user_id: int) -> bool:
    with get_db() as conn:
        return _execute(
            conn, "SELECT user_id FROM ai_consents WHERE user_id=?", (user_id,)
        ).fetchone() is not None


def revoke_ai_consent(user_id: int) -> None:
    with get_db() as conn:
        _execute(conn, "DELETE FROM ai_consents WHERE user_id=?", (user_id,))
        conn.commit()


def can_spend_ai_budget(reserve_kopecks: int) -> bool:
    """Check a monthly ruble ceiling against recorded costs plus this reservation."""
    if type(reserve_kopecks) is not int or reserve_kopecks <= 0:
        return False
    try:
        budget = Decimal(os.getenv("AI_MONTHLY_BUDGET_RUB", "0").strip())
        if not budget.is_finite() or budget <= 0:
            return False
        budget_kopecks = int((budget * 100).to_integral_value(rounding=ROUND_FLOOR))
    except (InvalidOperation, ValueError):
        return False
    period = utc_now().strftime("%Y-%m")
    with get_db() as conn:
        row = _execute(conn,
            "SELECT COALESCE(SUM(cost_kopecks),0) AS total FROM ai_usage WHERE period=?",
            (period,)).fetchone()
    return int(row["total"] or 0) + reserve_kopecks <= budget_kopecks


def record_ai_cost(user_id: int, input_tokens: int, output_tokens: int, cost_kopecks: int) -> None:
    period = utc_now().strftime("%Y-%m")
    with get_db() as conn:
        _execute(conn,
            "UPDATE ai_usage SET input_tokens=input_tokens+?, "
            "output_tokens=output_tokens+?, cost_kopecks=cost_kopecks+? "
            "WHERE user_id=? AND period=?",
            (max(0,int(input_tokens)),max(0,int(output_tokens)),
             max(0,int(cost_kopecks)),user_id,period))
        conn.commit()


def begin_ai_request(
    user_id: int, user_limit: int, reserve_kopecks: int, period: str | None = None
) -> str | None:
    """Reserve quota and create a durable per-request record atomically."""
    if type(reserve_kopecks) is not int or reserve_kopecks <= 0:
        return None
    try:
        global_limit = int(os.getenv("AI_MONTHLY_GLOBAL_LIMIT", "0"))
        budget = Decimal(os.getenv("AI_MONTHLY_BUDGET_RUB", "0").strip())
        if not budget.is_finite() or budget <= 0:
            return None
        budget_kopecks = int((budget * 100).to_integral_value(rounding=ROUND_FLOOR))
    except (InvalidOperation, ValueError):
        return None
    if global_limit <= 0 or user_limit <= 0:
        return None
    period = period or utc_now().strftime("%Y-%m")
    request_id = uuid.uuid4().hex
    with get_db() as conn:
        if _backend() == "postgres":
            _execute(
                conn,
                "SELECT pg_advisory_xact_lock(hashtext(?)::bigint)",
                (f"antibednost-ai-reservations:{period}",),
            )
        else:
            conn.execute("BEGIN IMMEDIATE")
        totals = _execute(
            conn,
            "SELECT COALESCE(SUM(request_count),0) AS requests, "
            "COALESCE(SUM(cost_kopecks),0) AS cost FROM ai_usage WHERE period=?",
            (period,),
        ).fetchone()
        user_row = _execute(
            conn,
            "SELECT request_count FROM ai_usage WHERE user_id=? AND period=?",
            (user_id, period),
        ).fetchone()
        if int(totals["requests"] or 0) >= global_limit:
            return None
        if int(totals["cost"] or 0) + reserve_kopecks > budget_kopecks:
            return None
        if user_row is not None and int(user_row["request_count"]) >= user_limit:
            return None
        _execute(
            conn,
            "INSERT INTO ai_usage (user_id,period,request_count,cost_kopecks) "
            "VALUES (?,?,1,?) ON CONFLICT(user_id,period) DO UPDATE SET "
            "request_count=ai_usage.request_count+1, "
            "cost_kopecks=ai_usage.cost_kopecks+excluded.cost_kopecks",
            (user_id, period, reserve_kopecks),
        )
        _execute(
            conn,
            "INSERT INTO ai_requests "
            "(request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES (?,?,?,?,'reserved',?)",
            (request_id, user_id, period, reserve_kopecks, _iso(utc_now())),
        )
        conn.commit()
    return request_id


def _finish_ai_request(
    request_id: str, *, status: str, input_tokens: int = 0,
    output_tokens: int = 0, actual_cost_kopecks: int = 0
) -> bool:
    """Idempotently settle or release one durable reservation."""
    if status not in {"settled", "failed"}:
        raise ValueError("Invalid AI request terminal status")
    if any(type(value) is not int or value < 0 for value in (
        input_tokens, output_tokens, actual_cost_kopecks
    )):
        raise ValueError("AI usage values must be non-negative integers")
    with get_db() as conn:
        if _backend() == "postgres":
            row = _execute(
                conn,
                "SELECT user_id,period,reserve_kopecks,status FROM ai_requests "
                "WHERE request_id=? FOR UPDATE",
                (request_id,),
            ).fetchone()
        else:
            conn.execute("BEGIN IMMEDIATE")
            row = _execute(
                conn,
                "SELECT user_id,period,reserve_kopecks,status FROM ai_requests "
                "WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if row is None or row["status"] != "reserved":
            return False
        reserve = int(row["reserve_kopecks"])
        actual = actual_cost_kopecks if status == "settled" else 0
        usage_updated = _execute(
            conn,
            "UPDATE ai_usage SET input_tokens=input_tokens+?, "
            "output_tokens=output_tokens+?, cost_kopecks=cost_kopecks-?+? "
            "WHERE user_id=? AND period=? AND cost_kopecks>=?",
            (
                input_tokens if status == "settled" else 0,
                output_tokens if status == "settled" else 0,
                reserve, actual, row["user_id"], row["period"], reserve,
            ),
        )
        # Never close the request ledger unless its exact reservation was
        # present and atomically removed from the matching monthly aggregate.
        # Returning before commit rolls back the transaction in both backends.
        if usage_updated.rowcount != 1:
            return False
        request_updated = _execute(
            conn,
            "UPDATE ai_requests SET status=?,settled_at=?,input_tokens=?,"
            "output_tokens=?,actual_cost_kopecks=? "
            "WHERE request_id=? AND status='reserved'",
            (
                status, _iso(utc_now()),
                input_tokens if status == "settled" else 0,
                output_tokens if status == "settled" else 0,
                actual, request_id,
            ),
        )
        if request_updated.rowcount != 1:
            return False
        conn.commit()
        return True


def settle_ai_request_by_id(
    request_id: str, input_tokens: int, output_tokens: int, actual_cost_kopecks: int
) -> bool:
    return _finish_ai_request(
        request_id, status="settled", input_tokens=input_tokens,
        output_tokens=output_tokens, actual_cost_kopecks=actual_cost_kopecks,
    )


def fail_ai_request_by_id(request_id: str) -> bool:
    """Release a reservation only after a provider failure is known."""
    return _finish_ai_request(request_id, status="failed")



def get_operational_queue_summary():
    """Return read-only counts and oldest timestamps for operational review queues."""
    queue_specs = (
        ("payment_events", "telegram_payment_events", "status IN ('received','needs_review')", "received_at"),
        ("payment_reviews", "confirmed_payment_reviews", "status='needs_review'", "created_at"),
        ("refunds_pending", "payments", "status='refund_pending'", "created_at"),
        ("payment_recovery", "payment_recovery_confirmations", "status IN ('pending','processing')", "created_at"),
        ("subscription_cancellation", "subscription_cancel_confirmations", "status IN ('pending','processing')", "created_at"),
        ("ai_requests", "ai_requests", "status='reserved'", "created_at"),
        ("ai_reconciliation", "ai_request_reconciliation_confirmations", "status IN ('pending','processing')", "created_at"),
        ("subscription_chains_review", "telegram_subscription_chains", "state='review_required'", "updated_at"),
        ("payment_intents", "payment_intents", "status IN ('pending','checkout')", "created_at"),
        ("expired_payment_intents", "payment_intents", "status='expired'", "created_at"),
    )
    summary = []
    with get_db() as conn:
        for queue_name, table_name, condition, timestamp_column in queue_specs:
            row = _execute(
                conn,
                f"SELECT COUNT(*) AS item_count, MIN({timestamp_column}) AS oldest_at "
                f"FROM {table_name} WHERE {condition}",
            ).fetchone()
            summary.append({
                "queue": queue_name,
                "count": int(row["item_count"] or 0),
                "oldest_at": row["oldest_at"],
            })
    return summary

def list_unresolved_external_operations(limit: int = 50):
    """Read-only, bounded operator view; never returns user IDs or provider payloads."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("External operation result limit must be between 1 and 100")
    with get_db() as conn:
        count_row = _execute(
            conn,
            "SELECT COUNT(*) AS item_count FROM external_operations "
            "WHERE status IN ('unknown','needs_review')",
        ).fetchone()
        rows = _execute(
            conn,
            "SELECT operation_id,domain,operation_type,provider,status,created_at,updated_at "
            "FROM external_operations "
            "WHERE status IN ('unknown','needs_review') "
            "ORDER BY updated_at ASC,operation_id ASC LIMIT ?",
            (limit,),
        ).fetchall()
    return {
        "count": int(count_row["item_count"] or 0),
        "items": tuple(dict(row) for row in rows),
        "limit": limit,
    }


def list_pending_ai_requests(limit: int = 100):
    """Return reserved requests for operator reconciliation; never auto-release them."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Pending AI request limit must be between 1 and 1000")
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT request_id,user_id,period,reserve_kopecks,created_at "
            "FROM ai_requests WHERE status='reserved' ORDER BY created_at LIMIT ?",
            (limit,),
        ).fetchall()


def prepare_ai_request_reconciliation(request_id: str, admin_id: int):
    """Prepare a fresh two-step admin review for one still-reserved AI request."""
    if not request_id or type(admin_id) is not int:
        raise ValueError("Invalid AI request reconciliation identity")
    stale_cutoff = _iso(utc_now() - timedelta(minutes=10))
    with get_db() as conn:
        if _backend() == "postgres":
            request = _execute(
                conn,
                "SELECT request_id,user_id,period,reserve_kopecks,status,created_at "
                "FROM ai_requests WHERE request_id=? FOR UPDATE",
                (request_id,),
            ).fetchone()
        else:
            conn.execute("BEGIN IMMEDIATE")
            request = _execute(
                conn,
                "SELECT request_id,user_id,period,reserve_kopecks,status,created_at "
                "FROM ai_requests WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if request is None or request["status"] != "reserved":
            return None
        existing = _execute(
            conn,
            "SELECT status,created_at FROM ai_request_reconciliation_confirmations "
            "WHERE request_id=?",
            (request_id,),
        ).fetchone()
        if existing is not None and (
            existing["status"] == "completed"
            or (existing["status"] == "processing" and existing["created_at"] >= stale_cutoff)
        ):
            return None
        prepared = _execute(
            conn,
            "INSERT INTO ai_request_reconciliation_confirmations "
            "(request_id,admin_id,created_at,status,outcome,input_tokens,output_tokens,actual_cost_kopecks) "
            "VALUES (?,?,?,'pending',NULL,NULL,NULL,NULL) "
            "ON CONFLICT(request_id) DO UPDATE SET admin_id=excluded.admin_id,"
            "created_at=excluded.created_at,status='pending',outcome=NULL,input_tokens=NULL,"
            "output_tokens=NULL,actual_cost_kopecks=NULL "
            "WHERE ai_request_reconciliation_confirmations.status!='completed' "
            "AND (ai_request_reconciliation_confirmations.status!='processing' "
            "OR ai_request_reconciliation_confirmations.created_at<?)",
            (request_id, admin_id, _iso(utc_now()), stale_cutoff),
        )
        conn.commit()
        if prepared.rowcount != 1:
            return None
        return request


def claim_ai_request_reconciliation(
    request_id: str, admin_id: int, outcome: str,
    input_tokens: int = 0, output_tokens: int = 0, actual_cost_kopecks: int = 0,
) -> bool:
    if (
        not request_id or type(admin_id) is not int
        or outcome not in {"settled", "failed"}
        or any(type(value) is not int or value < 0 for value in (
            input_tokens, output_tokens, actual_cost_kopecks
        ))
    ):
        return False
    if outcome == "failed" and any((input_tokens, output_tokens, actual_cost_kopecks)):
        return False
    cutoff = _iso(utc_now() - timedelta(minutes=10))
    with get_db() as conn:
        claimed = _execute(
            conn,
            "UPDATE ai_request_reconciliation_confirmations SET status='processing',"
            "outcome=?,input_tokens=?,output_tokens=?,actual_cost_kopecks=?,created_at=? "
            "WHERE request_id=? AND admin_id=? AND status='pending' AND created_at>=?",
            (
                outcome, input_tokens, output_tokens, actual_cost_kopecks,
                _iso(utc_now()), request_id, admin_id, cutoff,
            ),
        )
        conn.commit()
        return claimed.rowcount == 1


def reconcile_ai_request(
    request_id: str, admin_id: int, outcome: str,
    input_tokens: int = 0, output_tokens: int = 0, actual_cost_kopecks: int = 0,
) -> bool:
    """Atomically apply one confirmed provider outcome to the exact reserved request."""
    if (
        not request_id or type(admin_id) is not int
        or outcome not in {"settled", "failed"}
        or any(type(value) is not int or value < 0 for value in (
            input_tokens, output_tokens, actual_cost_kopecks
        ))
    ):
        raise ValueError("Invalid AI request reconciliation values")
    if outcome == "failed" and any((input_tokens, output_tokens, actual_cost_kopecks)):
        raise ValueError("A confirmed unbilled failure cannot contain usage or cost")
    with get_db() as conn:
        if _backend() == "postgres":
            request = _execute(
                conn,
                "SELECT user_id,period,reserve_kopecks,status FROM ai_requests "
                "WHERE request_id=? FOR UPDATE",
                (request_id,),
            ).fetchone()
            confirmation = _execute(
                conn,
                "SELECT admin_id,status,outcome,input_tokens,output_tokens,actual_cost_kopecks "
                "FROM ai_request_reconciliation_confirmations WHERE request_id=? FOR UPDATE",
                (request_id,),
            ).fetchone()
        else:
            conn.execute("BEGIN IMMEDIATE")
            confirmation = _execute(
                conn,
                "SELECT admin_id,status,outcome,input_tokens,output_tokens,actual_cost_kopecks "
                "FROM ai_request_reconciliation_confirmations WHERE request_id=?",
                (request_id,),
            ).fetchone()
            request = _execute(
                conn,
                "SELECT user_id,period,reserve_kopecks,status FROM ai_requests WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if (
            confirmation is None or confirmation["admin_id"] != admin_id
            or confirmation["status"] != "processing"
            or confirmation["outcome"] != outcome
            or confirmation["input_tokens"] != input_tokens
            or confirmation["output_tokens"] != output_tokens
            or confirmation["actual_cost_kopecks"] != actual_cost_kopecks
            or request is None or request["status"] != "reserved"
        ):
            return False
        reserve = int(request["reserve_kopecks"])
        usage = _execute(
            conn,
            "SELECT cost_kopecks FROM ai_usage WHERE user_id=? AND period=?"
            + (" FOR UPDATE" if _backend() == "postgres" else ""),
            (request["user_id"], request["period"]),
        ).fetchone()
        if usage is None or int(usage["cost_kopecks"]) < reserve:
            return False
        actual = actual_cost_kopecks if outcome == "settled" else 0
        tokens_in = input_tokens if outcome == "settled" else 0
        tokens_out = output_tokens if outcome == "settled" else 0
        updated_usage = _execute(
            conn,
            "UPDATE ai_usage SET input_tokens=input_tokens+?,output_tokens=output_tokens+?,"
            "cost_kopecks=cost_kopecks-?+? WHERE user_id=? AND period=? AND cost_kopecks>=?",
            (tokens_in, tokens_out, reserve, actual, request["user_id"],
             request["period"], reserve),
        )
        if updated_usage.rowcount != 1:
            return False
        updated_request = _execute(
            conn,
            "UPDATE ai_requests SET status=?,settled_at=?,input_tokens=?,output_tokens=?,"
            "actual_cost_kopecks=? WHERE request_id=? AND status='reserved'",
            (outcome, _iso(utc_now()), tokens_in, tokens_out, actual, request_id),
        )
        if updated_request.rowcount != 1:
            return False
        completed = _execute(
            conn,
            "UPDATE ai_request_reconciliation_confirmations SET status='completed' "
            "WHERE request_id=? AND admin_id=? AND status='processing'",
            (request_id, admin_id),
        )
        if completed.rowcount != 1:
            return False
        conn.commit()
        return True


def reserve_ai_request(user_id: int, user_limit: int, reserve_kopecks: int, period: str | None = None) -> bool:
    """Atomically reserve request quota and estimated cost before calling the API."""
    if type(reserve_kopecks) is not int or reserve_kopecks <= 0:
        return False
    try:
        global_limit = int(os.getenv("AI_MONTHLY_GLOBAL_LIMIT", "0"))
        budget = Decimal(os.getenv("AI_MONTHLY_BUDGET_RUB", "0").strip())
        if not budget.is_finite() or budget <= 0:
            return False
        budget_kopecks = int((budget * 100).to_integral_value(rounding=ROUND_FLOOR))
    except (InvalidOperation, ValueError):
        return False
    if global_limit <= 0 or user_limit <= 0:
        return False
    period = period or utc_now().strftime("%Y-%m")
    with get_db() as conn:
        # Serialize all reservations for this month. SQLite's write reservation
        # and PostgreSQL's transaction-scoped advisory lock prevent concurrent
        # callers from passing the same global quota/budget check.
        if _backend() == "postgres":
            _execute(
                conn,
                "SELECT pg_advisory_xact_lock(hashtext(?)::bigint)",
                (f"antibednost-ai-reservations:{period}",),
            )
        else:
            conn.execute("BEGIN IMMEDIATE")
        totals = _execute(conn,
            "SELECT COALESCE(SUM(request_count),0) AS requests, "
            "COALESCE(SUM(cost_kopecks),0) AS cost FROM ai_usage WHERE period=?",
            (period,)).fetchone()
        user_row = _execute(conn,
            "SELECT request_count FROM ai_usage WHERE user_id=? AND period=?",
            (user_id,period)).fetchone()
        if int(totals["requests"] or 0) >= global_limit:
            return False
        if int(totals["cost"] or 0) + reserve_kopecks > budget_kopecks:
            return False
        if user_row is not None and int(user_row["request_count"]) >= user_limit:
            return False
        _execute(conn,
            "INSERT INTO ai_usage (user_id,period,request_count,cost_kopecks) "
            "VALUES (?,?,1,?) ON CONFLICT(user_id,period) DO UPDATE SET "
            "request_count=ai_usage.request_count+1, "
            "cost_kopecks=ai_usage.cost_kopecks+excluded.cost_kopecks",
            (user_id,period,reserve_kopecks))
        conn.commit()
        return True


def settle_ai_request(
    user_id: int, reserve_kopecks: int, input_tokens: int,
    output_tokens: int, actual_cost_kopecks: int, period: str | None = None
) -> None:
    """Replace a pre-call reservation with provider-reported actual cost."""
    period = period or utc_now().strftime("%Y-%m")
    with get_db() as conn:
        _execute(conn,
            "UPDATE ai_usage SET input_tokens=input_tokens+?, "
            "output_tokens=output_tokens+?, cost_kopecks="
            "CASE WHEN cost_kopecks>=? THEN cost_kopecks-? ELSE 0 END + ? "
            "WHERE user_id=? AND period=?",
            (max(0,int(input_tokens)),max(0,int(output_tokens)),
             reserve_kopecks,reserve_kopecks,max(0,int(actual_cost_kopecks)),
             user_id,period))
        conn.commit()


def consume_ai_quota(user_id: int, limit: int) -> bool:
    period = utc_now().strftime("%Y-%m")
    try:
        global_limit = int(os.getenv("AI_MONTHLY_GLOBAL_LIMIT", "0"))
    except ValueError:
        global_limit = 0
    if global_limit <= 0:
        return False
    with get_db() as conn:
        global_row = _execute(conn,
            "SELECT COALESCE(SUM(request_count),0) AS total FROM ai_usage WHERE period=?",
            (period,)).fetchone()
        if int(global_row["total"] or 0) >= global_limit:
            return False
        row = _execute(conn,
            "SELECT request_count FROM ai_usage WHERE user_id=? AND period=?",
            (user_id,period)).fetchone()
        count = int(row["request_count"]) if row else 0
        if count >= limit:
            return False
        _execute(conn,
            "INSERT INTO ai_usage (user_id,period,request_count) VALUES (?,?,1) "
            "ON CONFLICT(user_id,period) DO UPDATE SET request_count=ai_usage.request_count+1",
            (user_id,period))
        conn.commit()
        return True

def accept_terms(user_id: int, version: str = "2026-12-21") -> None:
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO terms_acceptances (user_id,accepted_at,version) VALUES (?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET accepted_at=excluded.accepted_at,"
            "version=excluded.version",
            (user_id, _iso(utc_now()), version),
        )
        conn.commit()


def has_accepted_terms(user_id: int, version: str = "2026-12-21") -> bool:
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT user_id FROM terms_acceptances WHERE user_id=? AND version=?",
            (user_id, version),
        ).fetchone()
    return row is not None


PRIVACY_NOTICE_VERSION = "2026-12-23-plan-history-carryover-v6"



def save_expense_breakdown(user_id: int, items: list[dict]) -> None:
    """Replace the user's completed expense breakdown; expire it after 30 days."""
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("Invalid user id")
    if not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise ValueError("Expense breakdown must contain 1 to 12 items")
    normalized = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid expense item")
        category = item.get("category")
        amount = item.get("amount_kopecks")
        if not isinstance(category, str) or not 1 <= len(category.strip()) <= 40:
            raise ValueError("Invalid expense category")
        if type(amount) is not int or amount < 0 or amount > MAX_MONEY_KOPECKS:
            raise ValueError("Invalid expense amount")
        key = category.strip().casefold()
        if key in seen:
            raise ValueError("Duplicate expense category")
        seen.add(key)
        normalized.append({"category": category.strip(), "amount_kopecks": amount})
    now = utc_now()
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO expense_breakdowns (user_id,data_json,updated_at,expires_at) "
            "VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "data_json=excluded.data_json,updated_at=excluded.updated_at,"
            "expires_at=excluded.expires_at",
            (user_id, json.dumps(normalized, ensure_ascii=False), _iso(now),
             _iso(now + timedelta(days=30))),
        )
        conn.commit()


def get_expense_breakdown(user_id: int):
    """Return a non-expired completed breakdown; lazily erase expired records."""
    now = _iso(utc_now())
    with get_db() as conn:
        _execute(
            conn,
            "DELETE FROM expense_breakdowns WHERE user_id=? AND expires_at<=?",
            (user_id, now),
        )
        row = _execute(
            conn,
            "SELECT data_json,updated_at,expires_at FROM expense_breakdowns "
            "WHERE user_id=? AND expires_at>?",
            (user_id, now),
        ).fetchone()
        conn.commit()
    if row is None:
        return None
    try:
        items = json.loads(row["data_json"])
    except (TypeError, ValueError):
        raise StorageError("Saved expense breakdown is invalid")
    if not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise StorageError("Saved expense breakdown has an invalid shape")
    return {"items": items, "updated_at": row["updated_at"], "expires_at": row["expires_at"]}


def save_expense_breakdown_uow(user_id: int, items: list[dict]) -> bool | None:
    """Persist a completed expense breakdown under current consent and paid entitlement."""
    normalized_items = tuple(
        (item.get("category"), item.get("amount_kopecks"))
        if isinstance(item, dict) else item
        for item in items
    ) if isinstance(items, list) else items
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        return uow.expense_breakdowns.save_breakdown(
            user_id=user_id,
            items=normalized_items,
            privacy_version=PRIVACY_NOTICE_VERSION,
            now=utc_now(),
        )


def get_expense_breakdown_uow(user_id: int):
    """Read a saved expense breakdown only under the current privacy acceptance."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        acceptance = uow.privacy_consent.get_privacy_acceptance(user_id=user_id)
        if (
            fence.dispatch_blocked
            or acceptance is None
            or acceptance.version != PRIVACY_NOTICE_VERSION
        ):
            raise PermissionError("current privacy consent is required for expense breakdown access")
        record = uow.expense_breakdowns.get_breakdown(
            user_id=user_id,
            privacy_version=PRIVACY_NOTICE_VERSION,
            now=utc_now(),
        )
        if record is None:
            return None
        return {
            "items": [
                {"category": category, "amount_kopecks": amount}
                for category, amount in record.items
            ],
            "updated_at": record.updated_at.isoformat(),
            "expires_at": record.expires_at.isoformat(),
        }


def delete_expense_breakdown_uow(user_id: int) -> bool:
    """Delete the saved expense report even after consent revoke or plan expiry."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        return uow.expense_breakdowns.delete_breakdown(user_id=user_id)


def cleanup_expired_expense_breakdowns() -> int:
    """Physically remove every completed expense record past its 30-day expiry."""
    now = _iso(utc_now())
    with get_db() as conn:
        result = _execute(conn, "DELETE FROM expense_breakdowns WHERE expires_at<=?", (now,))
        conn.commit()
        return result.rowcount


def delete_expense_breakdown(user_id: int) -> bool:
    with get_db() as conn:
        result = _execute(conn, "DELETE FROM expense_breakdowns WHERE user_id=?", (user_id,))
        conn.commit()
        return result.rowcount > 0


def accept_privacy_consent(user_id: int, version: str = PRIVACY_NOTICE_VERSION) -> None:
    """Persist explicit consent and restore dispatch through the shared lifecycle UoW."""
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.lifecycle.accept_privacy_consent_for_user(
            user_id=user_id,
            version=version,
            now=utc_now(),
        )

def has_privacy_consent(user_id: int, version: str = PRIVACY_NOTICE_VERSION) -> bool:
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT user_id FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, version),
        ).fetchone()
    return row is not None


def revoke_privacy_consent(user_id: int) -> None:
    """Revoke consent through the shared fence-first user-data transaction.

    Payment ledger and subscription records are retained; subscription cancellation
    remains a separate action. Telegram chat history and provider logs are outside
    this application's database and cannot be removed by this function.
    """
    with _user_data_transaction_manager().user_data_unit_of_work() as uow:
        uow.lifecycle.revoke_privacy_consent_for_user(
            user_id=user_id,
            now=utc_now(),
        )


def delete_account_data(user_id: int) -> None:
    """Delete user profile and product data in one transaction; retain payment ledger."""
    with get_db() as conn:
        _execute(
            conn,
            "DELETE FROM ai_request_reconciliation_confirmations "
            "WHERE request_id IN (SELECT request_id FROM ai_requests WHERE user_id=?)",
            (user_id,),
        )
        for table in (
            "task_reminders", "task_schedule_events", "action_tasks", "plan_diagnostic_links", "action_plan_revisions", "user_reminders", "ai_consents", "ai_usage", "ai_requests",
            "terms_acceptances", "privacy_acceptances", "expense_breakdowns", "payment_intents",
            "payment_recovery_confirmations", "financial_snapshots",
            "diagnostic_progress", "user_answers",
        ):
            _execute(conn, f"DELETE FROM {table} WHERE user_id=?", (user_id,))
        _execute(
            conn,
            "UPDATE subscriptions SET status='cancelled',auto_renew=0,updated_at=? "
            "WHERE user_id=?",
            (_iso(utc_now()), user_id),
        )
        # The payment ledger is intentionally retained for accounting/audit.
        conn.commit()

def mark_subscription_cancelled(user_id: int, telegram_charge_id: str) -> bool:
    """Record cancellation only against the exact Telegram subscription charge."""
    if type(user_id) is not int or user_id <= 0 or not telegram_charge_id:
        raise ValueError("Invalid subscription cancellation identity")
    now = _iso(utc_now())
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()
        chain_exists = _execute(
            conn,
            "SELECT initial_charge_id FROM telegram_subscription_chains "
            "WHERE initial_charge_id=? AND user_id=?",
            (telegram_charge_id, user_id),
        ).fetchone() is not None
        subscription = _execute(
            conn,
            "UPDATE subscriptions SET auto_renew=0,updated_at=? "
            "WHERE user_id=? AND telegram_charge_id=? AND status='active'",
            (now, user_id, telegram_charge_id),
        )
        if subscription.rowcount != 1:
            conn.rollback()
            return False
        # Legacy subscriptions may predate the shadow chain ledger. If a chain
        # exists, both exact records must be updated atomically; never report
        # success after changing only one side of a modern subscription.
        if chain_exists:
            chain = _execute(
                conn,
                "UPDATE telegram_subscription_chains SET auto_renew='disabled',updated_at=? "
                "WHERE initial_charge_id=? AND user_id=?",
                (now, telegram_charge_id, user_id),
            )
            if chain.rowcount != 1:
                conn.rollback()
                return False
        conn.commit()
        return True


def sync_subscription_auto_renew(payload: str, user_id: int, enabled: bool) -> bool:
    """Sync Telegram's subscription state only for the matching original charge."""
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()
        subscription = _execute(
            conn,
            "SELECT telegram_charge_id FROM subscriptions "
            "WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        linked = _execute(
            conn,
            "SELECT charge_id FROM payments "
            "WHERE payload=? AND user_id=? AND charge_id=?",
            (payload, user_id, subscription["telegram_charge_id"]),
        ).fetchone()
        if linked is None:
            return False
        chain_rows = _execute(
            conn,
            "SELECT initial_charge_id FROM telegram_subscription_chains "
            "WHERE user_id=? AND invoice_payload=?",
            (user_id, payload),
        ).fetchall()
        if len(chain_rows) > 1:
            return False
        if (
            chain_rows
            and chain_rows[0]["initial_charge_id"] != subscription["telegram_charge_id"]
        ):
            return False
        now = _iso(utc_now())
        updated = _execute(
            conn,
            "UPDATE subscriptions SET auto_renew=?,updated_at=? "
            "WHERE user_id=? AND telegram_charge_id=? AND status='active'",
            (1 if enabled else 0, now, user_id, subscription["telegram_charge_id"]),
        )
        if updated.rowcount != 1:
            conn.rollback()
            return False
        if chain_rows:
            chain_update = _execute(
                conn,
                "UPDATE telegram_subscription_chains SET auto_renew=?,updated_at=? "
                "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
                (
                    "enabled" if enabled else "disabled", now,
                    subscription["telegram_charge_id"], user_id, payload,
                ),
            )
            if chain_update.rowcount != 1:
                conn.rollback()
                return False
        conn.commit()
        return True


def get_payment_by_charge_id(charge_id: str):
    with get_db() as conn:
        return _execute(
            conn,
            "SELECT p.charge_id,p.user_id,p.plan,p.status,"
            "s.status AS subscription_status,s.last_payment_charge_id,"
            "s.telegram_charge_id,s.auto_renew "
            "FROM payments p LEFT JOIN subscriptions s ON s.user_id=p.user_id "
            "WHERE p.charge_id=?",
            (charge_id,),
        ).fetchone()


def mark_payment_refund_pending(charge_id: str) -> bool:
    """Durably reserve a refund before calling Telegram; safe to retry."""
    with get_db() as conn:
        payment = _execute(
            conn, "SELECT user_id,status FROM payments WHERE charge_id=?", (charge_id,)
        ).fetchone()
        if payment is None or payment["status"] == "refunded":
            return False
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (payment["user_id"],),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (payment["user_id"],)).fetchone()
        current = _execute(
            conn, "SELECT status FROM payments WHERE charge_id=?", (charge_id,)
        ).fetchone()
        if current is None or current["status"] == "refunded":
            return False
        if current["status"] == "paid":
            updated = _execute(
                conn,
                "UPDATE payments SET status='refund_pending' "
                "WHERE charge_id=? AND status='paid'",
                (charge_id,),
            )
            if updated.rowcount != 1:
                return False
        elif current["status"] != "refund_pending":
            return False
        conn.commit()
        return True


def mark_payment_refunded(charge_id: str) -> bool:
    """Finalize only a previously reserved refund."""
    with get_db() as conn:
        payment = _execute(
            conn, "SELECT user_id,status,payload FROM payments WHERE charge_id=?", (charge_id,)
        ).fetchone()
        if payment is None:
            return False
        # Serialize even the idempotent already-refunded path with inbox
        # reconciliation and other payment transitions for this user.
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (payment["user_id"],),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (payment["user_id"],)).fetchone()
        payment = _execute(
            conn, "SELECT user_id,status,payload FROM payments WHERE charge_id=?", (charge_id,)
        ).fetchone()
        if payment is None:
            return False
        if payment["status"] == "refunded":
            now = _iso(utc_now())
            _execute(
                conn,
                "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
                "WHERE charge_id=? AND status='needs_review'",
                (now, charge_id),
            )
            _execute(
                conn,
                "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
                "WHERE charge_id=? AND status IN ('received','needs_review')",
                (now, charge_id),
            )
            conn.commit()
            return True
        if payment["status"] != "refund_pending":
            return False
        current = _execute(
            conn, "SELECT status FROM payments WHERE charge_id=?", (charge_id,)
        ).fetchone()
        if current is None:
            return False
        if current["status"] == "refunded":
            now = _iso(utc_now())
            _execute(
                conn,
                "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
                "WHERE charge_id=? AND status='needs_review'",
                (now, charge_id),
            )
            _execute(
                conn,
                "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
                "WHERE charge_id=? AND status IN ('received','needs_review')",
                (now, charge_id),
            )
            conn.commit()
            return True
        if current["status"] != "refund_pending":
            return False
        updated = _execute(
            conn,
            "UPDATE payments SET status='refunded' "
            "WHERE charge_id=? AND status='refund_pending'",
            (charge_id,),
        )
        if updated.rowcount != 1:
            return False
        # A refund of an older charge must not cancel a newer active entitlement.
        # Only the charge that currently backs the subscription may revoke access.
        _execute(
            conn,
            "UPDATE subscriptions SET status='cancelled',auto_renew=0,updated_at=? "
            "WHERE user_id=? AND status='active' AND last_payment_charge_id=?",
            (_iso(utc_now()), payment["user_id"], charge_id),
        )
        # A completed refund resolves any review/inbox record for this exact
        # charge. The payment was handled by returning the funds, not by granting access.
        now = _iso(utc_now())
        _execute(
            conn,
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=? AND status='needs_review'",
            (now, charge_id),
        )
        _execute(
            conn,
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now, charge_id),
        )
        # A refund changes the financial history of a chain, but does not by
        # itself prove that Telegram auto-renewal was cancelled. Flag the
        # affected chain for operator review without guessing its state.
        _execute(
            conn,
            "UPDATE telegram_subscription_chains SET state='review_required',"
            "review_reason=CASE WHEN review_reason IS NULL OR review_reason='' "
            "THEN ? ELSE review_reason || '; ' || ? END,updated_at=? "
            "WHERE user_id=? AND invoice_payload=?",
            (
                f"Refund confirmed for Telegram charge {charge_id}",
                f"Refund confirmed for Telegram charge {charge_id}",
                _iso(utc_now()), payment["user_id"], payment["payload"],
            ),
        )
        conn.commit()
        return True


def _renewal_recovery_state(conn, candidate):
    """Return exact legacy subscription/chain evidence for one unprocessed renewal."""
    if (
        candidate is None
        or candidate["review_status"] != "needs_review"
        or candidate["currency"] != "XTR"
        or candidate["is_recurring"] != 1
        or candidate["is_first_recurring"] != 0
        or candidate["expires_at"] is None
        or candidate["event_status"] not in {"received", "needs_review"}
        or candidate["event_user_id"] != candidate["user_id"]
        or candidate["event_payload"] != candidate["payload"]
        or candidate["event_currency"] != candidate["currency"]
        or candidate["event_amount"] != candidate["amount"]
        or candidate["event_is_recurring"] != 1
        or candidate["event_is_first_recurring"] != 0
        or candidate["event_expires_at"] != candidate["expires_at"]
        or candidate["payment_status"] != "paid"
        or candidate["payment_user_id"] != candidate["user_id"]
        or candidate["payment_payload"] != candidate["payload"]
        or candidate["payment_currency"] != candidate["currency"]
        or candidate["payment_amount"] != candidate["amount"]
        or candidate["payment_plan"] != candidate["intent_plan"]
        or candidate["intent_plan"] not in {"helper", "premium"}
        or candidate["intent_status"] != "paid"
        or candidate["intent_user_id"] != candidate["user_id"]
        or candidate["intent_currency"] != candidate["currency"]
        or candidate["intent_amount"] != candidate["amount"]
    ):
        return None

    expiry = datetime.fromisoformat(candidate["expires_at"])
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= utc_now():
        return None

    current = _execute(
        conn,
        "SELECT user_id,plan,status,telegram_charge_id,last_payment_charge_id,"
        "expires_at,auto_renew FROM subscriptions WHERE user_id=?",
        (candidate["user_id"],),
    ).fetchone()
    if (
        current is None
        or current["status"] != "active"
        or current["plan"] != candidate["intent_plan"]
        or not current["telegram_charge_id"]
        or not current["last_payment_charge_id"]
    ):
        return None

    latest_payment = _execute(
        conn,
        "SELECT charge_id,plan,currency,amount FROM payments WHERE charge_id=? AND payload=? "
        "AND user_id=? AND status='paid'",
        (
            current["last_payment_charge_id"],
            candidate["payload"],
            candidate["user_id"],
        ),
    ).fetchone()
    if (
        latest_payment is None
        or latest_payment["plan"] != candidate["intent_plan"]
        or latest_payment["currency"] != candidate["currency"]
        or latest_payment["amount"] != candidate["amount"]
    ):
        return None

    original = _execute(
        conn,
        "SELECT charge_id,payload,user_id,plan,currency,amount,status,created_at "
        "FROM payments WHERE charge_id=? AND payload=? AND user_id=? AND status='paid'",
        (current["telegram_charge_id"], candidate["payload"], candidate["user_id"]),
    ).fetchone()
    if (
        original is None
        or original["plan"] != candidate["intent_plan"]
        or original["currency"] != candidate["currency"]
        or original["amount"] != candidate["amount"]
    ):
        return None

    chain_rows = _execute(
        conn,
        "SELECT initial_charge_id,last_charge_id,state,plan,currency,amount,expires_at,auto_renew "
        "FROM telegram_subscription_chains WHERE user_id=? AND invoice_payload=?",
        (candidate["user_id"], candidate["payload"]),
    ).fetchall()
    if (
        len(chain_rows) > 1
        or (
            chain_rows
            and (
                chain_rows[0]["initial_charge_id"] != current["telegram_charge_id"]
                or chain_rows[0]["last_charge_id"] != current["last_payment_charge_id"]
                or chain_rows[0]["state"] != "active"
                or chain_rows[0]["plan"] != candidate["intent_plan"]
                or chain_rows[0]["currency"] != candidate["currency"]
                or chain_rows[0]["amount"] != candidate["amount"]
                or chain_rows[0]["expires_at"] != current["expires_at"]
                or chain_rows[0]["auto_renew"] != (
                    "enabled" if current["auto_renew"] else "disabled"
                )
            )
        )
        or candidate["charge_id"] == current["telegram_charge_id"]
        or candidate["charge_id"] == current["last_payment_charge_id"]
    ):
        return None

    current_expiry = datetime.fromisoformat(current["expires_at"])
    if current_expiry.tzinfo is None:
        current_expiry = current_expiry.replace(tzinfo=timezone.utc)
    if expiry <= current_expiry:
        return None

    return current, original, chain_rows


def prepare_payment_renewal_recovery_confirmation(charge_id: str, admin_id: int):
    """Prepare manual recovery only for an exact, unprocessed recurring renewal."""
    if not charge_id or type(admin_id) is not int:
        raise ValueError("Invalid renewal recovery identity")
    with get_db() as conn:
        candidate = _payment_recovery_candidate(conn, charge_id)
        if _renewal_recovery_state(conn, candidate) is None:
            return None
        stale_cutoff = _iso(utc_now() - timedelta(minutes=10))
        _execute(
            conn,
            "UPDATE payment_recovery_confirmations SET status='pending',auto_renew=NULL "
            "WHERE charge_id=? AND status='processing' AND created_at<=? "
            "AND EXISTS (SELECT 1 FROM confirmed_payment_reviews "
            "WHERE confirmed_payment_reviews.charge_id=? "
            "AND confirmed_payment_reviews.status='needs_review')",
            (charge_id, stale_cutoff, charge_id),
        )
        created = _execute(
            conn,
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,created_at,status) VALUES (?,?,?,?,'pending') "
            "ON CONFLICT(charge_id) DO UPDATE SET user_id=excluded.user_id,"
            "admin_id=excluded.admin_id,created_at=excluded.created_at,status='pending' "
            "WHERE payment_recovery_confirmations.status!='processing'",
            (charge_id, candidate["user_id"], admin_id, _iso(utc_now())),
        )
        conn.commit()
        if created.rowcount != 1:
            return None
        return candidate


def recover_confirmed_renewal_payment(charge_id: str, admin_id: int) -> bool:
    """Atomically extend one exact subscription using Telegram's confirmed renewal expiry."""
    if not charge_id or type(admin_id) is not int:
        raise ValueError("Invalid renewal recovery identity")
    with get_db() as conn:
        confirmation = _execute(
            conn,
            "SELECT admin_id,user_id,auto_renew,status FROM payment_recovery_confirmations "
            "WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if (
            confirmation is None
            or confirmation["admin_id"] != admin_id
            or confirmation["status"] != "processing"
            or confirmation["auto_renew"] not in (0, 1)
        ):
            raise ValueError("Renewal recovery was not confirmed by this administrator")

        candidate = _payment_recovery_candidate(conn, charge_id)
        user_id = candidate["user_id"] if candidate is not None else None
        if user_id is None or confirmation["user_id"] != user_id:
            raise ValueError("Renewal recovery user does not match the payment")
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()

        confirmation_query = (
            "SELECT admin_id,user_id,auto_renew,status FROM payment_recovery_confirmations "
            "WHERE charge_id=?"
        )
        if _backend() == "postgres":
            confirmation_query += " FOR UPDATE"
        confirmation = _execute(conn, confirmation_query, (charge_id,)).fetchone()
        if (
            confirmation is None
            or confirmation["admin_id"] != admin_id
            or confirmation["user_id"] != user_id
            or confirmation["status"] != "processing"
            or confirmation["auto_renew"] not in (0, 1)
        ):
            raise ValueError("Renewal recovery confirmation changed before processing")

        candidate = _payment_recovery_candidate(conn, charge_id)
        state = _renewal_recovery_state(conn, candidate)
        if state is None:
            raise ValueError("Renewal evidence no longer meets recovery requirements")
        current, original, chain_rows = state
        auto_renew = confirmation["auto_renew"]
        now = _iso(utc_now())
        updated = _execute(
            conn,
            "UPDATE subscriptions SET expires_at=?,last_payment_charge_id=?,auto_renew=?,"
            "updated_at=? WHERE user_id=? AND status='active' AND telegram_charge_id=? "
            "AND expires_at=?",
            (
                candidate["expires_at"], charge_id, auto_renew, now, user_id,
                current["telegram_charge_id"], current["expires_at"],
            ),
        )
        if updated.rowcount != 1:
            raise ValueError("Subscription changed before renewal recovery")

        chain_update = _execute(
            conn,
            "UPDATE telegram_subscription_chains SET last_charge_id=?,expires_at=?,"
            "auto_renew=?,state='active',review_reason=NULL,updated_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
            (
                charge_id, candidate["expires_at"],
                "enabled" if auto_renew else "disabled", now,
                current["telegram_charge_id"], user_id, candidate["payload"],
            ),
        )
        if chain_update.rowcount == 0:
            if chain_rows:
                raise ValueError("Subscription chain changed before renewal recovery")
            _execute(
                conn,
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,?)",
                (
                    current["telegram_charge_id"], user_id, candidate["payload"],
                    candidate["intent_plan"], candidate["currency"], candidate["amount"],
                    charge_id, original["created_at"], candidate["expires_at"],
                    "enabled" if auto_renew else "disabled", now, now,
                ),
            )

        review = _execute(
            conn,
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=? AND status='needs_review'",
            (now, charge_id),
        )
        event = _execute(
            conn,
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now, charge_id),
        )
        confirmation_deleted = _execute(
            conn,
            "DELETE FROM payment_recovery_confirmations WHERE charge_id=? AND admin_id=? "
            "AND status='processing'",
            (charge_id, admin_id),
        )
        if review.rowcount != 1 or event.rowcount != 1 or confirmation_deleted.rowcount != 1:
            raise ValueError("Renewal recovery records changed before commit")
        conn.commit()
        return True


def has_unresolved_payment_activity(user_id: int) -> bool:
    """Fail closed while a Telegram-confirmed payment or refund is unresolved."""
    if type(user_id) is not int:
        raise ValueError("Invalid payment activity user ID")
    with get_db() as conn:
        review = _execute(
            conn,
            "SELECT charge_id FROM confirmed_payment_reviews "
            "WHERE user_id=? AND status='needs_review' LIMIT 1",
            (user_id,),
        ).fetchone()
        if review is not None:
            return True
        event = _execute(
            conn,
            "SELECT charge_id FROM telegram_payment_events "
            "WHERE user_id=? AND status IN ('received','needs_review') LIMIT 1",
            (user_id,),
        ).fetchone()
        if event is not None:
            return True
        refund = _execute(
            conn,
            "SELECT charge_id FROM payments WHERE user_id=? AND status='refund_pending' LIMIT 1",
            (user_id,),
        ).fetchone()
        if refund is not None:
            return True
        unmatched = _execute(
            conn,
            "SELECT charge_id FROM payments "
            "WHERE user_id=? AND plan='unmatched' AND status='paid' LIMIT 1",
            (user_id,),
        ).fetchone()
        return unmatched is not None


def record_orphan_star_payment_for_refund(
    charge_id: str, user_id: int, payload: str, amount: int
) -> bool:
    """Create a refund-only ledger marker from an exact Telegram Stars invoice transaction."""
    if (
        not charge_id or not payload or type(user_id) is not int
        or type(amount) is not int or amount <= 0
    ):
        raise ValueError("Invalid orphan Stars payment identity")
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (user_id,)).fetchone()
        existing = _execute(
            conn,
            "SELECT user_id,payload,currency,amount,plan,status FROM payments WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing is not None:
            if (
                existing["user_id"] != user_id
                or existing["payload"] != payload
                or existing["currency"] != "XTR"
                or existing["amount"] != amount
            ):
                raise ValueError("Orphan Stars charge conflicts with the local payment ledger")
            conn.commit()
            return True
        _execute(
            conn,
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,'unmatched','XTR',?, 'paid',?)",
            (charge_id, payload, user_id, amount, _iso(utc_now())),
        )
        conn.commit()
        return True


def reconcile_payment_event_as_processed(charge_id: str) -> bool:
    """Resolve a stale inbox using the same exact evidence contract as normal finalization.

    This administrative path preserves its distinct review-resolution side effect
    and returns False for events that have already been processed.
    """
    if not charge_id:
        raise ValueError("Invalid Telegram payment charge ID")
    with get_db() as conn:
        event = _execute(
            conn,
            "SELECT user_id,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None or event["status"] not in {"received", "needs_review"}:
            return False

        # Use the same per-user lock as activation, renewal, refund and the
        # ordinary finalizer. The initial read supplies only the lock key.
        _execute(
            conn,
            "INSERT INTO payment_user_locks (user_id) VALUES (?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (event["user_id"],),
        )
        lock_query = "SELECT user_id FROM payment_user_locks WHERE user_id=?"
        if _backend() == "postgres":
            lock_query += " FOR UPDATE"
        _execute(conn, lock_query, (event["user_id"],)).fetchone()

        # Re-read the complete inbox evidence after acquiring the lock.
        event = _execute(
            conn,
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if not _has_exact_committed_payment_entitlement(conn, charge_id, event):
            return False

        now = _iso(utc_now())
        # A review row is optional. If present, resolve it in the same
        # transaction as the inbox transition; a zero-row update is valid.
        _execute(
            conn,
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=? AND status='needs_review'",
            (now, charge_id),
        )
        updated = _execute(
            conn,
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now, charge_id),
        )
        if updated.rowcount != 1:
            return False
        conn.commit()
        return True
