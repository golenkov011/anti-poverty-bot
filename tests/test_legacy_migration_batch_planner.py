import pytest

from legacy_generation_migration import LegacyTableClass
from legacy_migration_batch_planner import (
    LegacyMigrationBatchPlan,
    LegacyTableBatchInput,
    MigrationAction,
    build_legacy_migration_batch_plan,
)


def _item(name, table_class=LegacyTableClass.PRODUCT, *, rows=1, mapped=1,
          quarantined=0, separate=0, parents=(), approved=True, orphans=0):
    return LegacyTableBatchInput(
        table_name=name, table_class=table_class, row_count=rows,
        mapped_count=mapped, quarantined_count=quarantined,
        separate_count=separate, parent_tables=parents,
        approved_for_backfill=approved, orphan_count=orphans,
    )


def test_planner_orders_parents_before_children_deterministically():
    inputs = (
        _item("tasks", parents=("generations",)),
        _item("generations", rows=0, mapped=0),
    )
    plan = build_legacy_migration_batch_plan(
        inputs, approved_manifest_tables=frozenset({"generations", "tasks"})
    )
    assert [item.table_name for item in plan.ordered_tables] == ["generations", "tasks"]
    assert plan.ordered_tables[0].action is MigrationAction.EMPTY


def test_planner_rejects_missing_manifest_table_profile():
    with pytest.raises(ValueError, match="missing table profiles"):
        build_legacy_migration_batch_plan(
            (_item("users"),),
            approved_manifest_tables=frozenset({"users", "tasks"}),
        )


def test_planner_rejects_unexpected_table_profile():
    with pytest.raises(ValueError, match="unapproved table profiles"):
        build_legacy_migration_batch_plan(
            (_item("users"), _item("surprise")),
            approved_manifest_tables=frozenset({"users"}),
        )


def test_planner_rejects_missing_parent_profile():
    with pytest.raises(ValueError, match="missing parent"):
        build_legacy_migration_batch_plan(
            (_item("tasks", parents=("generations",)),),
            approved_manifest_tables=frozenset({"tasks"}),
        )


def test_planner_rejects_dependency_cycle():
    inputs = (
        _item("a", parents=("b",)),
        _item("b", parents=("a",)),
    )
    with pytest.raises(ValueError, match="cycle"):
        build_legacy_migration_batch_plan(
            inputs, approved_manifest_tables=frozenset({"a", "b"})
        )


def test_unapproved_product_table_rejects_incomplete_row_accounting():
    with pytest.raises(
        ValueError,
        match="mapped + quarantined + separate counts must equal row_count",
    ):
        _item("legacy", rows=2, mapped=0, quarantined=1, approved=False)


def test_unapproved_product_table_with_full_quarantine_is_planned_safely():
    plan = build_legacy_migration_batch_plan(
        (_item("legacy", rows=2, mapped=0, quarantined=2, approved=False),),
        approved_manifest_tables=frozenset({"legacy"}),
    )
    assert plan.ordered_tables[0].action is MigrationAction.QUARANTINE_ONLY
    assert plan.ordered_tables[0].quarantined_count == 2


def test_mixed_table_cannot_be_backfilled_or_separated():
    item = _item(
        "mixed", LegacyTableClass.MIXED,
        mapped=0, quarantined=1, separate=0,
    )
    plan = build_legacy_migration_batch_plan(
        (item,), approved_manifest_tables=frozenset({"mixed"})
    )
    assert plan.ordered_tables[0].action is MigrationAction.QUARANTINE_ONLY


def test_payment_and_consent_tables_remain_separate():
    inputs = (
        _item("payments", LegacyTableClass.PAYMENT, mapped=0, quarantined=0, separate=3, rows=3),
        _item("consents", LegacyTableClass.CONSENT_EVIDENCE, mapped=0, quarantined=0, separate=2, rows=2),
    )
    plan = build_legacy_migration_batch_plan(
        inputs, approved_manifest_tables=frozenset({"payments", "consents"})
    )
    assert all(item.action is MigrationAction.KEEP_SEPARATE for item in plan.ordered_tables)


def test_orphans_must_be_in_quarantine_total():
    with pytest.raises(ValueError, match="included in quarantine"):
        _item("users", rows=3, mapped=2, quarantined=1, orphans=2)


def test_report_totals_are_aggregate_and_reconciled():
    inputs = (
        _item("users", rows=3, mapped=2, quarantined=1, orphans=1),
        _item("payments", LegacyTableClass.PAYMENT, rows=2, mapped=0, quarantined=0, separate=2),
    )
    plan = build_legacy_migration_batch_plan(
        inputs, approved_manifest_tables=frozenset({"users", "payments"})
    )
    assert dict(plan.totals) == {
        "row_count": 5, "mapped_count": 2, "quarantined_count": 1,
        "separate_count": 2, "orphan_count": 1,
    }


def test_input_requires_tuple_and_manifest_frozenset():
    with pytest.raises(TypeError, match="tuple"):
        build_legacy_migration_batch_plan(
            [_item("users")], approved_manifest_tables=frozenset({"users"})
        )
