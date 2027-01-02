import pytest

from transaction_uow import TransactionPurpose, validate_transaction_request


def test_user_data_is_write_only_and_cannot_be_requested_read_only():
    validate_transaction_request(purpose=TransactionPurpose.USER_DATA, write=True)

    with pytest.raises(ValueError, match="requires a write-capable transaction"):
        validate_transaction_request(purpose=TransactionPurpose.USER_DATA, write=False)


def test_user_data_purpose_does_not_expand_generic_payment_purposes():
    from transaction_uow import validate_payment_transaction_purpose

    with pytest.raises(ValueError, match="does not accept READINESS"):
        validate_payment_transaction_purpose(TransactionPurpose.USER_DATA)
