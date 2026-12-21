import pytest

from bot import parse_money


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("50000", 50000.0),
        ("50000,50", 50000.50),
        ("50000.50", 50000.50),
        ("50 000,50", 50000.50),
        ("50\u00a0000,50", 50000.50),
        ("50\u202f000,50", 50000.50),
        (",5", 0.5),
        ("0,01", 0.01),
        ("12,3 руб.", 12.3),
        ("12.30₽", 12.3),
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
