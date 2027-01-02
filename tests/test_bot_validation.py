import pytest

from bot import parse_money


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("50000", 5_000_000),
        ("50 000", 5_000_000),
        ("1 234 567,89", 123_456_789),
        ("50\u00a0000", 5_000_000),
        ("50\u202f000", 5_000_000),
        ("12 500,75 ₽", 1_250_075),
        ("12 500 руб", 1_250_000),
        ("12 500,75 руб.", 1_250_075),
        ("0", 0),
        (".5", 50),
    ],
)
def test_parse_money_accepts_common_russian_formats(raw, expected):
    assert parse_money(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "-1",
        "NaN",
        "inf",
        "-inf",
        "1 000,00,50",
        "1 2",
        "1 2 3",
        "12 34",
        "1234 567",
        "1  000",
        "1руб2",
        "1_000",
        "1e3",
        "1.000,50",
        "100 руб ₽",
        "abc",
    ],
)
def test_parse_money_rejects_invalid_or_negative_values(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


@pytest.mark.parametrize("raw", [None, 50_000, [], {}])
def test_parse_money_rejects_non_text_values(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


def test_format_percent_handles_extremely_large_finite_ratio():
    from bot import format_percent

    formatted = format_percent(1e300)

    assert formatted.endswith("%")
    assert "inf" not in formatted.lower()
    assert "e+" not in formatted.lower()
