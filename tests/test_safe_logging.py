import logging

from app.safe_logging import log_exception_safely


def test_safe_exception_logging_omits_exception_message_and_traceback(caplog):
    secret_detail = "private-payload-or-token"
    with caplog.at_level(logging.ERROR):
        try:
            raise RuntimeError(secret_detail)
        except RuntimeError:
            log_exception_safely("Payment operation failed")

    assert "Payment operation failed" in caplog.text
    assert "exception_type=RuntimeError" in caplog.text
    assert secret_detail not in caplog.text
    assert "Traceback" not in caplog.text
