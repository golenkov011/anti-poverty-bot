"""Pure, conservative legacy-row classification for generation backfill.

No DB access, data reads, filesystem writes or implicit owner-to-generation mapping.
Unmapped/ambiguous product rows are quarantined; payment remains separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class LegacyTableClass(StrEnum):
    PRODUCT = "product"
    CONSENT_EVIDENCE = "consent_evidence"
    PAYMENT = "payment"
    OPERATIONAL = "operational"
    MIXED = "mixed"


class LegacyDisposition(StrEnum):
    MAP_PRODUCT = "map_product"
    QUARANTINE = "quarantine"
    KEEP_SEPARATE = "keep_separate"


def _sha256(value: str | None, field: str, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if (
        not isinstance(value, str) or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError(f"{field} must be lowercase SHA-256 hex")


@dataclass(frozen=True, slots=True)
class LegacyRowIdentity:
    table_name: str
    table_class: LegacyTableClass
    row_key_hash: str
    row_fingerprint: str
    source_snapshot_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.table_name, str) or not self.table_name.strip():
            raise ValueError("table_name must be non-empty")
        if len(self.table_name) > 128:
            raise ValueError("table_name exceeds maximum length")
        if not isinstance(self.table_class, LegacyTableClass):
            raise TypeError("table_class must be LegacyTableClass")
        _sha256(self.row_key_hash, "row_key_hash")
        _sha256(self.row_fingerprint, "row_fingerprint")
        if not isinstance(self.source_snapshot_id, str) or not self.source_snapshot_id.strip():
            raise ValueError("source_snapshot_id must be non-empty")


@dataclass(frozen=True, slots=True)
class LegacyGenerationMapping:
    legacy_user_id: int
    generation_id: UUID
    generation_no: int
    consent_evidence_ref_hash: str
    decision_ref: str
    verified: bool

    def __post_init__(self) -> None:
        if type(self.legacy_user_id) is not int or self.legacy_user_id <= 0:
            raise ValueError("legacy_user_id must be positive")
        if not isinstance(self.generation_id, UUID):
            raise TypeError("generation_id must be UUID")
        if type(self.generation_no) is not int or self.generation_no <= 0:
            raise ValueError("generation_no must be positive")
        _sha256(self.consent_evidence_ref_hash, "consent_evidence_ref_hash")
        if not isinstance(self.decision_ref, str) or not self.decision_ref.strip():
            raise ValueError("decision_ref must be non-empty")
        if type(self.verified) is not bool:
            raise TypeError("verified must be bool")


@dataclass(frozen=True, slots=True)
class LegacyMigrationDecision:
    row: LegacyRowIdentity
    disposition: LegacyDisposition
    reason_code: str
    generation_id: UUID | None = None
    generation_no: int | None = None
    decision_ref: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.row, LegacyRowIdentity):
            raise TypeError("row must be LegacyRowIdentity")
        if not isinstance(self.disposition, LegacyDisposition):
            raise TypeError("disposition must be LegacyDisposition")
        if not isinstance(self.reason_code, str) or not self.reason_code.strip():
            raise ValueError("reason_code must be non-empty")
        mapped = self.disposition is LegacyDisposition.MAP_PRODUCT
        has_assignment = self.generation_id is not None or self.generation_no is not None
        if mapped != has_assignment:
            raise ValueError("only mapped rows may carry generation assignment")
        if mapped and not isinstance(self.generation_id, UUID):
            raise TypeError("mapped generation_id must be UUID")
        if mapped and (type(self.generation_no) is not int or self.generation_no <= 0):
            raise ValueError("mapped generation_no must be positive")
        if mapped and (not isinstance(self.decision_ref, str) or not self.decision_ref.strip()):
            raise ValueError("mapped rows require an explicit decision_ref")


def classify_legacy_row(
    row: LegacyRowIdentity,
    *,
    legacy_user_id: int | None,
    mapping: LegacyGenerationMapping | None,
    approved_product_tables: frozenset[str],
) -> LegacyMigrationDecision:
    """Map only with explicit verified evidence; otherwise quarantine or separate."""
    if row.table_class in {LegacyTableClass.PAYMENT, LegacyTableClass.OPERATIONAL}:
        return LegacyMigrationDecision(
            row, LegacyDisposition.KEEP_SEPARATE,
            f"{row.table_class.value}_bounded_context",
        )
    if row.table_class is LegacyTableClass.CONSENT_EVIDENCE:
        return LegacyMigrationDecision(
            row, LegacyDisposition.KEEP_SEPARATE,
            "consent_evidence_requires_ledger_migration",
        )
    if row.table_class is LegacyTableClass.MIXED:
        return LegacyMigrationDecision(
            row, LegacyDisposition.QUARANTINE, "mixed_table_requires_split",
        )
    if row.table_name not in approved_product_tables:
        return LegacyMigrationDecision(
            row, LegacyDisposition.QUARANTINE, "table_not_approved_for_backfill",
        )
    if legacy_user_id is None or type(legacy_user_id) is not int or legacy_user_id <= 0:
        return LegacyMigrationDecision(
            row, LegacyDisposition.QUARANTINE, "legacy_owner_missing_or_invalid",
        )
    if mapping is None:
        return LegacyMigrationDecision(
            row, LegacyDisposition.QUARANTINE, "explicit_generation_mapping_missing",
        )
    if not mapping.verified:
        return LegacyMigrationDecision(
            row, LegacyDisposition.QUARANTINE, "mapping_evidence_not_verified",
        )
    if mapping.legacy_user_id != legacy_user_id:
        return LegacyMigrationDecision(
            row, LegacyDisposition.QUARANTINE, "mapping_owner_mismatch",
        )
    return LegacyMigrationDecision(
        row, LegacyDisposition.MAP_PRODUCT, "explicit_verified_mapping",
        generation_id=mapping.generation_id,
        generation_no=mapping.generation_no,
        decision_ref=mapping.decision_ref,
    )


def summarize_legacy_decisions(
    decisions: tuple[LegacyMigrationDecision, ...],
) -> dict[str, int]:
    """Return aggregate-only report; never emits user IDs, row keys or payloads."""
    counts = {item.value: 0 for item in LegacyDisposition}
    for decision in decisions:
        counts[decision.disposition.value] += 1
    counts["total"] = len(decisions)
    return counts
