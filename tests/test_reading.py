"""Checking a statement somebody read: against its own balances and totals, and against the text of its PDF."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
import reading_bench as bench
from hypothesis import given, settings
from hypothesis import strategies as st

from financeproject.core.reading import out_of_order, read
from financeproject.errors import FinanceError
from financeproject.ingest.banks import read_statement
from financeproject.ingest.pdfcheck import (
    AMOUNT,
    BALANCE,
    DATE,
    DESCRIPTION,
    amounts_in,
    check_pdf,
    look_up,
    pdf_rows,
    rows_of,
)
from financeproject.ingest.statement import StatementLine

D = Decimal
cents = st.integers(-10**7, 10**7).filter(bool).map(lambda n: Decimal(n).scaleb(-2))


# --------------------------------------------------------------------------- balances and totals


@settings(max_examples=150)
@given(st.lists(cents, min_size=1, max_size=12), cents, st.data())
def test_figures_that_agree_confirm_and_a_misread_amount_never_passes(amounts, opening, data):
    balances = [opening + sum(amounts[: k + 1]) for k in range(len(amounts))]
    kept = [b if data.draw(st.booleans()) else None for b in balances]
    r = read(amounts, kept, opening, balances[-1], sum(a for a in amounts if a < 0), sum(a for a in amounts if a > 0))
    assert r.ok and r.confirmed == frozenset(range(len(amounts))) and not r.gaps
    k = data.draw(st.integers(0, len(amounts) - 1))
    off = data.draw(cents)
    wrong = [*amounts[:k], amounts[k] + off, *amounts[k + 1:]]
    bad = read(wrong, kept, opening, balances[-1])
    (gap,) = bad.gaps
    assert gap.first <= k <= gap.last and gap.difference == off and k not in bad.confirmed
    assert bad.misread_balance(gap) is None
    # a line left out is a gap of its amount too
    if len(amounts) > 1:
        (gap,) = read(amounts[:k] + amounts[k + 1:], kept[:k] + kept[k + 1:] if k < len(amounts) - 1 else kept[:k], opening, balances[-1]).gaps
        assert gap.difference == -amounts[k]


def test_a_misread_balance_is_told_from_a_misread_amount():
    amounts = [D(-100), D(-50), D(200), D(-30)]
    balances = [D(900), D(850), D(1050), D(1020)]
    assert read(amounts, balances, D(1000)).ok
    r = read(amounts, [D(900), D(580), D(1050), D(1020)], D(1000))  # 850 read as 580
    first, second = r.gaps
    assert (first.first, first.last, first.difference) == (1, 1, D(270)) and second.difference == D(-270)
    assert r.misread_balance(first) == r.misread_balance(second) == 1
    assert r.confirmed == r.pinned == frozenset({0, 3})
    r = read([D(-100), D(-50), D(20), D(-30)], balances, D(1000))  # 200 read as 20
    (gap,) = r.gaps
    assert gap.first == gap.last == 2 and r.misread_balance(gap) is None


def test_totals_confirm_a_side_and_nothing_confirms_nothing():
    r = read([D(-100), D(40), D(-50)], [None] * 3, out_total=D(-150))
    assert r.ok and r.confirmed == frozenset({0, 2}) and not r.pinned  # the two could be exchanged
    r = read([D(-100), D(40), D(-50)], [None] * 3, out_total=D(-160), in_total=D(40))
    assert not r.ok and not r.out_agrees and r.in_agrees and r.confirmed == frozenset({1})
    assert read([D(-100)], [None]).ok and not read([D(-100)], [None]).confirmed
    assert not read([D(-100)], [D(900)], None, D(800)).ok  # two balances for one place
    assert read([D(-100)], [None], D(1000), D(900)).confirmed == frozenset({0})
    assert not read([D(-100)], [None], D(1000), D(950)).ok


def test_dates_out_of_order():
    assert out_of_order([1, 2, 2, 3]) == [] and out_of_order([]) == []
    assert out_of_order([1, 2, 9, 3, 4]) == [2] and out_of_order([5, 1, 2, 3]) == [0]
    assert len(out_of_order([1, 2, 3, 1, 2, 3])) == 2


# --------------------------------------------------------------------------- numbers and dates in a text


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("12.11.2026 market -1.234,56 tl 10.000,00", ["1234.56", "10000.00"]),
        ("11/12/2026 store 1,234.56 9,999.10-", ["1234.56", "9999.10"]),
        ("3 345,67", ["3345.67", "345.67"]), ("12 345,67", ["12345.67", "345.67"]), ("1 234 567,89", ["1234567.89", "567.89"]),
        ("(1.250,00)", ["1250.00"]), ("tl1.250,00", ["1250.00"]), ("no 0555 123 45 67", []), ("%49,5", []),
        ("2.500 tl 40 usd 12.11.2026", ["2500", "40"]), ("2026-11-12 12.11.26", []), ("0,10 7,00", ["0.10", "7.00"]),
        ("saat 14:35 ref 1234567", []),
    ],
)
def test_the_amounts_in_a_row(text, values):
    assert amounts_in(text) == {D(v) for v in values}


def test_grams_have_more_decimals():
    assert amounts_in("alis 12,3456 gr 48.500,00", 4) == {D("12.3456"), D("48500.00")}


def test_the_dates_in_a_row():
    def days(*rows):
        return [sorted(r.days, key=str) for r in rows_of(rows)]

    assert days("12.11.2026", "12/11/26 ", "2026-11-12", "12 Kas 2026", "12 KASIM", "12-Nov-2026") == [
        [(2026, 11, 12)], [(2026, 11, 12)], [(2026, 11, 12)], [(2026, 11, 12)], [(None, 11, 12)], [(2026, 11, 12)],
    ]
    # the days over 12 tell which part is the month
    assert days("11/12/2026", "11/25/2026") == [[(2026, 11, 12)], [(2026, 11, 25)]]
    assert days("11/12/2026", "25/11/2026") == [[(2026, 12, 11)], [(2026, 11, 25)]]
    assert days("99.99.2026", "31.02.2026", "5 marka") == [[], [], []]


# --------------------------------------------------------------------------- lines in a text


def statement(n: int = 40, seed: int = 1) -> tuple[Decimal, list[StatementLine]]:
    """Made-up lines, oldest first, and the balance before them."""
    r = random.Random(seed)
    opening = balance = D("18250.75")
    on, lines = date(2026, 9, 28), []
    for _ in range(n):
        on += timedelta(days=r.choice([0, 0, 1, 2]))
        amount = Decimal(r.randint(500, 400000)).scaleb(-2) * (-1 if r.random() < 0.85 else 4)
        balance += amount
        lines.append(StatementLine(on, f"SHOP {r.randint(1, 30)} CITY", amount, balance))
    return opening, lines


def printed(value: Decimal) -> str:
    return f"{value:,.2f}".translate(str.maketrans(",.", ".,"))


def text_of(lines: list[StatementLine], opening: Decimal) -> list[str]:
    head = [f"Dönem: {lines[0].date:%d.%m.%Y} - {lines[-1].date:%d.%m.%Y}   Devir {printed(opening)}", "Tarih Açıklama Tutar Bakiye"]
    return head + [f"{x.date:%d.%m.%Y}   {x.description}   {printed(x.amount)} TL   {printed(x.balance)}" for x in lines]


def test_the_lines_are_found_in_their_rows():
    opening, lines = statement()
    rows = rows_of(text_of(lines, opening))
    check = look_up(lines, rows, {"opening": opening, "closing": lines[-1].balance})
    assert check.ok and check.found == 40 and check.left == () and check.figures == ()
    # a figure that was made up is not there
    check = look_up(lines, rows, {"opening": opening + 1})
    assert not check.ok and check.figures == ("opening",) and len(check.left) == 1  # the row of the period
    # a line left out is a row that is no line's
    check = look_up(lines[:7] + lines[8:], rows, {"opening": opening})
    assert check.found == 39 and check.left == (f"{lines[7].date:%d.%m.%Y} {lines[7].description} {printed(lines[7].amount)} TL {printed(lines[7].balance)}",)


def test_what_was_misread_is_told():
    opening, lines = statement()
    rows = rows_of(text_of(lines, opening))

    def misread(k: int, **changes):
        return look_up([*lines[:k], replace(lines[k], **changes), *lines[k + 1:]], rows).missing[k]

    assert misread(5, amount=lines[5].amount + D("0.10")) == (AMOUNT,)
    assert misread(5, balance=lines[5].balance + D("0.10")) == (BALANCE,)
    assert misread(5, date=lines[5].date + timedelta(days=40)) == (DATE,)
    assert misread(5, amount=D("1.11"), balance=D("2.22")) == (AMOUNT, BALANCE)
    assert misread(5) == ()


def test_a_date_that_stands_below_its_amount_in_every_line():
    _, lines = statement(12, seed=3)
    text = []
    for x in lines:
        text += [f"{printed(-x.amount)} TL", x.description, f"{x.date.day} {'Eylül' if x.date.month == 9 else 'Ekim'}", "2026"]
    check = look_up([StatementLine(x.date, x.description, x.amount) for x in lines], rows_of(text))
    assert check.ok
    moved = [StatementLine(x.date + timedelta(days=100), x.description, x.amount) for x in lines[:1]]
    check = look_up(moved + [StatementLine(x.date, x.description, x.amount) for x in lines[1:]], rows_of(text))
    assert check.missing[0] == (DATE,) and check.found == 11


HOUSEHOLD = [
    StatementLine(date(2026, 10, 2), "BAKERY 14 ISTANBUL", D("-85")), StatementLine(date(2026, 10, 2), "PHARMACY 7 ISTANBUL", D("-240.5")),
    StatementLine(date(2026, 10, 2), "FUEL 31 ISTANBUL", D("-1900")), StatementLine(date(2026, 10, 3), "CINEMA 2 ISTANBUL", D("-320")),
    StatementLine(date(2026, 10, 5), "MARKET 9 ISTANBUL", D("-1250.4")), StatementLine(date(2026, 10, 5), "CAFE 5 ISTANBUL", D("-110")),
]
PERIOD = "Dönem 01.10.2026 - 31.10.2026"


def changed(k: int, **changes) -> list[StatementLine]:
    return [replace(x, **changes) if i == k else x for i, x in enumerate(HOUSEHOLD)]


def under_days(shown: str) -> list[str]:
    """The lines of a day under a heading with its date."""
    rows, before = [PERIOD], None
    for x in HOUSEHOLD:
        rows += [*([f"{x.date:{shown}}"] if x.date != before else []), f"{x.description} {printed(x.amount)}"]
        before = x.date
    return rows


@pytest.mark.parametrize("shown", ["%d.%m.%Y", "%d.%m"])
def test_the_lines_of_a_day_under_its_date(shown):
    rows = rows_of(under_days(shown))
    check = look_up(HOUSEHOLD, rows)
    assert check.ok and check.left == ()  # "03.10" alone is a day, not an amount of 3.10
    assert look_up(changed(2, date=date(2026, 10, 3)), rows).missing[2] == (DATE,)
    assert look_up([*HOUSEHOLD[:3], *HOUSEHOLD[4:]], rows).left == ("CINEMA 2 ISTANBUL -320,00",)


def test_days_without_a_year_are_of_the_document_s():
    text = [f"{x.date:%d.%m}  {x.description}  {printed(x.amount)}" for x in HOUSEHOLD]
    early = [replace(x, date=x.date.replace(year=2025)) for x in HOUSEHOLD]
    assert look_up(HOUSEHOLD, rows_of([PERIOD, *text])).ok
    assert look_up(early, rows_of([PERIOD, *text])).missing == ((DATE,),) * 6
    assert look_up(early, rows_of(text)).ok  # no year is printed anywhere
    assert look_up(HOUSEHOLD, rows_of(["Kanun 23.02.2006", *text])).ok  # a year of something else says nothing
    # a line left out is told without its year too; a fraction of installments is no day of the statement
    check = look_up(HOUSEHOLD[1:], rows_of([PERIOD, *text, "3/6 taksit 500,00"]))
    assert check.ok and check.left == ("02.10 BAKERY 14 ISTANBUL -85,00",)


def test_an_amount_next_to_the_description_of_another_line():
    text = [f"{x.date:%d.%m.%Y}  {x.description}  {printed(x.amount)}" for x in HOUSEHOLD]
    exchanged = changed(0, amount=D("-240.5"))
    exchanged[1] = replace(exchanged[1], amount=D("-85"))
    assert look_up(exchanged, rows_of(text)).missing == ((DESCRIPTION,), (DESCRIPTION,), (), (), (), ())
    # as somebody may shorten them, the descriptions still fit their own rows best
    short = [replace(x, description=x.description.split()[0].title()) for x in HOUSEHOLD]
    assert look_up(short, rows_of(text)).ok
    # the description above its amount, and one that runs over three rows with the amount in the middle
    stacked = [row for x in HOUSEHOLD for row in (f"{x.date:%d.%m.%Y} {x.description}", f"POS {printed(x.amount)}")]
    assert look_up(HOUSEHOLD, rows_of(stacked)).ok and look_up(exchanged, rows_of(stacked)).missing[:2] == ((DESCRIPTION,), (DESCRIPTION,))
    long = list(text)
    long[4:5] = ["MARKET", f"05.10.2026  9  {printed(HOUSEHOLD[4].amount)}", "ISTANBUL"]
    assert look_up(HOUSEHOLD, rows_of([*long, f"06.10.2026 MARKET 9 {printed(D(77))}"])).ok
    # descriptions that stand nowhere near the amounts are not compared
    assert look_up(exchanged, rows_of([f"{x.date:%d.%m.%Y}  {printed(x.amount)}" for x in HOUSEHOLD])).ok


def test_mistakes_of_reading_that_are_planted_are_found():
    """tests/reading_bench.py on a few statements of each kind; docs/METHOD.md §40 has the table of many more."""
    found = {key: (figures / n, text / n) for key, (n, figures, text) in bench.run(8, seed=3).items() if n}
    adds_up = {"two amounts exchanged", "a wrong day", "the wrong year", "an amount, made to fit", "no mistake"}
    for (mistake, kind), (figures, text) in found.items():
        if mistake == "no mistake":
            assert figures == text == 0, kind  # no false alarm
        elif kind == bench.NOTHING and mistake == "the sign":
            assert figures == text == 0  # nothing printed tells it: the draft says so
        elif kind == bench.BALANCES and mistake == "two amounts exchanged" or kind != bench.NOTHING and mistake not in adds_up:
            assert figures == text == 1, (mistake, kind)
        else:
            assert text >= 0.75, (mistake, kind)
    assert found["an amount, made to fit", bench.CARD] == (0, 1)


def test_two_payments_alike_need_two_rows():
    line = StatementLine(date(2026, 11, 3), "CAFE", D(-90))
    rows = rows_of(["03.11.2026 CAFE 90,00"])
    assert look_up([line], rows).ok
    assert look_up([line, line], rows).missing == ((), (DATE,))
    assert look_up([line, line], rows_of(["03.11.2026 CAFE 90,00"] * 2)).ok


def test_a_pdf_is_searched(fixtures, tmp_path):
    path = fixtures / "ziraat_card.pdf"
    lines = read_statement(path).lines
    check = check_pdf(path, lines)
    assert check.ok and check.found == 11 and check.pages == 2
    pages, rows = pdf_rows(path)
    assert pages == 2 and sum(1 for r in rows if "MOBİLYA" in r.text) == 1  # the drawing every page shows is read once
    empty = tmp_path / "scan.pdf"
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    writer.write(str(empty))
    assert check_pdf(empty, lines) is None
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    with pytest.raises(FinanceError, match="Cannot read the text of broken.pdf"):
        check_pdf(broken, lines)
    with pytest.raises(FinanceError, match="is not a PDF file"):
        check_pdf(tmp_path / "notes.txt", lines)
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    writer.encrypt("secret")
    writer.write(str(empty))
    with pytest.raises(FinanceError, match="password-protected"):
        check_pdf(empty, lines)
