"""Shared lock-order state for capabilities bound to one SQLite UoW."""


class SQLiteTransactionLockOrder:
    """Track the one user fence and optional payment scope acquired in this UoW."""

    __slots__ = ("fence_user_id", "fence_dispatch_blocked", "payment_user_id", "occurrence_id", "occurrence_user_id", "occurrence_operation_id", "pending_operation_id")

    def __init__(self) -> None:
        self.fence_user_id: int | None = None
        self.fence_dispatch_blocked: bool | None = None
        self.payment_user_id: int | None = None
        self.occurrence_id: str | None = None
        self.occurrence_user_id: int | None = None
        self.occurrence_operation_id: str | None = None
        self.pending_operation_id: str | None = None
