from types import SimpleNamespace

import subscription_update_recovery_worker as worker


def _candidate(user_id, update_id, state="active"):
    return SimpleNamespace(
        user_id=user_id, bot_identity="bot-identity",
        update_id=update_id, state=state,
    )


def test_recovery_cycle_isolates_one_user_failure_and_continues_other_users(monkeypatch):
    scan_calls, apply_calls = [], []

    def scan(*, after_user_id, limit):
        scan_calls.append((after_user_id, limit))
        if after_user_id is None:
            return (_candidate(10, 100), _candidate(20, 200))
        return ()

    def apply(*, bot_identity, update_id, user_id):
        apply_calls.append(user_id)
        if user_id == 10:
            raise RuntimeError("temporary T2 failure")
        return "processed"

    monkeypatch.setattr(worker, "scan_pending_subscription_update_recovery_candidates", scan)
    monkeypatch.setattr(worker, "apply_subscription_update", apply)

    result = worker.run_subscription_update_recovery_cycle(page_size=10, max_candidates=10)

    assert apply_calls == [10, 20]
    assert scan_calls == [(None, 10)]
    assert (result.attempted, result.processed, result.failed) == (2, 1, 1)


def test_recovery_cycle_advances_user_keyset_and_bounds_candidate_count(monkeypatch):
    scan_calls, apply_calls = [], []

    def scan(*, after_user_id, limit):
        scan_calls.append((after_user_id, limit))
        if after_user_id is None:
            return (_candidate(1, 10), _candidate(2, 20))
        if after_user_id == 2:
            return (_candidate(3, 30),)
        return ()

    monkeypatch.setattr(worker, "scan_pending_subscription_update_recovery_candidates", scan)
    monkeypatch.setattr(
        worker, "apply_subscription_update",
        lambda *, bot_identity, update_id, user_id: apply_calls.append(user_id) or "processed",
    )

    result = worker.run_subscription_update_recovery_cycle(page_size=2, max_candidates=3)

    assert scan_calls == [(None, 2), (2, 1)]
    assert apply_calls == [1, 2, 3]
    assert (result.attempted, result.processed) == (3, 3)


def test_recovery_cycle_reconciles_only_processed_canceled_receipts(monkeypatch):
    candidates = (_candidate(10, 100, "canceled"), _candidate(20, 200, "canceled"))
    reconciled = []
    outcomes = {10: "processed", 20: "needs_review"}

    monkeypatch.setattr(
        worker, "scan_pending_subscription_update_recovery_candidates",
        lambda **_kwargs: candidates,
    )
    monkeypatch.setattr(
        worker, "apply_subscription_update",
        lambda *, bot_identity, update_id, user_id: outcomes[user_id],
    )
    monkeypatch.setattr(
        worker, "reconcile_canceled_subscription_operation",
        lambda **kwargs: reconciled.append(kwargs) or "needs_review",
    )

    result = worker.run_subscription_update_recovery_cycle(page_size=10, max_candidates=10)

    assert len(reconciled) == 1
    assert (reconciled[0]["user_id"], reconciled[0]["update_id"]) == (10, 100)
    assert (result.processed, result.needs_review) == (1, 1)


def test_recovery_cycle_isolates_reconciliation_failure(monkeypatch):
    candidate = _candidate(10, 100, "canceled")
    monkeypatch.setattr(
        worker, "scan_pending_subscription_update_recovery_candidates",
        lambda **_kwargs: (candidate,),
    )
    monkeypatch.setattr(
        worker, "apply_subscription_update",
        lambda **_kwargs: "already_processed",
    )

    def fail_reconciliation(**_kwargs):
        raise RuntimeError("temporary reconciliation failure")

    monkeypatch.setattr(worker, "reconcile_canceled_subscription_operation", fail_reconciliation)

    result = worker.run_subscription_update_recovery_cycle(page_size=10, max_candidates=10)

    assert result.processed == 1
    assert result.reconciliation_failed == 1


def test_processed_canceled_reconciliation_cycle_uses_composite_cursor_and_isolates_failures(
    monkeypatch,
):
    first = _candidate(10, 100, "canceled")
    second = _candidate(10, 101, "canceled")
    third = _candidate(20, 200, "canceled")
    scan_calls, reconciled = [], []

    def scan(*, after, limit):
        scan_calls.append((after, limit))
        if after is None:
            return (first, second)
        if after is second:
            return (third,)
        return ()

    def reconcile(*, bot_identity, update_id, user_id):
        reconciled.append((user_id, update_id))
        if update_id == 101:
            raise RuntimeError("temporary failure")
        return "reconciled"

    monkeypatch.setattr(worker, "scan_pending_canceled_subscription_reconciliations", scan)
    monkeypatch.setattr(worker, "reconcile_canceled_subscription_operation", reconcile)

    result = worker.run_processed_canceled_reconciliation_cycle(page_size=2, max_candidates=3)

    assert reconciled == [(10, 100), (10, 101), (20, 200)]
    assert scan_calls == [(None, 2), (second, 1)]
    assert (result.attempted, result.completed, result.failed) == (3, 2, 1)


def test_recovery_worker_runs_second_pass_even_if_first_pass_raises(monkeypatch):
    calls = []

    def fail_first(**_kwargs):
        calls.append("t1-t2")
        raise RuntimeError("first pass failed")

    def run_second(**_kwargs):
        calls.append("processed-canceled")

    monkeypatch.setattr(worker, "run_subscription_update_recovery_cycle", fail_first)
    monkeypatch.setattr(worker, "run_processed_canceled_reconciliation_cycle", run_second)
    worker.run_subscription_update_recovery_passes(page_size=10, max_candidates=10)
    assert calls == ["t1-t2", "processed-canceled"]


def test_processed_canceled_reconciliation_cycle_returns_cursor_for_next_bounded_cycle(
    monkeypatch,
):
    first = _candidate(10, 100, "canceled")
    second = _candidate(20, 200, "canceled")
    scan_calls = []

    def scan(*, after, limit):
        scan_calls.append((after, limit))
        if after is None:
            return (first,)
        if after is first:
            return (second,)
        return ()

    monkeypatch.setattr(worker, "scan_pending_canceled_subscription_reconciliations", scan)
    monkeypatch.setattr(
        worker, "reconcile_canceled_subscription_operation",
        lambda **_kwargs: "reconciled",
    )

    first_cycle = worker.run_processed_canceled_reconciliation_cycle(max_candidates=1)
    assert first_cycle.next_cursor is first
    second_cycle = worker.run_processed_canceled_reconciliation_cycle(
        max_candidates=1, after=first_cycle.next_cursor,
    )
    third_cycle = worker.run_processed_canceled_reconciliation_cycle(
        max_candidates=1, after=second_cycle.next_cursor,
    )
    assert scan_calls == [(None, 1), (first, 1), (second, 1)]
    assert second_cycle.next_cursor is second
    assert third_cycle.attempted == 0
    assert third_cycle.next_cursor is None
