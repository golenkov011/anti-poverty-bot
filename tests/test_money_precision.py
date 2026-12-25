import pytest

from bot import format_amount, format_kopecks, format_months, format_percent, parse_money


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("50000", 5_000_000),
        ("50000,50", 5_000_050),
        ("50000.50", 5_000_050),
        ("50 000,50", 5_000_050),
        ("50\u00a0000,50", 5_000_050),
        ("50\u202f000,50", 5_000_050),
        (",5", 50),
        ("0,01", 1),
        ("12,3 руб.", 1_230),
        ("12.30₽", 1_230),
        ("90000000000000000", 9_000_000_000_000_000_000),
    ],
)
def test_parse_money_accepts_rubles_with_up_to_two_decimal_places(raw, expected):
    assert parse_money(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "1,001",
        "1.001",
        "1,0001",
        "50000,999",
        "1,",
        "1.",
        "1 00,50",
        "1 0000",
        "-1",
        "NaN",
        "Infinity",
        "9" * 400,
        "90000000000000000,01",
        "",
    ],
)
def test_parse_money_rejects_invalid_or_sub_kopeck_amounts(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


def test_parse_money_does_not_round_sub_kopeck_values():
    for raw in ("1,001", "1.009", "0,001"):
        with pytest.raises(ValueError):
            parse_money(raw)



@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1000, "1 000"),
        (1000.5, "1 000,5"),
        (0.01, "0,01"),
        (1.005, "1,01"),
        (1.004, "1"),
    ],
)
def test_format_amount_uses_decimal_half_up_rounding(value, expected):
    assert format_amount(value) == expected


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [
        (0.144, "14%"),
        (0.145, "15%"),
        (0.155, "16%"),
        (0.5, "50%"),
    ],
)
def test_format_percent_uses_half_up_rounding(ratio, expected):
    assert format_percent(ratio) == expected


@pytest.mark.parametrize(
    ("months", "expected"),
    [
        (0.04, "0.0"),
        (0.05, "0.1"),
        (1.25, "1.3"),
        (2.24, "2.2"),
    ],
)
def test_format_months_uses_half_up_rounding(months, expected):
    assert format_months(months) == expected



def test_model_exposes_integer_kopecks_as_canonical_money_fields():
    from dataclasses import asdict

    from models import UserAnswers

    answers = UserAnswers(user_id=99, income=12_345.67)

    assert answers.income_kopecks == 1_234_567
    assert asdict(answers)["income_kopecks"] == 1_234_567
    assert "income" not in asdict(answers)


def test_model_rejects_sub_kopeck_and_text_compatibility_values():
    from models import UserAnswers

    with pytest.raises(ValueError):
        UserAnswers(user_id=100, income=1.001)
    with pytest.raises(ValueError):
        UserAnswers(user_id=101, income="1000")



@pytest.mark.parametrize(
    ("kopecks", "expected"),
    [
        (0, "0"),
        (1, "0,01"),
        (10, "0,1"),
        (123_456_789, "1 234 567,89"),
        (-1, "-0,01"),
    ],
)
def test_format_kopecks_formats_integer_minor_units(kopecks, expected):
    assert format_kopecks(kopecks) == expected



def test_model_accepts_exact_bigint_limit_and_rejects_one_kopeck_over():
    from decimal import Decimal
    from models import MAX_MONEY_KOPECKS, UserAnswers

    maximum = UserAnswers(
        user_id=102,
        income=Decimal("90000000000000000.00"),
    )
    assert maximum.income_kopecks == MAX_MONEY_KOPECKS

    with pytest.raises(ValueError, match="supported database range"):
        UserAnswers(
            user_id=103,
            income=Decimal("90000000000000000.01"),
        )
