"""Pure deterministic planner for legacy generation migration batches.

Consumes caller-supplied pre-profiled aggregate counts only. Never opens a DB,
discovers tables, maps owners, or executes migrations.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from legacy_generation_migration import LegacyTableClass


class MigrationAction(StrEnum):
    BACKFILL = "backfill"
    QUARANTINE_ONLY = "quarantine_only"
    KEEP_SEPARATE = "keep_separate"
    EMPTY = "empty"


@dataclass(frozen=True, slots=True)
class LegacyTableBatchInput:
    table_name: str
    table_class: LegacyTableClass
    row_count: int
    mapped_count: int
    quarantined_count: int
    separate_count: int
    parent_tables: tuple[str, ...] = ()
    approved_for_backfill: bool = False
    orphan_count: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.table_name, str) or not self.table_name.strip():
            raise ValueError("table_name must be non-empty")
        if not isinstance(self.table_class, LegacyTableClass):
            raise TypeError("table_class must be LegacyTableClass")
        for field in ("row_count", "mapped_count", "quarantined_count", "separate_count", "orphan_count"):
            value = getattr(self, field)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        if self.mapped_count + self.quarantined_count + self.separate_count != self.row_count:
            raise ValueError("mapped + quarantined + separate counts must equal row_count")
        if self.orphan_count > self.quarantined_count:
            raise ValueError("orphan rows must be included in quarantine count")
        if not isinstance(self.parent_tables, tuple) or any(
            not isinstance(item, str) or not item.strip() for item in self.parent_tables
        ):
            raise ValueError("parent_tables must be a tuple of non-empty table names")
        if len(set(self.parent_tables)) != len(self.parent_tables):
            raise ValueError("parent_tables must be unique")
        if self.table_name in self.parent_tables:
            raise ValueError("table cannot depend on itself")
        if type(self.approved_for_backfill) is not bool:
            raise TypeError("approved_for_backfill must be bool")


@dataclass(frozen=True, slots=True)
class LegacyTableBatchPlan:
    table_name: str
    action: MigrationAction
    row_count: int
    mapped_count: int
    quarantined_count: int
    separate_count: int
    orphan_count: int
    parent_tables: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LegacyMigrationBatchPlan:
    ordered_tables: tuple[LegacyTableBatchPlan, ...]
    totals: tuple[tuple[str, int], ...]


def _validate_class_counts(item: LegacyTableBatchInput) -> None:
    if item.table_class is LegacyTableClass.PRODUCT:
        if item.separate_count:
            raise ValueError("PRODUCT rows cannot be classified as separate")
        if not item.approved_for_backfill and item.mapped_count:
            raise ValueError("unapproved PRODUCT table cannot contain mapped rows")
        if not item.approved_for_backfill and item.quarantined_count != item.row_count:
            raise ValueError("unapproved PRODUCT table must quarantine every row")
    elif item.table_class in {
        LegacyTableClass.PAYMENT,
        LegacyTableClass.OPERATIONAL,
        LegacyTableClass.CONSENT_EVIDENCE,
    }:
        if item.mapped_count or item.quarantined_count or item.separate_count != item.row_count:
            raise ValueError("separate bounded-context table must remain entirely separate")
    elif item.table_class is LegacyTableClass.MIXED:
        if item.mapped_count or item.separate_count or item.quarantined_count != item.row_count:
            raise ValueError("MIXED table must be quarantined pending explicit split")


def build_legacy_migration_batch_plan(
    inputs: tuple[LegacyTableBatchInput, ...],
    *,
    approved_manifest_tables: frozenset[str],
) -> LegacyMigrationBatchPlan:
    """Validate full manifest coverage and return stable parent-first table order."""
    if not isinstance(inputs, tuple):
        raise TypeError("inputs must be a tuple")
    if not isinstance(approved_manifest_tables, frozenset):
        raise TypeError("approved_manifest_tables must be a frozenset")
    by_name: dict[str, LegacyTableBatchInput] = {}
    for item in inputs:
        if not isinstance(item, LegacyTableBatchInput):
            raise TypeError("every input must be LegacyTableBatchInput")
        if item.table_name in by_name:
            raise ValueError(f"duplicate table profile: {item.table_name}")
        by_name[item.table_name] = item
        _validate_class_counts(item)

    missing = approved_manifest_tables - by_name.keys()
    unexpected = by_name.keys() - approved_manifest_tables
    if missing:
        raise ValueError("missing table profiles: " + ", ".join(sorted(missing)))
    if unexpected:
        raise ValueError("unapproved table profiles: " + ", ".join(sorted(unexpected)))

    for item in inputs:
        missing_parents = set(item.parent_tables) - by_name.keys()
        if missing_parents:
            raise ValueError(
                f"missing parent profiles for {item.table_name}: "
                + ", ".join(sorted(missing_parents))
            )

    # Deterministic Kahn topological sort: parents always precede children.
    remaining = {name: set(item.parent_tables) for name, item in by_name.items()}
    ordered_names: list[str] = []
    while remaining:
        ready = sorted(name for name, parents in remaining.items() if not parents)
        if not ready:
            raise ValueError("migration dependency graph contains a cycle")
        for name in ready:
            ordered_names.append(name)
            remaining.pop(name)
        for parents in remaining.values():
            parents.difference_update(ready)

    plans = []
    totals = {
        "row_count": 0, "mapped_count": 0,
        "quarantined_count": 0, "separate_count": 0,
        "orphan_count": 0,
    }
    for name in ordered_names:
        item = by_name[name]
        if item.row_count == 0:
            action = MigrationAction.EMPTY
        elif item.table_class in {
            LegacyTableClass.PAYMENT,
            LegacyTableClass.OPERATIONAL,
            LegacyTableClass.CONSENT_EVIDENCE,
        }:
            action = MigrationAction.KEEP_SEPARATE
        elif item.mapped_count:
            action = MigrationAction.BACKFILL
        else:
            action = MigrationAction.QUARANTINE_ONLY
        plans.append(LegacyTableBatchPlan(
            table_name=name, action=action, row_count=item.row_count,
            mapped_count=item.mapped_count,
            quarantined_count=item.quarantined_count,
            separate_count=item.separate_count,
            orphan_count=item.orphan_count,
            parent_tables=item.parent_tables,
        ))
        for field in totals:
            totals[field] += getattr(item, field)
    return LegacyMigrationBatchPlan(
        ordered_tables=tuple(plans),
        totals=tuple(sorted(totals.items())),
    )
