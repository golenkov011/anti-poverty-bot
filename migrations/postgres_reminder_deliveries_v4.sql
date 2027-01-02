-- PostgreSQL schema migration: durable reminder occurrence ledger.
-- Generation: G518. Transition: schema version 3 -> 4.
-- Scope: PostgreSQL mapping of the approved SQLite reminder_deliveries contract.
-- No reminder worker or runtime backend is activated by this migration.

CREATE TABLE public.reminder_deliveries (
    occurrence_id UUID NOT NULL PRIMARY KEY,
    delivery_key TEXT NOT NULL UNIQUE
        CHECK (length(delivery_key) BETWEEN 1 AND 256 AND delivery_key = btrim(delivery_key)),
    source_kind TEXT NOT NULL CHECK (source_kind IN ('user', 'task')),
    source_id TEXT NOT NULL
        CHECK (length(source_id) BETWEEN 1 AND 128 AND source_id = btrim(source_id)),
    user_id BIGINT NOT NULL CHECK (user_id > 0),
    scheduled_at TEXT NOT NULL
        CHECK (length(scheduled_at) BETWEEN 20 AND 64 AND scheduled_at = btrim(scheduled_at)),
    schedule_revision BIGINT NOT NULL CHECK (schedule_revision > 0),
    task_revision BIGINT CHECK (task_revision IS NULL OR task_revision > 0),
    external_operation_id UUID UNIQUE,
    occurrence_state TEXT NOT NULL
        CHECK (occurrence_state IN ('active', 'superseded', 'cancelled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (source_kind = 'user' AND source_id = user_id::text AND task_revision IS NULL)
        OR (source_kind = 'task' AND task_revision IS NOT NULL)
    ),
    CONSTRAINT fk_reminder_deliveries_external_operation
        FOREIGN KEY (external_operation_id)
        REFERENCES public.external_operations(operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT
);

CREATE INDEX idx_reminder_deliveries_due_state_scheduled_occurrence
    ON public.reminder_deliveries (occurrence_state, scheduled_at, occurrence_id);

CREATE INDEX idx_reminder_deliveries_user_source_revision
    ON public.reminder_deliveries
       (user_id, source_kind, source_id, schedule_revision, task_revision);

CREATE FUNCTION public.prevent_reminder_occurrence_identity_change()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.occurrence_id IS DISTINCT FROM OLD.occurrence_id
       OR NEW.delivery_key IS DISTINCT FROM OLD.delivery_key
       OR NEW.source_kind IS DISTINCT FROM OLD.source_kind
       OR NEW.source_id IS DISTINCT FROM OLD.source_id
       OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.scheduled_at IS DISTINCT FROM OLD.scheduled_at
       OR NEW.schedule_revision IS DISTINCT FROM OLD.schedule_revision
       OR NEW.task_revision IS DISTINCT FROM OLD.task_revision
       OR (
           OLD.external_operation_id IS NOT NULL
           AND NEW.external_operation_id IS DISTINCT FROM OLD.external_operation_id
       ) THEN
        RAISE EXCEPTION 'reminder occurrence identity is immutable'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_reminder_deliveries_identity_immutable_before_update
BEFORE UPDATE ON public.reminder_deliveries
FOR EACH ROW
EXECUTE FUNCTION public.prevent_reminder_occurrence_identity_change();
