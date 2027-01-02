-- PostgreSQL schema migration: USER_DATA source revision counters.
-- Generation: G517.
-- Transition: schema version 2 -> 3.
-- Scope: add the three revision counters approved by O480-03 and mapped by G510.
-- Existing rows receive revision 1, matching the SQLite source migration.
-- This migration does not enable PostgreSQL runtime support.

ALTER TABLE public.action_tasks
    ADD COLUMN task_revision BIGINT NOT NULL DEFAULT 1;

ALTER TABLE public.action_tasks
    ADD CONSTRAINT ck_action_tasks_task_revision_positive
    CHECK (task_revision >= 1);

ALTER TABLE public.task_reminders
    ADD COLUMN schedule_revision BIGINT NOT NULL DEFAULT 1;

ALTER TABLE public.task_reminders
    ADD CONSTRAINT ck_task_reminders_schedule_revision_positive
    CHECK (schedule_revision >= 1);

ALTER TABLE public.user_reminders
    ADD COLUMN schedule_revision BIGINT NOT NULL DEFAULT 1;

ALTER TABLE public.user_reminders
    ADD CONSTRAINT ck_user_reminders_schedule_revision_positive
    CHECK (schedule_revision >= 1);
