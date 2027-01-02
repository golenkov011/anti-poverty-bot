"""Bounded recovery worker for durable Telegram subscription-update receipts.

The worker scans only minimal read-only candidates and delegates every state
transition to the canonical fenced T2 service. It never calls Telegram.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from transaction_uow import SubscriptionUpdateRecoveryCandidate
from subscription_update_service import (
    apply_subscription_update,
    reconcile_canceled_subscription_operation,
    scan_pending_subscription_update_recovery_candidates,
    scan_pending_canceled_subscription_reconciliations,
)


logger = logging.getLogger(__name__)


_RECONCILIATION_NEEDS_REVIEW_OUTCOMES = frozenset({
    "needs_review", "receipt_missing_chain_sequence",
    "receipt_hmac_key_unavailable", "chain_mismatch",
    "earlier_receipt_key_unavailable", "earlier_receipt_pending",
    "local_cancellation_not_confirmed", "no_matching_cancellation_operation",
    "operation_identity_mismatch", "operation_not_reconcilable",
    "identity_alias_conflict",
})


@dataclass(frozen=True)
class SubscriptionUpdateRecoveryCycleResult:
    attempted: int = 0
    processed: int = 0
    needs_review: int = 0
    failed: int = 0
    reconciliation_failed: int = 0


@dataclass(frozen=True)
class CanceledReconciliationCycleResult:
    attempted: int = 0
    completed: int = 0
    needs_review: int = 0
    failed: int = 0
    next_cursor: SubscriptionUpdateRecoveryCandidate | None = None


def run_subscription_update_recovery_cycle(
    *,
    page_size: int = 25,
    max_candidates: int = 100,
) -> SubscriptionUpdateRecoveryCycleResult:
    """Run one bounded pass; a failed user does not block later users."""
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError("page_size must be an integer between 1 and 100")
    if type(max_candidates) is not int or not 1 <= max_candidates <= 500:
        raise ValueError("max_candidates must be an integer between 1 and 500")

    attempted = processed = needs_review = failed = reconciliation_failed = 0
    after_user_id = None
    while attempted < max_candidates:
        requested = min(page_size, max_candidates - attempted)
        candidates = scan_pending_subscription_update_recovery_candidates(
            after_user_id=after_user_id, limit=requested,
        )
        if not candidates:
            break
        for candidate in candidates:
            if attempted >= max_candidates:
                break
            after_user_id = candidate.user_id
            attempted += 1
            try:
                outcome = apply_subscription_update(
                    bot_identity=candidate.bot_identity,
                    update_id=candidate.update_id,
                    user_id=candidate.user_id,
                )
            except Exception as exc:
                failed += 1
                logger.error(
                    "Subscription update recovery T2 failed (exception_type=%s)",
                    type(exc).__name__,
                )
                continue

            if outcome in {"processed", "already_processed"}:
                processed += 1
                if candidate.state == "canceled":
                    try:
                        reconciliation = reconcile_canceled_subscription_operation(
                            bot_identity=candidate.bot_identity,
                            update_id=candidate.update_id,
                            user_id=candidate.user_id,
                        )
                        if reconciliation in _RECONCILIATION_NEEDS_REVIEW_OUTCOMES:
                            needs_review += 1
                            logger.warning(
                                "Subscription cancellation reconciliation requires review "
                                "(result=%s)", reconciliation,
                            )
                        elif reconciliation not in {"reconciled", "already_reconciled"}:
                            reconciliation_failed += 1
                            logger.error(
                                "Subscription cancellation reconciliation returned an "
                                "unexpected outcome"
                            )
                    except Exception as exc:
                        reconciliation_failed += 1
                        logger.error(
                            "Subscription cancellation reconciliation failed "
                            "(exception_type=%s)", type(exc).__name__,
                        )
            elif outcome == "needs_review":
                needs_review += 1
            else:
                failed += 1
                logger.error("Subscription update recovery returned an unexpected outcome")

        if len(candidates) < requested:
            break

    return SubscriptionUpdateRecoveryCycleResult(
        attempted=attempted,
        processed=processed,
        needs_review=needs_review,
        failed=failed,
        reconciliation_failed=reconciliation_failed,
    )


def run_processed_canceled_reconciliation_cycle(
    *, page_size: int = 25,
    max_candidates: int = 100,
    after: SubscriptionUpdateRecoveryCandidate | None = None,
) -> CanceledReconciliationCycleResult:
    """Recover the post-T2 crash window using a separate durable pending queue."""
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError("page_size must be an integer between 1 and 100")
    if type(max_candidates) is not int or not 1 <= max_candidates <= 500:
        raise ValueError("max_candidates must be an integer between 1 and 500")

    attempted = completed = needs_review = failed = 0
    cursor = after
    exhausted = False
    while attempted < max_candidates:
        requested = min(page_size, max_candidates - attempted)
        candidates = scan_pending_canceled_subscription_reconciliations(
            after=cursor, limit=requested,
        )
        if not candidates:
            cursor = None
            exhausted = True
            break
        for candidate in candidates:
            if attempted >= max_candidates:
                break
            cursor = candidate
            attempted += 1
            try:
                outcome = reconcile_canceled_subscription_operation(
                    bot_identity=candidate.bot_identity,
                    update_id=candidate.update_id,
                    user_id=candidate.user_id,
                )
            except Exception as exc:
                failed += 1
                logger.error(
                    "Processed canceled subscription reconciliation failed "
                    "(exception_type=%s)", type(exc).__name__,
                )
                continue
            if outcome in {"reconciled", "already_reconciled"}:
                completed += 1
            elif outcome in _RECONCILIATION_NEEDS_REVIEW_OUTCOMES:
                needs_review += 1
            else:
                failed += 1
                logger.error("Processed canceled subscription reconciliation returned an unexpected outcome")
        if len(candidates) < requested:
            cursor = None
            exhausted = True
            break

    return CanceledReconciliationCycleResult(
        attempted=attempted, completed=completed,
        needs_review=needs_review, failed=failed,
        next_cursor=None if exhausted else cursor,
    )


def run_subscription_update_recovery_passes(
    *, page_size: int = 25,
    max_candidates: int = 100,
    reconciliation_after: SubscriptionUpdateRecoveryCandidate | None = None,
) -> tuple[SubscriptionUpdateRecoveryCycleResult | None, CanceledReconciliationCycleResult | None]:
    """Run both bounded queues independently so one pass cannot suppress the other."""
    results = []
    for cycle_name, cycle in (
        ("T1/T2 receipt recovery", run_subscription_update_recovery_cycle),
        ("processed-canceled reconciliation", lambda **kwargs: run_processed_canceled_reconciliation_cycle(
            **kwargs, after=reconciliation_after,
        )),
    ):
        try:
            results.append(cycle(page_size=page_size, max_candidates=max_candidates))
        except Exception as exc:
            logger.error(
                "Subscription update %s cycle failed (exception_type=%s)",
                cycle_name, type(exc).__name__,
            )
            results.append(None)
    return results[0], results[1]


async def subscription_update_recovery_worker(
    *,
    interval_seconds: float = 60,
    page_size: int = 25,
    max_candidates: int = 100,
) -> None:
    """Run bounded recovery cycles until cancelled by process supervision."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    reconciliation_cursor = None
    while True:
        _, reconciliation_result = run_subscription_update_recovery_passes(
            page_size=page_size, max_candidates=max_candidates,
            reconciliation_after=reconciliation_cursor,
        )
        if reconciliation_result is not None:
            reconciliation_cursor = reconciliation_result.next_cursor
        await asyncio.sleep(interval_seconds)
