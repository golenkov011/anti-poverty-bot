-- WP533: persist the second-stage reconciliation lifecycle for processed cancellations.
-- Existing processed canceled receipts are queued so the crash window is recoverable.
ALTER TABLE telegram_subscription_update_inbox
    ADD COLUMN cancellation_reconciliation_status TEXT NOT NULL DEFAULT 'not_applicable'
    CHECK (cancellation_reconciliation_status IN (
        'not_applicable', 'pending', 'completed', 'needs_review'
    ));

ALTER TABLE telegram_subscription_update_inbox
    ADD COLUMN cancellation_reconciliation_reason TEXT
    CHECK (
        cancellation_reconciliation_reason IS NULL
        OR cancellation_reconciliation_reason IN (
            'receipt_mismatch',
            'receipt_not_processed_canceled',
            'receipt_missing_chain_sequence',
            'receipt_hmac_key_unavailable',
            'chain_mismatch',
            'earlier_receipt_key_unavailable',
            'earlier_receipt_pending',
            'local_cancellation_not_confirmed',
            'no_matching_cancellation_operation',
            'operation_identity_mismatch',
            'operation_not_reconcilable',
            'identity_alias_conflict'
        )
    );

UPDATE telegram_subscription_update_inbox
SET cancellation_reconciliation_status='pending'
WHERE status='processed' AND state='canceled';

CREATE INDEX idx_telegram_subscription_update_canceled_reconciliation_pending
    ON telegram_subscription_update_inbox
        (received_at, user_id, bot_identity, update_id)
    WHERE status='processed'
      AND state='canceled'
      AND cancellation_reconciliation_status='pending';
