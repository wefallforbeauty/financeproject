"""Looking the lines somebody read from a PDF up in the PDF's own text (docs/METHOD.md §40).

The text of most PDFs can be taken out exactly; what no program knows is which number is an amount and which a balance,
for every bank lays its statement out in its own way. So the reading may be left to a person or a model, and the text
used to check it: every amount, balance and date of the lines must be somewhere in it, the date where the dates of its
amounts stand, and the description not next to the amount of another line. A figure that is not was misread or made up.

A scanned page is a picture, without text; such a PDF cannot be checked this way.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from financeproject.core.text import fold_letters
from financeproject.errors import FinanceError
from financeproject.ingest.statement import StatementLine

AMOUNT, DATE, BALANCE, DESCRIPTION = "amount", "date", "balance", "description"
"""What of a line was not found in the text; ``DESCRIPTION``: it stands next to another line's amount."""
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
_WORD = re.compile(r"[^\W_]{3,}")


@dataclass(frozen=True, slots=True)
class TextRow:
    text: str
    days: frozenset[tuple[int | None, int, int]]
    """The dates in it: year (``None`` when it is not printed), month, day."""
    values: frozenset[Decimal]
    """The amounts in it, without signs."""
    words: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class PdfCheck:
    pages: int
    missing: tuple[tuple[str, ...], ...]
    """For every line what of it is not in the text (``AMOUNT``, ``DATE``, ``BALANCE``, ``DESCRIPTION``)."""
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


def words_in(text: str) -> frozenset[str]:
    """The words and numbers of three characters or more in ``text`` (letters folded)."""
    return frozenset(_WORD.findall(text))


def rows_of(texts: Sequence[str], decimals: int = 2) -> list[TextRow]:
    folded = [fold_letters(t) for t in texts]
    month_first = _month_first(folded)
    return [
        TextRow(" ".join(t.split()), frozenset(_days_in(f, month_first)), frozenset(amounts_in(f, decimals)), words_in(f))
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


def _is_on(row: TextRow, day: date, years: frozenset[int]) -> bool:
    if (day.year, day.month, day.day) in row.days:
        return True
    # a day without a year is of one of the document's own years; those of a law or a contract say nothing
    other_year = day.year not in years and bool(years & {day.year - 1, day.year + 1})
    return (None, day.month, day.day) in row.days and not other_year


def _ways(rows: Sequence[TextRow]) -> list[tuple[bool, list[int | None]]]:
    """Where the date of a row may stand, the likeliest places first: in the row itself; up to ``NEAR`` rows above or
    below; or in a heading over the lines of a day (``True``): the nearest row above that has a date, or one with a year."""
    n = len(rows)
    away = sorted(range(-NEAR, NEAR + 1), key=abs)
    ways: list[tuple[bool, list[int | None]]] = [
        (False, [k + x if 0 <= k + x < n else None for k in range(n)]) for x in away
    ]
    for with_year in (True, False):
        last, above = None, []
        for k, row in enumerate(rows):
            if any(y is not None or not with_year for y, _, _ in row.days):
                last = k
            above.append(last)
        ways.append((True, above))
    return ways


def _next_to_another(words: Sequence[frozenset[str]], beside: dict[int, frozenset[str]]) -> set[int]:
    """The lines whose descriptions stand next to another line's amount rather than next to their own. ``beside``: the
    words that stand next to the amount of a line. One counts for the more the fewer amounts it stands next to, and for
    nothing when it stands next to most of them."""
    found: dict[str, list[int]] = {}
    for i, there in beside.items():
        for word in there:
            found.setdefault(word, []).append(i)
    telling = {word: (math.log(len(beside) / len(at)), at) for word, at in found.items() if 2 * len(at) <= len(beside)}
    own, best = {}, {}
    for i in beside:
        fit: Counter[int] = Counter()
        for word in words[i] & telling.keys():
            weight, at = telling[word]
            for j in at:
                fit[j] += weight
        own[i], best[i] = fit[i], max(fit.values(), default=0.0)
    if 2 * sum(1 for x in best.values() if x > 0) < len(beside):
        return set()  # in this document the descriptions do not stand next to the amounts
    return {i for i in beside if best[i] > own[i] + 1e-9}


def look_up(
    lines: Sequence[StatementLine], rows: Sequence[TextRow], figures: dict[str, Decimal] | None = None, pages: int = 1
) -> PdfCheck:
    """Look every line up in the rows, each row for one line; ``figures`` are the balances and totals by name.

    A line's date is looked for where the dates of this document stand (:func:`_ways`): where most of the lines have
    theirs, and in another place only if a tenth of the lines, and two at least, have it there and not in the first.
    """
    by_value: dict[Decimal, list[int]] = {}
    for k, row in enumerate(rows):
        for value in row.values:
            by_value.setdefault(value, []).append(k)
    years = frozenset(y for row in rows for y, _, _ in row.days if y is not None)
    headings, ways = zip(*_ways(rows))
    words = [words_in(fold_letters(line.description)) for line in lines]

    def places(line: StatementLine, way: int) -> list[int]:
        """The rows with the line's amount that have its date in this way."""
        found = by_value.get(abs(line.amount), ())
        return [k for k in found if ways[way][k] is not None and _is_on(rows[ways[way][k]], line.date, years)]

    fitting = [{way for way in range(len(ways)) if places(line, way)} for line in lines]
    usual: list[int] = []
    rest = [x for x in fitting if x]
    while rest:
        votes = Counter(way for x in rest for way in x)
        way = min(votes, key=lambda w: (-votes[w], w))
        if usual and votes[way] < max(2, len(lines) / 10):
            break
        usual.append(way)
        rest = [x for x in rest if way not in x]

    def there(k: int, way: int) -> frozenset[str]:
        """The words next to an amount: in its row, in those between it and its date (unless that is a heading), and in the
        rows of words alone around them, over which a long description runs."""
        j = k if headings[way] else ways[way][k]
        first, last = min(j, k), max(j, k)
        for _ in range(NEAR):
            first -= first > 0 and not rows[first - 1].values and not rows[first - 1].days
            last += last + 1 < len(rows) and not rows[last + 1].values and not rows[last + 1].days
        return frozenset().union(*(row.words for row in rows[first:last + 1]))

    beside: dict[int, frozenset[str]] = {}  # line → the words next to its amount
    taken: set[int] = set()  # the rows of the amounts
    for way in usual:
        for i, line in enumerate(lines):
            if i not in beside and (free := [k for k in places(line, way) if k not in taken]):
                k = max(free, key=lambda k: (len(words[i] & there(k, way)), -k))
                beside[i] = there(k, way)
                taken.add(k)
    elsewhere = _next_to_another(words, beside)
    missing = []
    for i, line in enumerate(lines):
        what = []
        if abs(line.amount) not in by_value:
            what.append(AMOUNT)
        elif i not in beside:
            what.append(DATE)
        elif i in elsewhere:
            what.append(DESCRIPTION)
        if line.balance is not None and abs(line.balance) not in by_value:
            what.append(BALANCE)
        missing.append(tuple(what))
    named = {abs(value) for value in (figures or {}).values()}
    absent = tuple(name for name, value in (figures or {}).items() if value != 0 and abs(value) not in by_value)
    main = usual[0] if usual else 0
    like = _dated_like(lines, rows, ways[main], taken, headings[main])
    left = [k for k in like if k not in taken and (values := _besides_days(rows[k])) and not values & named]
    return PdfCheck(pages, tuple(missing), absent, tuple(rows[k].text[:160] for k in left[:MAX_LEFT]))


def _besides_days(row: TextRow) -> frozenset[Decimal]:
    """The amounts of a row without those that are its days: 03.10 is the third of October, not three liras and ten."""
    return row.values - {Decimal(f"{a}.{b:02}") for y, m, d in row.days if y is None for a, b in ((d, m), (m, d))}


def _dated_like(
    lines: Sequence[StatementLine], rows: Sequence[TextRow], way: Sequence[int | None], taken: set[int], headings: bool,
) -> list[int]:
    """The rows with a date where most of the lines have theirs (``way``): one with a year; or, if most of theirs have
    none, one of the lines' days, give or take a month. Under headings, the rows from the first line to the last."""
    def days(k: int) -> frozenset[tuple[int | None, int, int]]:
        return frozenset() if way[k] is None else rows[way[k]].days

    near = set()
    if 2 * sum(1 for k in taken if all(y is None for y, _, _ in days(k))) > len(taken):
        first, last = min(x.date for x in lines) - timedelta(days=31), max(x.date for x in lines) + timedelta(days=31)
        near = {(d.month, d.day) for n in range(min((last - first).days, 366) + 1) for d in [first + timedelta(days=n)]}
    among = range(min(taken), max(taken) + 1) if headings and taken else range(len(rows))
    return [k for k in among if any(y is not None or (m, d) in near for y, m, d in days(k))]


def check_pdf(path: Path, lines: Sequence[StatementLine], figures: dict[str, Decimal] | None = None, decimals: int = 2) -> PdfCheck | None:
    """Look the lines up in the text of the PDF; ``None`` when it has none (a scan)."""
    pages, rows = pdf_rows(path, decimals)
    if not any(row.values for row in rows):
        return None
    return look_up(lines, rows, figures, pages)
