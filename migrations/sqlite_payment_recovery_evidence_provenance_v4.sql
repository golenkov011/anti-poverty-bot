-- G483 O483-01 A: persist only short-lived recovery evidence provenance.
-- Existing confirmations remain unclaimed (NULL provenance) until a fresh claim.
ALTER TABLE payment_recovery_confirmations
    ADD COLUMN evidence_source TEXT;

ALTER TABLE payment_recovery_confirmations
    ADD COLUMN provider_bot_identity TEXT;

ALTER TABLE payment_recovery_confirmations
    ADD COLUMN provider_update_id INTEGER;

CREATE TRIGGER trg_payment_recovery_confirmation_evidence_insert
BEFORE INSERT ON payment_recovery_confirmations
WHEN
    (NEW.status = 'pending' AND (
        NEW.evidence_source IS NOT NULL
        OR NEW.provider_bot_identity IS NOT NULL
        OR NEW.provider_update_id IS NOT NULL
    ))
    OR
    (NEW.status = 'processing' AND NOT (
        (NEW.evidence_source = 'operator_attestation'
            AND NEW.provider_bot_identity IS NULL
            AND NEW.provider_update_id IS NULL)
        OR
        (NEW.evidence_source = 'provider_receipt'
            AND NEW.provider_bot_identity IS NOT NULL
            AND length(trim(NEW.provider_bot_identity)) BETWEEN 1 AND 80
            AND NEW.provider_update_id IS NOT NULL
            AND NEW.provider_update_id >= 0)
    ))
BEGIN
    SELECT RAISE(ABORT, 'invalid payment recovery evidence provenance');
END;

CREATE TRIGGER trg_payment_recovery_confirmation_evidence_update
BEFORE UPDATE OF evidence_source, provider_bot_identity, provider_update_id, status
ON payment_recovery_confirmations
WHEN NOT (
    (NEW.status = 'pending'
        AND NEW.evidence_source IS NULL
        AND NEW.provider_bot_identity IS NULL
        AND NEW.provider_update_id IS NULL)
    OR
    (OLD.status = 'pending' AND NEW.status = 'processing' AND (
        (NEW.evidence_source = 'operator_attestation'
            AND NEW.provider_bot_identity IS NULL
            AND NEW.provider_update_id IS NULL)
        OR
        (NEW.evidence_source = 'provider_receipt'
            AND NEW.provider_bot_identity IS NOT NULL
            AND length(trim(NEW.provider_bot_identity)) BETWEEN 1 AND 80
            AND NEW.provider_update_id IS NOT NULL
            AND NEW.provider_update_id >= 0)
    ))
    OR
    (NEW.status = 'processing'
        AND NEW.evidence_source IS OLD.evidence_source
        AND NEW.provider_bot_identity IS OLD.provider_bot_identity
        AND NEW.provider_update_id IS OLD.provider_update_id)
)
BEGIN
    SELECT RAISE(ABORT, 'payment recovery evidence provenance is immutable');
END;
