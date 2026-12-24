"""Looking the lines somebody read from a PDF up in the PDF's own text (docs/METHOD.md §40).

The text of most PDFs can be taken out exactly; what no program knows is which number is an amount and which a balance,
for every bank lays its statement out in its own way. So the reading may be left to a person or a model, and the text
used to check it: every amount, balance and date of the lines must be somewhere in it, the date near the amount. A
figure that is not was misread or made up.

A scanned page is a picture, without text; such a PDF cannot be checked this way.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from financeproject.core.text import fold_letters
from financeproject.errors import FinanceError
from financeproject.ingest.statement import StatementLine

AMOUNT, DATE, BALANCE = "amount", "date", "balance"
"""What of a line was not found in the text."""
MAX_BYTES = 50 * 1024 * 1024
MAX_PAGES = 200
NEAR = 3
"""A date may stand this many rows above or below its amount (cells of several lines, dates printed in two parts)."""
MAX_LEFT = 5

_MONTHS = {
    name: k + 1
    for k, names in enumerate((
        "ocak oca january jan", "subat sub february feb", "mart mar march", "nisan nis april apr", "mayis may",
        "haziran haz june jun", "temmuz tem july jul", "agustos agu august aug", "eylul eyl september sept sep",
        "ekim eki october oct", "kasim kas november nov", "aralik ara december dec",
    ))
    for name in names.split()
}
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DIGITS = re.compile(r"(?<![\d.,/-])(\d{1,2})([./-])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?![\d/-]|[.,]\d)")
_NAMED = re.compile(
    rf"(?<![\d.,])(\d{{1,2}})[ .-]{{0,2}}({'|'.join(sorted(_MONTHS, key=len, reverse=True))})\b\.?(?:[ .-]{{0,2}}(\d{{4}}|\d{{2}})(?![\d.,]))?"
)
_WHOLE = r"(?P<whole>\d{1,3}(?:(?P<sep>[., '\u00a0\u202f])\d{3})(?:(?P=sep)\d{3})*|\d+)"
_ROUND = re.compile(rf"(?<![\d.,]){_WHOLE}(?!\d|[.,]\d)\s?(?:tl|try|usd|eur|gbp|[₺$€£])")
_NOT_DIGIT = re.compile(r"[^0-9]")


@dataclass(frozen=True, slots=True)
class TextRow:
    text: str
    days: frozenset[tuple[int | None, int, int]]
    """The dates in it: year (``None`` when it is not printed), month, day."""
    values: frozenset[Decimal]
    """The amounts in it, without signs."""


@dataclass(frozen=True, slots=True)
class PdfCheck:
    pages: int
    missing: tuple[tuple[str, ...], ...]
    """For every line what of it is not in the text (``AMOUNT``, ``DATE``, ``BALANCE``)."""
    figures: tuple[str, ...]
    """The names of the balances and totals given with the lines that are not in the text."""
    left: tuple[str, ...]
    """Rows of the text with a date and an amount that belong to none of the lines nor to those balances and totals
    (the first ``MAX_LEFT``)."""

    @property
    def found(self) -> int:
        """The lines all of whose figures are in the text."""
        return sum(1 for m in self.missing if not m)

    @property
    def ok(self) -> bool:
        return self.found == len(self.missing) and not self.figures


def amounts_in(text: str, decimals: int = 2) -> set[Decimal]:
    """The amounts written in ``text`` (letters folded): numbers with two decimals (or ``decimals``), and whole
    numbers with a currency after them."""
    out: set[Decimal] = set()
    places = r"\d{2}" if decimals <= 2 else rf"(?:\d{{{decimals}}}|\d{{2}})"
    for m in re.finditer(rf"(?<![\d.,]){_WHOLE}[.,](?P<part>{places})(?!\d|[.,]\d)", text):
        whole, sep, part = m["whole"], m["sep"], m["part"]
        out.add(Decimal(f"{_NOT_DIGIT.sub('', whole)}.{part}"))
        if sep and sep in " \u00a0\u202f":  # "12 345,67" may be 345,67 after a line number 12
            out.add(Decimal(f"{whole.split(sep)[-1]}.{part}"))
    out |= {Decimal(_NOT_DIGIT.sub("", m["whole"])) for m in _ROUND.finditer(text)}
    return out


def _day(year: str | None, month: int, day: int) -> tuple[int | None, int, int] | None:
    y = None if year is None else int(year) if len(year) == 4 else 2000 + int(year)
    try:
        date(y or 2000, month, day)
    except ValueError:
        return None
    return y, month, day


def _days_in(text: str, month_first: bool) -> set[tuple[int | None, int, int]]:
    found = [_day(m[1], int(m[2]), int(m[3])) for m in _ISO.finditer(text)]
    for m in _DIGITS.finditer(text):
        a, b = int(m[1]), int(m[3])
        found.append(_day(m[4], a, b) if month_first else _day(m[4], b, a))
    found += [_day(m[3], _MONTHS[m[2]], int(m[1])) for m in _NAMED.finditer(text)]
    return {d for d in found if d is not None}


def _month_first(texts: Sequence[str]) -> bool:
    """Whether the document writes 11/25/2026 rather than 25/11/2026: told by the days over 12."""
    first = second = 0
    for text in texts:
        for m in _DIGITS.finditer(text):
            if m[4]:
                first += int(m[1]) > 12
                second += int(m[3]) > 12
    return second > first


def rows_of(texts: Sequence[str], decimals: int = 2) -> list[TextRow]:
    folded = [fold_letters(t) for t in texts]
    month_first = _month_first(folded)
    return [
        TextRow(" ".join(t.split()), frozenset(_days_in(f, month_first)), frozenset(amounts_in(f, decimals)))
        for t, f in zip(texts, folded)
        if t.strip()
    ]


def pdf_rows(path: Path, decimals: int = 2) -> tuple[int, list[TextRow]]:
    """The number of pages of a PDF, and its text row by row, as it stands on the page."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    path = Path(path)
    if path.suffix.lower() != ".pdf":
        raise FinanceError(f"{path.name} is not a PDF file.")
    try:
        if path.stat().st_size > MAX_BYTES:
            raise FinanceError(f"{path.name} is too large to check.")
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise FinanceError(f"{path.name} is password-protected; its text cannot be read.")
        seen: set[str] = set()
        texts: list[str] = []
        for page in reader.pages[:MAX_PAGES]:
            try:
                text = page.extract_text(extraction_mode="layout")
            except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, ZeroDivisionError):
                text = ""
            text = text if text.strip() else page.extract_text()
            if text not in seen:  # a web page printed as one drawing: every page of the PDF holds all of it
                seen.add(text)
                texts += text.splitlines()
        return len(reader.pages), rows_of(texts, decimals)
    except (PyPdfError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise FinanceError(f"Cannot read the text of {path.name}: {type(exc).__name__}.") from exc


def _is_on(row: TextRow, day: date) -> bool:
    return (day.year, day.month, day.day) in row.days or (None, day.month, day.day) in row.days


def look_up(
    lines: Sequence[StatementLine], rows: Sequence[TextRow], figures: dict[str, Decimal] | None = None, pages: int = 1
) -> PdfCheck:
    """Look every line up in the rows, each row for one line; ``figures`` are the balances and totals by name.

    A line's date is looked for in the row of its amount, and as far above or below it as it usually stands in this
    document: at a distance at which it stands for a tenth of the lines, and for two of them at least.
    """
    by_value: dict[Decimal, list[int]] = {}
    for k, row in enumerate(rows):
        for value in row.values:
            by_value.setdefault(value, []).append(k)
    near = range(-NEAR, NEAR + 1)

    def at(k: int, away: int, day: date) -> bool:
        return 0 <= k + away < len(rows) and _is_on(rows[k + away], day)

    votes: Counter[int] = Counter()
    for line in lines:
        places = by_value.get(abs(line.amount), ())
        votes.update({away for k in places for away in near if at(k, away, line.date)})
    least = max(2, len(lines) / 10)
    usual = [away for away, n in sorted(votes.items(), key=lambda x: (-x[1], abs(x[0]))) if n >= least or away == 0]
    if not usual and votes:
        usual = [min(votes, key=lambda away: (-votes[away], abs(away)))]

    used: set[int] = set()  # the lines whose amounts have a row
    taken: set[int] = set()  # those rows
    for away in usual:
        for i, line in enumerate(lines):
            if i not in used:
                places = by_value.get(abs(line.amount), ())
                place = next((k for k in places if k not in taken and at(k, away, line.date)), None)
                if place is not None:
                    used.add(i)
                    taken.add(place)
    missing = []
    for i, line in enumerate(lines):
        what = []
        if abs(line.amount) not in by_value:
            what.append(AMOUNT)
        elif i not in used:
            what.append(DATE)
        if line.balance is not None and abs(line.balance) not in by_value:
            what.append(BALANCE)
        missing.append(tuple(what))
    named = {abs(value) for value in (figures or {}).values()}
    left = tuple(
        row.text[:160] for k, row in enumerate(rows)
        if k not in taken and row.values and not row.values & named and any(y is not None for y, _, _ in row.days)
    )
    absent = tuple(name for name, value in (figures or {}).items() if value != 0 and abs(value) not in by_value)
    return PdfCheck(pages, tuple(missing), absent, left[:MAX_LEFT])


def check_pdf(path: Path, lines: Sequence[StatementLine], figures: dict[str, Decimal] | None = None, decimals: int = 2) -> PdfCheck | None:
    """Look the lines up in the text of the PDF; ``None`` when it has none (a scan)."""
    pages, rows = pdf_rows(path, decimals)
    if not any(row.values for row in rows):
        return None
    return look_up(lines, rows, figures, pages)
