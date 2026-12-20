"""Amount parsing and formatting, text folding, dates."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from financeproject.core.dates import (
    EARLY_DAYS,
    add_months,
    business_days,
    month_end,
    month_label,
    months_between,
    nearest_on_day,
    on_day,
    paid_for,
    parse_date,
    parse_month,
    sample_dates,
    usual_day,
)
from financeproject.core.money import (
    check_decimals,
    format_amount,
    infer_decimal_separator,
    is_ambiguous_amount,
    parse_decimal,
    set_number_format,
    typed_amount,
)
from financeproject.core.text import fold
from financeproject.errors import AmountError, DateError


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1234.56", "1234.56"),
        ("1.234,56", "1234.56"),
        ("1,234.56", "1234.56"),
        ("1234,56", "1234.56"),
        ("-450", "-450"),
        ("(12,5)", "-12.5"),
        ("1.234.567", "1234567"),
        ("1,234,567", "1234567"),
        ("₺ 1.234,50", "1234.50"),
        ("1 234,50 TL", "1234.50"),
        ("450-", "-450"),
        ("+7", "7"),
        (".5", "0.5"),
        ("1.234", "1.234"),
        ("USD", None),
    ],
)
def test_parse_decimal_formats(text, expected):
    if expected is None:
        with pytest.raises(AmountError):
            parse_decimal(text)
    else:
        assert parse_decimal(text) == Decimal(expected)


def test_parse_decimal_with_explicit_separator():
    assert parse_decimal("1.234", decimal_sep=",") == Decimal(1234)
    assert parse_decimal("1.234,5", decimal_sep=",") == Decimal("1234.5")
    assert parse_decimal("1,234.5", decimal_sep=".") == Decimal("1234.5")


@pytest.mark.parametrize("bad", ["", "abc", "1,2,3.4.5", "1e5", "--", "TL", "1,2,3", "12.10.2026", "1.23.456", "1.2345,6", "1,234.567,8"])
def test_parse_decimal_rejects(bad):
    with pytest.raises(AmountError):
        parse_decimal(bad)


def test_a_thousands_separator_separates_thousands():
    """``12.50`` in a file whose decimal separator is the comma was read as 1250, and a date as twelve million."""
    for text, sep in (("12.50", ","), ("1,5", "."), ("1234.567", ","), ("1.234.56", ","), ("1,23,456.7", ".")):
        with pytest.raises(AmountError, match="does not separate thousands"):
            parse_decimal(text, decimal_sep=sep)
    assert parse_decimal("12.345.678,9", decimal_sep=",") == Decimal("12345678.9")
    assert parse_decimal("1234,56", decimal_sep=",") == Decimal("1234.56") and parse_decimal("12.50", decimal_sep=".") == Decimal("12.5")


def test_an_amount_as_it_is_typed():
    """One separator and three digits: what the number format in use makes of it, never a silent factor of a thousand."""
    try:
        for style, thousand, point in (("1,234.56", "1,250", "12.345"), ("1.234,56", "1.250", "12,345")):
            set_number_format(style)
            assert typed_amount(thousand) == 1250 and typed_amount("-" + thousand) == -1250
            assert typed_amount(point) == Decimal("12.345")  # grams of gold
            assert typed_amount("125,50") == typed_amount("125.50") == Decimal("125.5")
            assert typed_amount("1.234,56") == typed_amount("1,234.56") == Decimal("1234.56")
            assert typed_amount("0.125") == typed_amount("0,125") == Decimal("0.125")
            assert typed_amount("1234.500") == typed_amount("1234,500") == Decimal("1234.5")  # no thousands in it
            assert typed_amount("10000") == 10000 and typed_amount(f" {thousand} TL ") == 1250
            other = thousand.translate(str.maketrans(",.", ".,"))
            for text, readings in ((other, "1.25 or 1250"), (other.replace("1", "10").replace("250", "000"), "10 or 10000")):
                with pytest.raises(AmountError, match=f"can mean {readings}: write one of them"):
                    typed_amount(text)
    finally:
        set_number_format("1,234.56")


def test_parse_decimal_refuses_floats_and_bools():
    with pytest.raises(AmountError):
        parse_decimal(1.5)
    with pytest.raises(AmountError):
        parse_decimal(True)
    assert parse_decimal(7) == Decimal(7)


def test_infer_decimal_separator_from_a_column():
    assert infer_decimal_separator(["-450,00", "65.000,00", "12"]) == ","
    assert infer_decimal_separator(["-450.00", "65,000.00"]) == "."
    assert infer_decimal_separator(["1.234.567"]) == ","  # dots group thousands
    assert infer_decimal_separator(["12,5"]) == ","
    assert infer_decimal_separator(["1.234", "-450"]) is None  # undecided
    assert is_ambiguous_amount("1.234") and is_ambiguous_amount("-1,500")
    assert not is_ambiguous_amount("1.23") and not is_ambiguous_amount("1.234,5")
    assert not is_ambiguous_amount("0.125") and not is_ambiguous_amount("1234.500")  # no thousands start like these
    assert infer_decimal_separator(["1.234", "0.125"]) == "." and infer_decimal_separator(["1,234", "1234,500"]) == ","
    with pytest.raises(AmountError):
        infer_decimal_separator(["1.234,56", "1,234.56"])


def test_format_amount_both_styles():
    assert format_amount(Decimal("1234567.891")) == "1,234,567.89"
    assert format_amount(Decimal("-1234.5")) == "-1,234.50"
    assert format_amount(Decimal("0.005")) == "0.01"  # half up
    assert format_amount(Decimal("1234.5"), 0) == "1,235"
    assert format_amount(Decimal("1"), sign=True) == "+1.00"
    assert format_amount(None) == "—"
    assert format_amount(float("nan")) == "—"  # missing values in report tables
    assert format_amount(2.5, 1) == "2.5"
    set_number_format("1.234,56")
    assert format_amount(Decimal("1234567.891")) == "1.234.567,89"
    assert format_amount(Decimal("-1234.5")) == "-1.234,50"
    with pytest.raises(AmountError):
        set_number_format("1 234,56")


def test_check_decimals():
    check_decimals(Decimal("1.20"), 1)
    check_decimals(Decimal("5"), 0)
    with pytest.raises(AmountError):
        check_decimals(Decimal("1.234"), 2)


def test_fold_ignores_case_and_turkish_letters():
    assert fold("GIDA:Market") == fold("Gıda:market") == "gida:market"
    assert fold("İSTANBUL") == fold("istanbul") == "istanbul"
    assert fold("  Ödeme   Şubesi ") == "odeme subesi"
    assert fold("Çağrı") == "cagri"
    assert fold("Café") == "cafe"


def test_parse_date_variants():
    today = date(2026, 10, 9)
    assert parse_date("2026-10-09") == today
    assert parse_date("09.10.2026") == today
    assert parse_date("9/10/2026") == today  # day first
    assert parse_date("today", today) == today
    assert parse_date("Yesterday", today) == date(2026, 10, 8)
    with pytest.raises(DateError):
        parse_date("2026-02-30")
    with pytest.raises(DateError):
        parse_date("tomorrow morning")


def test_month_helpers():
    assert add_months(date(2026, 11, 1), 3) == date(2027, 2, 1)
    assert add_months(date(2026, 1, 31), -1) == date(2025, 12, 1)
    assert month_end(date(2028, 2, 10)) == date(2028, 2, 29)
    assert months_between(date(2025, 11, 5), date(2026, 2, 1)) == 3
    assert parse_month("2026-9") == parse_month("09-2026") == date(2026, 9, 1)
    assert month_label(date(2026, 9, 1)) == "September 2026"
    with pytest.raises(DateError):
        parse_month("2026-13")


def test_business_days_skip_weekends():
    days = list(business_days(date(2026, 10, 1), date(2026, 10, 9)))
    assert days == [date(2026, 10, d) for d in (1, 2, 5, 6, 7, 8, 9)]


def test_sample_dates():
    assert sample_dates(date(2026, 1, 15), date(2026, 3, 10)) == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 10),
    ]
    assert sample_dates(date(2026, 1, 1), date(2026, 3, 31)) == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
    ]
    weekly = sample_dates(date(2026, 10, 1), date(2026, 10, 20), "week")
    assert weekly == [date(2026, 10, 4), date(2026, 10, 11), date(2026, 10, 18), date(2026, 10, 20)]
    assert len(sample_dates(date(2026, 10, 1), date(2026, 10, 3), "day")) == 3
    assert sample_dates(date(2026, 10, 3), date(2026, 10, 1)) == []
    with pytest.raises(DateError):
        sample_dates(date(2026, 1, 1), date(2026, 2, 1), "year")


def test_a_day_of_the_month_and_the_nearest_one():
    assert on_day(date(2027, 2, 9), 31) == date(2027, 2, 28)
    assert on_day(date(2028, 2, 9), 31) == date(2028, 2, 29)
    assert on_day(date(2026, 4, 30), 15) == date(2026, 4, 15)
    assert nearest_on_day(1, date(2026, 3, 31)) == date(2026, 4, 1)
    assert nearest_on_day(30, date(2026, 3, 1)) == date(2026, 2, 28)
    assert nearest_on_day(15, date(2026, 3, 31)) == date(2026, 4, 15)  # 15 days away; the one before is 16
    assert nearest_on_day(1, date(2026, 1, 16)) == date(2026, 1, 1)  # the 1st of February is 16 days away


def test_the_usual_day_is_counted_across_the_end_of_the_month():
    def day(*dates):
        return usual_day([date(2026, m, d) for m, d in dates])

    assert day((1, 3), (2, 5), (3, 4), (4, 4)) == 4
    assert day((1, 15), (2, 15), (3, 15)) == 15
    # the numbers 1, 1 and 31, and 31, 28 and 1: their middle is a day nobody paid on, or the wrong month's
    assert day((2, 1), (3, 1), (3, 31)) == 1
    assert day((1, 31), (2, 28), (4, 1)) == 31
    assert day((1, 31), (2, 28), (3, 31)) == 31 and day((1, 31), (2, 28)) == 31
    assert day((3, 30), (4, 30), (5, 30)) == 30 and day((1, 30), (2, 28), (3, 30)) == 30
    assert day((2, 27), (3, 2), (4, 1)) == 1
    assert day((7, 12)) == 12
    assert usual_day([date(2026, 3, 9), date(2026, 1, 1), date(2026, 2, 1), date(2025, 12, 1)]) == 1  # the last three


def test_the_due_day_a_payment_is_for():
    assert paid_for(1, date(2026, 3, 31)) == date(2026, 4, 1)  # a day early
    assert paid_for(1, date(2026, 4, 2)) == date(2026, 4, 1)
    assert paid_for(31, date(2026, 4, 1)) == date(2026, 3, 31)  # a day late
    assert paid_for(31, date(2026, 2, 28)) == date(2026, 2, 28)
    assert paid_for(15, date(2026, 5, 5)) == date(2026, 5, 15)  # ten days early is early
    assert paid_for(15, date(2026, 5, 4)) == date(2026, 4, 15)  # eleven is the month before's, late


@given(st.integers(1, 31), st.dates(min_value=date(2020, 1, 1), max_value=date(2035, 12, 31)))
@settings(max_examples=300, deadline=None)
def test_a_payment_is_for_the_last_due_day_it_can_be_for(day, on):
    due = paid_for(day, on)
    assert due == on_day(due, day) and due <= on + timedelta(days=EARLY_DAYS) < on_day(add_months(due, 1), day)
    near = nearest_on_day(day, on)
    assert abs((near - on).days) <= 16 and near == on_day(near, day)
