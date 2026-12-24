"""Made-up statements with a mistake planted in the reading of each: which mistakes the checks of a draft find.

Whoever reads a statement for the user, a model or a person, makes mistakes nobody can count on a real one. So the
statements here are made up, printed as rows of text as they stand in a PDF, and read without a mistake but one:

- a figure copied wrong: a digit, two digits swapped, the point in the wrong place, the sign;
- a line left out, sent twice, or made up; the amounts of two lines after each other exchanged;
- a date with a wrong day, or every date (and the period) with the wrong year;
- a wrong balance;
- an amount copied wrong *and* every balance and total after it worked out anew, so that all of it adds up.

A statement prints a balance after every line, or only the two at its ends, or (a card's list) the debt before and
after with the totals of spending and payments, or nothing of the kind. Two of five have a row for a line (some with a
second date in it); in the others the lines of a day stand under a heading with its date, or a line takes two rows with
the amount in the second, or some descriptions run over three rows with the date and the amount in the middle one. One
of four gives the days without the year. The checks are those of ``ingest.drafts``: a mistake is found when the draft is refused, or when it has a
remark to look at that the right reading does not have. The first figure of each pair is of the arithmetic alone, the
second with the PDF's own text. The last row has no mistake: whatever is found there is a false alarm.

The tests use a few statements; the table of docs/METHOD.md comes from

    python tests/reading_bench.py --statements 1000
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from financeproject.ingest.drafts import BAD, LOOK, DraftError, Sent, prepare, remarks
from financeproject.ingest.pdfcheck import look_up, rows_of
from financeproject.ingest.statement import StatementLine
from financeproject.ledger.accounts import create_account
from financeproject.ledger.db import init_db, make_engine, session_scope

BALANCES, ENDS, CARD, NOTHING = "a balance after every line", "the two balances", "a card's debts and totals", "nothing"
PRINTED = (BALANCES, ENDS, CARD, NOTHING)
ACCOUNT, CREDIT = "Assets:Bank:Checking", "Liabilities:Credit Card:Card"
FIRST, LAST, TODAY = date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 3)
STANDING = {"none_confirmed"}
"""Said of every reading of a statement that prints no balance."""
ROW, HEADING, STACKED, WRAPPED = "a row for a line", "under the day", "two rows for a line", "long descriptions"
SHOPS = ("MARKET", "PHARMACY", "BAKERY", "FUEL", "BOOKSHOP", "CAFE", "GREENGROCER", "HARDWARE", "TRANSIT", "CINEMA")


@dataclass
class Reading:
    """The figures of a statement as somebody sends them (a card's debt is a positive number)."""

    lines: list[StatementLine]
    opening: Decimal | None = None
    closing: Decimal | None = None
    money_out: Decimal | None = None
    money_in: Decimal | None = None
    period: tuple[date, date] = (FIRST, LAST)


@dataclass
class Printed:
    kind: str
    layout: str
    right: Reading
    rows: list[str] = field(default_factory=list)
    """The text of the PDF."""


def _tl(value: Decimal) -> str:
    """1.234,56"""
    return f"{value:,.2f}".translate(str.maketrans(",.", ".,"))


def _worked_out(kind: str, lines: list[StatementLine], opening: Decimal) -> Reading:
    """The lines with every balance and total that such a statement prints."""
    if kind == NOTHING:
        return Reading([replace(x, balance=None) for x in lines])
    sign = -1 if kind == CARD else 1
    held, out = opening, []
    for x in lines:
        held += sign * x.amount
        out.append(replace(x, balance=held if kind == BALANCES else None))
    totals = (-sum((x.amount for x in lines if x.amount < 0), Decimal(0)), sum((x.amount for x in lines if x.amount > 0), Decimal(0)))
    return Reading(out, opening, held, *(totals if kind == CARD else (None, None)))


def statement(kind: str, rng: np.random.Generator) -> Printed:
    n = int(rng.integers(8, 46))
    days = sorted(FIRST + timedelta(days=int(d)) for d in rng.integers(0, 31, n))
    came = rng.random(n) < (0.05 if kind == CARD else 0.12)
    came[int(rng.integers(n))] = True
    lines = []
    for day, into in zip(days, came):
        size = float(np.exp(rng.normal(8.5, 1.0) if into else rng.normal(6.2, 1.2)))
        name = "PAYMENT" if kind == CARD else "TRANSFER"
        what = f"{name} {rng.integers(100, 999)}" if into else f"{SHOPS[rng.integers(len(SHOPS))]} {rng.integers(10, 99)}"
        amount = Decimal(f"{max(size, 5.0):.2f}")
        lines.append(StatementLine(day, what, amount if into else -amount, kind="payment" if into and kind == CARD else None))
    opening = Decimal(f"{float(np.exp(rng.normal(9.5, 0.8))):.2f}") + sum((-x.amount for x in lines if x.amount < 0), Decimal(0))
    right = _worked_out(kind, lines, opening)
    shown = "%d.%m" if rng.random() < 0.25 else "%d.%m.%Y"
    layout = [ROW, ROW, HEADING, STACKED, WRAPPED][rng.integers(5)]
    second = layout == ROW and rng.random() < 0.25
    rows = ["SAMPLE BANK", f"PERIOD {FIRST:%d.%m.%Y} - {LAST:%d.%m.%Y}   PRINTED ON {TODAY:%d.%m.%Y}"]
    if right.opening is not None:
        rows.append(f"BROUGHT FORWARD   {_tl(right.opening)}")
    before = None
    for x in right.lines:
        day, figures = f"{x.date:{shown}}", "   ".join(_tl(v) for v in (x.amount, x.balance) if v is not None)
        if layout == ROW:
            later = f"{x.date + timedelta(days=int(rng.integers(3))):{shown}}   " if second else ""
            rows.append(f"{day}   {later}{x.description}   {figures}")
        elif layout == HEADING:
            rows += [*([day] if x.date != before else []), f"{x.description}   {figures}"]
        elif layout == WRAPPED:
            name, number = x.description.split()
            whole = rng.random() < 0.6
            rows += [f"{day}   {x.description}   {figures}"] if whole else [name, f"{day}   {number}   {figures}", "ISTANBUL TR"]
        else:
            rows += [f"{day}   {x.description}", f"ISTANBUL TR   {figures}"]
        before = x.date
    if right.closing is not None:
        rows.append(f"BALANCE   {_tl(right.closing)}")
    if right.money_out is not None:
        rows.append(f"SPENDING   {_tl(right.money_out)}   PAYMENTS   {_tl(right.money_in)}")
    return Printed(kind, layout, right, rows)


# --------------------------------------------------------------------------- the mistakes


def _other_digit(value: Decimal, rng: np.random.Generator) -> Decimal:
    text = f"{abs(value):.2f}"
    places = [k for k, ch in enumerate(text) if ch.isdigit()]
    while True:
        k = places[rng.integers(len(places))]
        wrong = Decimal(f"{text[:k]}{rng.integers(10)}{text[k + 1:]}")
        if wrong not in (abs(value), 0):
            return wrong if value > 0 else -wrong


def _swapped(value: Decimal, rng: np.random.Generator) -> Decimal | None:
    text = f"{abs(value):.2f}"
    places = [k for k in range(len(text) - 1) if text[k].isdigit() and text[k + 1].isdigit() and text[k] != text[k + 1]]
    if not places:
        return None
    k = places[rng.integers(len(places))]
    wrong = Decimal(f"{text[:k]}{text[k + 1]}{text[k]}{text[k + 2:]}")
    return None if wrong == 0 else wrong if value > 0 else -wrong


def _amount(change: Callable[[Decimal, np.random.Generator], Decimal | None]) -> Callable:
    def mistake(p: Printed, rng: np.random.Generator) -> Reading | None:
        lines, k = list(p.right.lines), int(rng.integers(len(p.right.lines)))
        wrong = change(lines[k].amount, rng)
        if wrong is None:
            return None
        lines[k] = replace(lines[k], amount=wrong)
        return replace(p.right, lines=lines)

    return mistake


def _left_out(p: Printed, rng: np.random.Generator) -> Reading:
    k = int(rng.integers(len(p.right.lines)))
    return replace(p.right, lines=[x for i, x in enumerate(p.right.lines) if i != k])


def _sent_twice(p: Printed, rng: np.random.Generator) -> Reading:
    k = int(rng.integers(len(p.right.lines)))
    return replace(p.right, lines=[y for i, x in enumerate(p.right.lines) for y in ([x, x] if i == k else [x])])


def _made_up(p: Printed, rng: np.random.Generator) -> Reading:
    lines, k = list(p.right.lines), int(rng.integers(len(p.right.lines)))
    amount = -Decimal(f"{float(np.exp(rng.normal(6.2, 1.2))) + 5:.2f}")
    lines.insert(k, StatementLine(lines[k].date, "SOMETHING ELSE", amount))
    return replace(p.right, lines=lines)


def _exchanged(p: Printed, rng: np.random.Generator) -> Reading | None:
    lines = list(p.right.lines)
    places = [k for k in range(len(lines) - 1) if lines[k].amount != lines[k + 1].amount]
    if not places:
        return None
    k = places[rng.integers(len(places))]
    a, b = lines[k], lines[k + 1]
    lines[k], lines[k + 1] = replace(a, amount=b.amount), replace(b, amount=a.amount)
    return replace(p.right, lines=lines)


def _day(p: Printed, rng: np.random.Generator) -> Reading:
    lines, k = list(p.right.lines), int(rng.integers(len(p.right.lines)))
    while (day := int(rng.integers(1, 32))) == lines[k].date.day:
        pass
    lines[k] = replace(lines[k], date=lines[k].date.replace(day=day))
    return replace(p.right, lines=lines)


def _year(p: Printed, rng: np.random.Generator) -> Reading:
    def before(day: date) -> date:
        return day.replace(year=day.year - 1)

    lines = [replace(x, date=before(x.date)) for x in p.right.lines]
    return replace(p.right, lines=lines, period=(before(FIRST), before(LAST)))


def _balance(p: Printed, rng: np.random.Generator) -> Reading | None:
    if p.kind == NOTHING:
        return None
    if p.kind != BALANCES:
        return replace(p.right, closing=_other_digit(p.right.closing, rng))
    lines, k = list(p.right.lines), int(rng.integers(len(p.right.lines)))
    lines[k] = replace(lines[k], balance=_other_digit(lines[k].balance, rng))
    return replace(p.right, lines=lines)


def _made_to_fit(p: Printed, rng: np.random.Generator) -> Reading:
    lines, k = list(p.right.lines), int(rng.integers(len(p.right.lines)))
    lines[k] = replace(lines[k], amount=_other_digit(lines[k].amount, rng))
    return _worked_out(p.kind, lines, p.right.opening or Decimal(0))


MISTAKES: dict[str, Callable[[Printed, np.random.Generator], Reading | None]] = {
    "a digit of an amount": _amount(_other_digit),
    "two digits swapped": _amount(_swapped),
    "the point misplaced": _amount(lambda v, rng: v * 100 if abs(v) < 1000 else round(v / 1000, 2)),
    "the sign": _amount(lambda v, rng: -v),
    "a line left out": _left_out,
    "a line sent twice": _sent_twice,
    "a line made up": _made_up,
    "two amounts exchanged": _exchanged,
    "a wrong day": _day,
    "the wrong year": _year,
    "a digit of a balance": _balance,
    "an amount, made to fit": _made_to_fit,
    "no mistake": lambda p, rng: p.right,
}


# --------------------------------------------------------------------------- the checks


def _look_at(session, p: Printed, reading: Reading) -> tuple[bool, set[str], set[str]]:
    """Whether the reading is refused; if not, the remarks to look at: of the figures alone, and with the PDF's text."""
    sent = Sent(
        CREDIT if p.kind == CARD else ACCOUNT, reading.lines, "statement.pdf", opening=reading.opening, closing=reading.closing,
        money_out=reading.money_out, money_in=reading.money_in, period=reading.period,
    )
    try:
        draft = prepare(session, sent, "made-up.sqlite", today=TODAY)
    except DraftError:
        return True, set(), set()

    def codes(d) -> set[str]:
        return {r.code for r in remarks(d) if r.level in (LOOK, BAD)} - STANDING

    return False, codes(draft), codes(replace(draft, pdf=look_up(draft.lines, rows_of(p.rows), draft.figures)))


def run(statements: int, seed: int = 0) -> dict[tuple[str, str], tuple[int, int, int]]:
    """(mistake, what is printed) → how many readings there were, how many of the mistakes the figures alone gave away,
    and how many they did with the PDF's text."""
    engine = make_engine(":memory:")
    init_db(engine)
    out = {}
    with session_scope(engine) as session:
        create_account(session, ACCOUNT, kind="checking", commodity="TRY")
        create_account(session, CREDIT, kind="credit_card", commodity="TRY")
        session.flush()
        for number, kind in enumerate(PRINTED):
            rng = np.random.default_rng([seed, number])
            tally = {name: [0, 0, 0] for name in MISTAKES}
            for _ in range(statements):
                p = statement(kind, rng)
                refused, figures, text = _look_at(session, p, p.right)
                usual = (refused, figures, text)
                for name, plant in MISTAKES.items():
                    reading = plant(p, rng)
                    if reading is None:
                        continue
                    if name == "no mistake":
                        refused, figures, text = usual
                    else:
                        refused, figures, text = _look_at(session, p, reading)
                        figures, text = figures - usual[1], text - usual[2]
                    tally[name][0] += 1
                    tally[name][1] += refused or bool(figures)
                    tally[name][2] += refused or bool(text)
            out |= {(name, kind): tuple(row) for name, row in tally.items()}
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Which mistakes of reading the checks of a draft find.")
    parser.add_argument("--statements", type=int, default=100, help="of each kind")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--processes", type=int, default=6)
    args = parser.parse_args()
    share = -(-args.statements // args.processes)
    with ProcessPoolExecutor(args.processes) as pool:
        parts = list(pool.map(run, [share] * args.processes, [args.seed + k for k in range(args.processes)]))
    print(f"{share * args.processes} statements of each kind; found by the figures alone, and with the PDF's text (%)\n")
    print(f"{'':24}" + "".join(f"{kind:>28}" for kind in PRINTED))
    for name in MISTAKES:
        row = f"{name:24}"
        for kind in PRINTED:
            n, figures, text = (sum(part[name, kind][k] for part in parts) for k in range(3))
            row += f"{100 * figures / n:20.1f} {100 * text / n:7.1f}" if n else f"{'–':>28}"
        print(row)


if __name__ == "__main__":
    main()
