import pytest

from scripts.migrate_sqlite_to_postgres import (
    MigrationError,
    validate_progress_row,
    validate_user_row,
)


def valid_user():
    return {
        "user_id": 123,
        "income": 50000.5,
        "essential_expenses": 20000,
        "discretionary_expenses": 5000,
        "debt_payment": 7000,
        "savings": 15000,
        "has_overdue": 0,
        "tracks_expenses": 1,
        "has_budget": 1,
        "impulse_spending": 0,
        "income_stability": "нестабильный",
        "current_step": "complete",
    }


def test_validate_user_row_converts_sqlite_flags_to_booleans():
    result = validate_user_row(valid_user())

    assert result[0] == 123
    assert result[1] == 50000.5
    assert result[6:10] == (False, True, True, False)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("income", -1),
        ("income", float("inf")),
        ("income", True),
        ("income", 10 ** 1000),
        ("has_overdue", 2),
        ("income_stability", "sometimes"),
        ("current_step", ""),
        ("user_id", True),
    ],
)
def test_validate_user_row_rejects_invalid_values(field, value):
    row = valid_user()
    row[field] = value

    with pytest.raises(MigrationError):
        validate_user_row(row)


def test_validate_progress_row_checks_json_and_user_id():
    row = {
        "user_id": 123,
        "answers_json": (
            '{"user_id":123,"income":50000,"essential_expenses":20000,'
            '"discretionary_expenses":5000,"debt_payment":7000,"savings":15000,'
            '"has_overdue":false,"tracks_expenses":true,"has_budget":true,'
            '"impulse_spending":false,"income_stability":"нестабильный"}'
        ),
        "current_step": "debt",
    }

    assert validate_progress_row(row) == (123, row["answers_json"], "debt")


@pytest.mark.parametrize(
    ("payload", "step"),
    [
        ("{broken", "debt"),
        ('{"user_id":456}', "debt"),
        ('{"user_id":123}', ""),
        ('{"user_id":123}', "unknown-step"),
    ],
)
def test_validate_progress_row_rejects_corrupt_or_mismatched_data(payload, step):
    row = {"user_id": 123, "answers_json": payload, "current_step": step}

    with pytest.raises(MigrationError):
        validate_progress_row(row)
