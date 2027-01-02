-- G484 O484-01 A: create the durable Telegram subscription-update inbox schema.
-- No raw invoice payload is stored; only keyed digests and bounded receipt metadata.
CREATE TABLE telegram_subscription_update_inbox (
    bot_identity TEXT NOT NULL
        CHECK (length(trim(bot_identity)) BETWEEN 1 AND 80),
    update_id INTEGER NOT NULL
        CHECK (typeof(update_id) = 'integer' AND update_id >= 0),
    user_id INTEGER NOT NULL
        CHECK (typeof(user_id) = 'integer' AND user_id > 0),
    payload_digest TEXT NOT NULL
        CHECK (length(payload_digest) = 64 AND payload_digest NOT GLOB '*[^0-9a-f]*'),
    digest_algorithm_version TEXT NOT NULL
        CHECK (digest_algorithm_version = 'hmac-sha256-v1'),
    digest_key_version TEXT NOT NULL
        CHECK (length(trim(digest_key_version)) BETWEEN 1 AND 80),
    state TEXT NOT NULL
        CHECK (state IN ('active', 'canceled', 'failed')),
    received_at TEXT NOT NULL
        CHECK (length(trim(received_at)) > 0),
    status TEXT NOT NULL DEFAULT 'received'
        CHECK (status IN ('received', 'processed', 'needs_review')),
    chain_initial_charge_id TEXT
        CHECK (chain_initial_charge_id IS NULL OR length(trim(chain_initial_charge_id)) > 0),
    sequence_epoch INTEGER
        CHECK (sequence_epoch IS NULL OR (typeof(sequence_epoch) = 'integer' AND sequence_epoch > 0)),
    failure_reason TEXT,
    processed_at TEXT,
    PRIMARY KEY (bot_identity, update_id),
    CHECK (
        (status = 'received' AND processed_at IS NULL)
        OR (status = 'processed' AND processed_at IS NOT NULL)
        OR status = 'needs_review'
    )
);

CREATE TABLE telegram_subscription_update_conflicts (
    bot_identity TEXT NOT NULL
        CHECK (length(trim(bot_identity)) BETWEEN 1 AND 80),
    update_id INTEGER NOT NULL
        CHECK (typeof(update_id) = 'integer' AND update_id >= 0),
    user_id INTEGER NOT NULL
        CHECK (typeof(user_id) = 'integer' AND user_id > 0),
    incoming_fingerprint TEXT NOT NULL
        CHECK (length(incoming_fingerprint) = 64 AND incoming_fingerprint NOT GLOB '*[^0-9a-f]*'),
    received_at TEXT NOT NULL
        CHECK (length(trim(received_at)) > 0),
    PRIMARY KEY (bot_identity, update_id, incoming_fingerprint)
);

CREATE INDEX idx_telegram_subscription_update_inbox_user_status_received_update
    ON telegram_subscription_update_inbox (user_id, status, received_at, update_id);

CREATE INDEX idx_telegram_subscription_update_inbox_bot_user_received_update
    ON telegram_subscription_update_inbox (bot_identity, user_id, received_at, update_id);

CREATE INDEX idx_telegram_subscription_update_conflicts_bot_user_update
    ON telegram_subscription_update_conflicts (bot_identity, user_id, update_id);
