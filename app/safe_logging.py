"""Logging helpers that avoid serializing exception messages or tracebacks."""
import logging
import sys


def log_exception_safely(message: str, *, logger=None) -> None:
    """Log the active exception type without its message, traceback or locals."""
    active_exception = sys.exc_info()[1]
    exception_type = type(active_exception).__name__ if active_exception is not None else "Unknown"
    (logger or logging.getLogger(__name__)).error(
        "%s (exception_type=%s)",
        message,
        exception_type,
    )
