import pytest

from bot import parse_money


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("50000", 50_000.0),
        ("50 000", 50_000.0),
        ("1 234 567,89", 1_234_567.89),
        ("50\u00a0000", 50_000.0),
        ("50\u202f000", 50_000.0),
        ("12 500,75 ₽", 12_500.75),
        ("12 500 руб", 12_500.0),
        ("12 500,75 руб.", 12_500.75),
        ("0", 0.0),
        (".5", 0.5),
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
