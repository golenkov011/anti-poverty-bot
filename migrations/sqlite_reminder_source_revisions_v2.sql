-- SQLite migration artifact: reminder source revision counters
-- Artifact transition: schema_version 1 -> 2.
-- Migration key: 20261230_002_reminder_source_revisions (manifest metadata).
-- Encoding contract: UTF-8 without BOM, LF line endings. Hash these exact bytes.
-- The migration runner owns the transaction boundary and immutable receipt.
-- Existing rows receive revision 1 through the NOT NULL DEFAULT on each new column.
-- This artifact contains no receipt insert, transaction wrapper, or startup repair.

ALTER TABLE user_reminders
    ADD COLUMN schedule_revision INTEGER NOT NULL DEFAULT 1;

ALTER TABLE task_reminders
    ADD COLUMN schedule_revision INTEGER NOT NULL DEFAULT 1;

ALTER TABLE action_tasks
    ADD COLUMN task_revision INTEGER NOT NULL DEFAULT 1;
