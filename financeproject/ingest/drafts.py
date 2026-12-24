"""Statements read by an assistant, waiting for the user (docs/METHOD.md §40).

The templates of ``ingest.banks`` read the files of the banks they know. Any other statement, as a PDF, can be read by
an AI assistant of the user's own (``financeproject.assistant``), which copies the printed lines and figures. A model
can misread a figure, skip a line or make one up, so nothing it sends goes into the ledger by itself:

1. **What it sends must add up.** The amounts are held against the balances and totals printed with them
   (``core.reading``). Lines that contradict them are refused, with the place, for the assistant to read them again.
2. **The PDF's own text is searched** for every figure (``ingest.pdfcheck``), when the file is on this computer.
3. **It waits as a draft**, a file in the data directory that only the user can read, with what the checks found. Every
   reading has a number of its own, also one that takes the place of an earlier draft: what the user has looked at under
   a number is what is imported under it.
4. **The user looks at it and imports it** (``finance draft``, or the Import page) like any other file: with the
   preview, the categories, a backup, and the import to undo.

Signs are the ledger's: money out of the account is negative, and so is a card's debt.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy.orm import Session

from financeproject import config
from financeproject.core import reading
from financeproject.core.kinds import ASSET, EQUITY, LIABILITY
from financeproject.core.loans import same_day_months_later
from financeproject.errors import FinanceError
from financeproject.ingest.importer import ImportResult, file_hash, import_statement
from financeproject.ingest.pdfcheck import (
    AMOUNT,
    BALANCE,
    DATE,
    DESCRIPTION,
    PdfCheck,
    look_up,
    pdf_rows,
)
from financeproject.ingest.statement import Statement, StatementLine
from financeproject.ledger.accounts import find_account
from financeproject.ledger.installments import MAX_INSTALLMENTS
from financeproject.ledger.models import Account, Commodity, ImportBatch

READER = "Assistant"
"""The "bank" of a draft's statement; the source of its transactions begins with it (``importer.DRAFT_SOURCE``)."""
MAX_LINES = 2000
MAX_WAITING = 50
MANY = 0.1
"""Dates out of order are single misreadings up to this share of the lines (two at least); more make a list in parts."""
OLD_DAYS = 31
"""An installment dated this many days before the statement's end is dated by its purchase."""

FIGURES = {
    "opening": "the balance before the first line", "closing": "the balance after the last line",
    "money_out": "the total of the money out", "money_in": "the total of the money in",
}
GOOD, NOTE, LOOK, BAD = "good", "note", "look", "bad"
REMARKS = {
    # what the checks found, for the user; {lines} are places in the draft
    "all_confirmed": (GOOD, "The printed balances and totals agree with all {count} amounts."),
    "some_confirmed": (LOOK, "The printed balances and totals agree with {confirmed} of the {count} amounts. Compare the others with the statement: line {lines}."),
    "some_in_sum": (NOTE, "The printed balances and totals agree with {confirmed} of the {count} amounts; the others are in no sum."),
    "none_confirmed": (LOOK, "No balance or total confirms the amounts: compare them with the statement."),
    "no_sum": (NOTE, "No balance or total is printed that would show a wrong sign or a missing line."),
    "gap": (BAD, "Line {lines}: from {start} the amounts lead to {reached}, but {end} is printed. A line of {missing} may be missing there, or a figure was misread."),
    "gap_balance": (BAD, "Line {lines}: from {start} the amounts lead to {reached}, but {end} is printed. The balance of line {line} looks misread."),
    "out_total": (BAD, "The money out adds up to {lines_total}, but the printed total is {printed}."),
    "in_total": (BAD, "The money in adds up to {lines_total}, but the printed total is {printed}."),
    "in_text": (GOOD, "Every date and figure is in the PDF's own text."),
    "not_in_text": (LOOK, "A figure is not in the PDF's own text, line {lines}: compare with the statement."),
    "figure_not_in_text": (LOOK, "Not in the PDF's own text: {name}."),
    "date_apart": (LOOK, "The date is not next to the amount in the PDF's own text, line {lines}: compare with the statement."),
    "words_apart": (LOOK, "The description stands next to another amount in the PDF's own text, line {lines}: compare with the statement."),
    "left": (LOOK, "Rows of the PDF with a date and an amount that are none of the lines (some may be sums):"),
    "scan": (NOTE, "The PDF is a picture without text: its dates and figures could not be looked up."),
    "no_pdf": (NOTE, "The dates and figures were not looked up in the PDF's own text."),
    "billed": (NOTE, "Installments printed with the day of the purchase; here they are on the day they are billed, line {lines}."),
    "order": (LOOK, "The date is out of order, line {lines}."),
    "parts": (NOTE, "The statement lists its lines in several parts; here they are by date."),
    "outside": (LOOK, "The date is not within the statement's period, line {lines}."),
    "twice": (LOOK, "These lines are the same, word for word: {lines}."),
}


class DraftError(FinanceError):
    """What an assistant sent cannot be right; ``problems`` says where."""

    def __init__(self, problems: Sequence[str], arithmetic: bool = False):
        super().__init__(" ".join(problems))
        self.problems = list(problems)
        self.arithmetic = arithmetic
        """The figures do not add up (nothing else is wrong)."""


@dataclass(frozen=True, slots=True)
class Remark:
    code: str
    args: dict = field(default_factory=dict)

    @property
    def level(self) -> str:
        return REMARKS[self.code][0]

    @property
    def text(self) -> str:
        """The sentence, with places for ``args``; ``rows`` of the PDF follow it."""
        return REMARKS[self.code][1]

    @property
    def rows(self) -> tuple[str, ...]:
        return self.args.get("rows", ())

    def __str__(self) -> str:
        return " | ".join([self.text.format(**{k: _plain(v) for k, v in self.args.items()}), *self.rows])


def _plain(value) -> str:
    """An amount as it was sent: 1234.50, with a dot and without separators of thousands."""
    if not isinstance(value, Decimal):
        return str(value)
    return f"{value:.2f}" if value == round(value, 2) else format(value, "f")


@dataclass(frozen=True)
class Draft:
    ledger: str
    """The ledger it was read for (its file)."""
    account: str
    card: bool
    currency: str
    file_name: str
    lines: tuple[StatementLine, ...]
    """Oldest first."""
    period: tuple[date, date] | None = None
    opening: Decimal | None = None
    closing: Decimal | None = None
    money_out: Decimal | None = None
    """The printed total of the lines out, negative."""
    money_in: Decimal | None = None
    decimals: int = 2
    """The most decimals an amount of the currency has."""
    in_parts: bool = False
    """The dates of the statement go back more than once: it lists its lines in several parts."""
    misplaced: tuple[int, ...] = ()
    """The lines (places, from 0) whose dates broke the order."""
    billed: tuple[int, ...] = ()
    """The installments that were printed with the day of the purchase (now their ``purchase_date``) and got the day they
    are billed on."""
    pdf: PdfCheck | None = None
    scan: bool = False
    """The PDF was looked at and has no text."""
    sha256: str | None = None
    reader: str | None = None
    """The program that sent it."""
    created: datetime | None = None
    id: int = 0

    @property
    def reading(self) -> reading.Reading:
        return reading.read(
            [line.amount for line in self.lines], [line.balance for line in self.lines], self.opening, self.closing,
            self.money_out, self.money_in,
        )

    @property
    def figures(self) -> dict[str, Decimal]:
        """The balances and totals sent with the lines."""
        return {name: value for name in FIGURES if (value := getattr(self, name)) is not None}

    def statement(self) -> Statement:
        return Statement(
            bank=READER, file_format="draft", lines=self.lines, currency=self.currency, period=self.period,
            debit_total=self.money_out, credit_total=self.money_in, card=self.card, opening=self.opening,
            closing=self.closing, drafted=True,
        )


# --------------------------------------------------------------------------- what was sent


@dataclass(frozen=True)
class Sent:
    """A statement as an assistant sends it: the lines in the order they are printed, the figures as they are printed
    (a card's debt is a positive number; totals without a sign)."""

    account: str
    lines: Sequence[StatementLine]
    file_name: str
    currency: str | None = None
    period: tuple[date, date] | None = None
    opening: Decimal | None = None
    closing: Decimal | None = None
    money_out: Decimal | None = None
    money_in: Decimal | None = None


def _account(session: Session, name: str) -> tuple[Account, bool]:
    account = find_account(session, name)
    card = account.type == LIABILITY and account.kind == "credit_card"
    if account.type != ASSET and not card:
        raise FinanceError(f"A statement belongs to a bank account or a credit card, not to {account.path}.")
    if account.commodity_code is None:
        raise FinanceError(f"{account.path} holds more than one currency; a statement needs an account of one.")
    return account, card


def _place(k: int, line: StatementLine) -> str:
    return f"line {k + 1} ({line.date}, {line.description[:40]}, {_plain(line.amount)})"


def _check_lines(session: Session, sent: Sent, account: Account, decimals: int, today: date) -> tuple[list[str], dict[str, str]]:
    """What is wrong with single lines, and the paths of the categories they name."""
    out: list[str] = []
    paths: dict[str, str] = {}
    unknown: dict[str, str] = {}
    for name in {line.category for line in sent.lines if line.category is not None}:
        try:
            paths[name] = _category(session, name, account)
        except FinanceError as exc:
            unknown[name] = str(exc)
    for k, line in enumerate(sent.lines):
        wrong = []
        if line.amount == 0:
            wrong.append("its amount is zero; leave the line out")
        for name, value in (("amount", line.amount), ("balance", line.balance)):
            if value is not None and value != round(value, decimals):
                wrong.append(f"its {name} has more than {decimals} decimals")
        if line.date > today:
            wrong.append("its date is in the future")
        if not _words(line.description, 500):
            wrong.append("it has no description")
        if line.installment is not None and not (
            line.installment_count is not None and 1 <= line.installment <= line.installment_count <= MAX_INSTALLMENTS
        ):
            wrong.append(f"its installment must be a number and a count of at most {MAX_INSTALLMENTS}, as in 3/6")
        if line.category in unknown:
            wrong.append(unknown[line.category])
        out += [f"{_place(k, line)}: {what}" for what in wrong]
    return out, paths


def _category(session: Session, name: str, account: Account) -> str:
    """The path of the category or account a line names as its other side."""
    try:
        other = find_account(session, name)
    except FinanceError as exc:
        raise FinanceError(f"there is no single category or account {name!r}") from exc
    if other.id == account.id or other.type == EQUITY:
        raise FinanceError(f"{other.path} cannot be its other side")
    if other.commodity_code not in (None, account.commodity_code):
        raise FinanceError(f"{other.path} is in {other.commodity_code}")
    return other.path


def _gap_text(draft: Draft, r: reading.Reading, gap: reading.Stretch, sent_as: Sequence[int]) -> str:
    """A gap in the words and signs of what was sent (a card's debt is positive there)."""
    sign, what = (-1, "debt") if draft.card else (1, "balance")
    start, add, end = (_plain(sign * v) for v in (gap.start, gap.lines, gap.end))
    if gap.last < gap.first:
        return f"The {what} is given as {start} and as {end} for the same place."
    lines = draft.lines
    numbers = sorted(sent_as[k] + 1 for k in range(gap.first, gap.last + 1))
    if len(numbers) == 1:
        where = f"Line {numbers[0]} ({lines[gap.first].date}, {lines[gap.first].description[:40]})"
    else:
        where = f"Lines {numbers[0]} to {numbers[-1]} ({lines[gap.first].date} to {lines[gap.last].date})"
    text = (
        f"{where}: the {what} before is {start} and the amounts change it by {add}, which makes "
        f"{_plain(sign * (gap.start + gap.lines))}, but the {what} after is given as {end} (off by {_plain(abs(gap.difference))})."
    )
    misread = r.misread_balance(gap)
    if misread is not None:
        return f"{text} The {what} of line {sent_as[misread] + 1} looks misread."
    return f"{text} An amount was misread, or a line is missing there or sent twice."


def prepare(
    session: Session, sent: Sent, ledger: Path | str, *, today: date | None = None, mismatch: bool = False,
    reader: str | None = None,
) -> Draft:
    """The draft of what was sent, checked; ``DraftError`` says what cannot be right.

    ``mismatch`` keeps a statement whose printed figures contradict its lines (its reader has looked again, and it is
    printed so); the user is shown the contradiction.
    """
    today = today or date.today()
    account, card = _account(session, sent.account)
    commodity = session.get(Commodity, account.commodity_code)
    if sent.currency and sent.currency.upper() != commodity.code:
        raise FinanceError(f"The statement is in {sent.currency.upper()}, and {account.path} is in {commodity.code}.")
    if not sent.lines:
        raise FinanceError("There are no lines.")
    if len(sent.lines) > MAX_LINES:
        raise FinanceError(f"A draft has at most {MAX_LINES} lines; send the statement in parts.")
    if sent.period and sent.period[0] > sent.period[1]:
        raise FinanceError("The period ends before it begins.")
    problems, categories = _check_lines(session, sent, account, commodity.decimals, today)
    if problems:
        raise DraftError(problems[:20])

    sign = -1 if card else 1
    lines = [
        replace(
            line, description=_words(line.description, 500), payee=_words(line.payee, 200),
            reference=_words(line.reference, 60), balance=None if line.balance is None else sign * line.balance,
            category=categories.get(line.category), **_installment(line, card),
        )
        for line in sent.lines
    ]
    draft = Draft(
        ledger=str(Path(ledger).expanduser().resolve()), account=account.path, card=card, currency=commodity.code,
        decimals=commodity.decimals, file_name=safe_name(sent.file_name), lines=tuple(lines), period=sent.period,
        opening=None if sent.opening is None else sign * sent.opening,
        closing=None if sent.closing is None else sign * sent.closing,
        money_out=None if sent.money_out is None else -abs(sent.money_out),
        money_in=None if sent.money_in is None else abs(sent.money_in),
        reader=_words(reader, 80),
    )
    as_sent = draft
    draft, sent_as = _arrange(draft)
    r = draft.reading
    if not r.ok and not mismatch:
        problems = [_gap_text(draft, r, g, sent_as) for g in r.gaps[:10]]
        if not r.out_agrees:
            problems.append(f"The money out adds up to {_plain(-r.out_lines)}, but its total is given as {_plain(-r.out_total)}.")
        if not r.in_agrees:
            problems.append(f"The money in adds up to {_plain(r.in_lines)}, but its total is given as {_plain(r.in_total)}.")
        turned = replace(as_sent, lines=tuple(replace(line, amount=-line.amount) for line in as_sent.lines))
        if _arrange(turned)[0].reading.ok:
            problems = ["The amounts have the wrong signs: money out (spending) is negative, money in is positive."]
        raise DraftError(problems, arithmetic=True)
    return draft


def _installment(line: StatementLine, card: bool) -> dict:
    """The fields of an installment of a card purchase; of none, for a line that is not one ("1/1", or a bank's line)."""
    if card and line.installment is not None and line.installment_count > 1 and line.amount < 0:
        return {"kind": "installment"}
    return {"kind": line.kind, "installment": None, "installment_count": None, "purchase_total": None, "purchase_date": None}


def _arrange(draft: Draft) -> tuple[Draft, list[int]]:
    """The draft with its lines oldest first, and the place every line was sent at.

    Balances tell the order by following each other, dates by not going back; a few that do were misread, and many mean
    that the statement lists its lines in several parts (two cards, for example).

    Some banks print the day of the purchase next to every installment of it. Such a line belongs to this statement all
    the same, so it gets the day it is billed on: with the printed one, the installments of every month would count for
    the month of the purchase.
    """
    lines, n = draft.lines, len(draft.lines)
    later = {k for k, line in enumerate(lines) if draft.card and (line.installment or 0) > 1}
    chained = any(line.balance is not None for line in lines)
    ways = []
    for order in (list(range(n)), list(reversed(range(n)))):
        dated = [k for k in order if k not in later]
        astray = {dated[i] for i in reading.out_of_order([lines[k].date for k in dated])}
        gaps = len(replace(draft, lines=tuple(lines[k] for k in order)).reading.gaps) if chained else 0
        ways.append((gaps, len(astray), order, astray))
    _gaps, _astray, order, astray = min(ways, key=lambda w: w[:2])
    in_parts = not chained and len(astray) > max(2, n * MANY)
    if in_parts:
        astray = set()

    if draft.period:
        start, end = draft.period
    else:
        end = max((lines[k].date for k in range(n) if k not in astray | later), default=max(x.date for x in lines))
        start = end - timedelta(days=OLD_DAYS)
    billed = {k for k in later if lines[k].date < start}

    def moved(k: int) -> StatementLine:
        line = lines[k]
        if k not in billed:
            return line
        due = same_day_months_later(line.date, line.installment - 1)
        return replace(line, date=min(max(due, start), end), purchase_date=line.purchase_date or line.date)

    final = [moved(k) for k in range(n)]
    if in_parts or (billed and not chained):
        order = sorted(order, key=lambda k: final[k].date)
    return replace(
        draft, lines=tuple(final[k] for k in order), in_parts=in_parts,
        misplaced=tuple(i for i, k in enumerate(order) if k in astray),
        billed=tuple(i for i, k in enumerate(order) if k in billed),
    ), order


def _words(text: str | None, most: int) -> str | None:
    """Text on one line, without characters that do not print."""
    if text is None:
        return None
    clean = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return clean[:most] or None


def safe_name(name: str | None) -> str:
    """The name of a file without its folder, for people to know it by."""
    clean = _words(Path((name or "").replace("\\", "/")).name, 120)
    return clean or "statement.pdf"


# --------------------------------------------------------------------------- the PDF's own text


def look_in_pdf(draft: Draft, path: Path) -> Draft:
    """The draft with what the text of its PDF says about it."""
    pages, rows = pdf_rows(path, draft.decimals)
    sha = file_hash(path)
    if not any(row.values for row in rows):
        return replace(draft, pdf=None, scan=True, sha256=sha)
    printed = [replace(x, date=x.purchase_date) if k in draft.billed else x for k, x in enumerate(draft.lines)]
    return replace(draft, pdf=look_up(printed, rows, draft.figures, pages), scan=False, sha256=sha)


# --------------------------------------------------------------------------- what the user should know


def remarks(draft: Draft) -> list[Remark]:
    """What the checks found: what confirms the draft, and what to look at before importing it."""
    n, r, out = len(draft.lines), draft.reading, []
    sign = -1 if draft.card else 1  # as the statement prints it: a debt without a sign

    def numbers(places) -> str:
        return ", ".join(str(k + 1) for k in places)

    for gap in r.gaps:
        where = numbers([gap.first]) if gap.first >= gap.last else f"{gap.first + 1}–{gap.last + 1}"
        misread = r.misread_balance(gap)
        out.append(Remark("gap" if misread is None else "gap_balance", {
            "lines": where, "start": sign * gap.start, "reached": sign * (gap.start + gap.lines), "end": sign * gap.end,
            **({"missing": -gap.difference} if misread is None else {"line": misread + 1}),
        }))
    if not r.out_agrees:
        out.append(Remark("out_total", {"lines_total": -r.out_lines, "printed": -r.out_total}))
    if not r.in_agrees:
        out.append(Remark("in_total", {"lines_total": r.in_lines, "printed": r.in_total}))
    if r.ok:
        sure = len(r.confirmed)
        unsure = [k for k in range(n) if k not in r.confirmed and (draft.pdf is None or draft.pdf.missing[k])]
        if sure == n:
            out.append(Remark("all_confirmed", {"count": n}))
        elif sure and unsure:
            out.append(Remark("some_confirmed", {"count": n, "confirmed": sure, "lines": numbers(unsure)}))
        elif sure:
            out.append(Remark("some_in_sum", {"count": n, "confirmed": sure}))
        else:
            out.append(Remark("none_confirmed" if draft.pdf is None else "no_sum"))
    if draft.pdf is not None:
        out += _text_remarks(draft, draft.pdf, r)
    else:
        out.append(Remark("scan" if draft.scan else "no_pdf"))
    if draft.in_parts:
        out.append(Remark("parts"))
    if draft.billed:
        out.append(Remark("billed", {"lines": numbers(draft.billed)}))
    if draft.misplaced:
        out.append(Remark("order", {"lines": numbers(draft.misplaced)}))
    if draft.period:
        start, end = draft.period
        if away := [k for k, line in enumerate(draft.lines) if not start <= line.date <= end]:
            out.append(Remark("outside", {"lines": numbers(away)}))
    if len(r.confirmed) < n:
        same = Counter((x.date, x.amount, x.description, x.balance) for x in draft.lines)
        found = {k for k, what in enumerate(draft.pdf.missing) if not what} if draft.pdf else set()
        twice = [k for k, x in enumerate(draft.lines) if same[x.date, x.amount, x.description, x.balance] > 1]
        if not set(twice) <= (r.confirmed | found):  # two rows of the PDF, or the figures, make them two
            out.append(Remark("twice", {"lines": numbers(twice)}))
    order = {BAD: 0, LOOK: 1, GOOD: 2, NOTE: 3}
    return sorted(out, key=lambda x: order[x.level])


def _text_remarks(draft: Draft, check: PdfCheck, r: reading.Reading) -> list[Remark]:
    out = []
    amounts = [k + 1 for k, what in enumerate(check.missing) if AMOUNT in what or BALANCE in what]
    apart = [k + 1 for k, what in enumerate(check.missing) if DATE in what]
    elsewhere = [k + 1 for k, what in enumerate(check.missing) if DESCRIPTION in what]
    if amounts:
        out.append(Remark("not_in_text", {"lines": ", ".join(map(str, amounts))}))
    out += [Remark("figure_not_in_text", {"name": FIGURES[name]}) for name in check.figures]
    if apart:
        out.append(Remark("date_apart", {"lines": ", ".join(map(str, apart))}))
    if elsewhere:
        out.append(Remark("words_apart", {"lines": ", ".join(map(str, elsewhere))}))
    if check.ok:
        out.append(Remark("in_text"))
    # lines the figures confirm are complete: then the other rows are not missing lines
    if check.left and (len(r.confirmed) < len(draft.lines) or not r.ok):
        out.append(Remark("left", {"rows": check.left}))
    return out


def level(draft: Draft) -> str:
    """The most serious of the remarks: ``GOOD``, ``LOOK`` or ``BAD``."""
    levels = {r.level for r in remarks(draft)}
    return BAD if BAD in levels else LOOK if LOOK in levels else GOOD


def flags(draft: Draft) -> dict[int, tuple[str, ...]]:
    """What of the lines to compare with the statement (``AMOUNT``, ``DATE``, ``BALANCE``), by line number (from 1, as
    in the preview): it was not found in the PDF's text, or stands next to another line's date or description there
    (then either may be the misread one, unless the balances around the line pin its amount), or the date does not fit its
    neighbours or the period."""
    out: dict[int, tuple[str, ...]] = {}
    pinned = draft.reading.pinned
    for k, line in enumerate(draft.lines):
        what = set(draft.pdf.missing[k]) if draft.pdf else set()
        if DESCRIPTION in what or (DATE in what and k not in pinned):
            what.add(AMOUNT)
        if k in draft.misplaced or (draft.period and not draft.period[0] <= line.date <= draft.period[1]):
            what.add(DATE)
        if what:
            out[k + 1] = tuple(x for x in (DATE, AMOUNT, BALANCE) if x in what)
    return out


# --------------------------------------------------------------------------- the drafts on disk

_FILE = re.compile(r"^draft-(\d+)\.json$")


def folder() -> Path:
    path = config.data_dir() / "drafts"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _dump(draft: Draft) -> str:
    def plain(value):
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        raise TypeError(type(value).__name__)  # pragma: no cover - a draft holds nothing else

    line_fields = [f for f in StatementLine.__dataclass_fields__]
    data = {name: getattr(draft, name) for name in Draft.__dataclass_fields__ if name not in ("lines", "pdf", "id")}
    data["lines"] = [
        {name: value for name in line_fields if (value := getattr(line, name)) is not None} for line in draft.lines
    ]
    if draft.pdf is not None:
        data["pdf"] = {name: getattr(draft.pdf, name) for name in PdfCheck.__dataclass_fields__}
    return json.dumps(data, default=plain, ensure_ascii=False, indent=1)


def _load(path: Path) -> Draft | None:
    """A draft's file; ``None`` for one that is being written, or is not a draft."""
    def day(text: str | None) -> date | None:
        return date.fromisoformat(text) if text else None

    def number(text: str | None) -> Decimal | None:
        return Decimal(text) if text is not None else None

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        lines = tuple(
            StatementLine(**{
                **line, "date": day(line["date"]), "purchase_date": day(line.get("purchase_date")),
                **{name: number(line.get(name)) for name in ("amount", "balance", "purchase_total")},
            })
            for line in data.pop("lines")
        )
        pdf = data.pop("pdf", None)
        if pdf is not None:
            pdf = PdfCheck(pdf["pages"], tuple(tuple(m) for m in pdf["missing"]), tuple(pdf["figures"]), tuple(pdf["left"]))
        for name in FIGURES:
            data[name] = number(data.get(name))
        data["period"] = tuple(day(d) for d in data["period"]) if data.get("period") else None
        for name in ("misplaced", "billed"):
            data[name] = tuple(data.get(name) or ())
        data["created"] = datetime.fromisoformat(data["created"]) if data.get("created") else None
        return Draft(**data, lines=lines, pdf=pdf, id=int(_FILE.match(path.name)[1]))
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        return None


def _files() -> dict[int, Path]:
    return {int(m[1]): p for p in folder().iterdir() if (m := _FILE.match(p.name))}


def _new_file() -> int:
    """An empty file for a draft, under a number that no draft has had before."""
    last = folder() / "last-number"
    try:
        given = int(last.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        given = 0
    number = max(given, *_files(), 0) + 1
    while True:
        try:
            os.close(os.open(folder() / f"draft-{number}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            break
        except FileExistsError:
            number += 1
    config.write_private(last, str(number))
    return number


def waiting(ledger: Path | str) -> list[Draft]:
    """The drafts of a ledger that wait for the user, the oldest first."""
    mine = str(Path(ledger).expanduser().resolve())
    found = (_load(path) for _, path in sorted(_files().items()))
    return [d for d in found if d is not None and d.ledger == mine]


def get(ledger: Path | str, number: int) -> Draft:
    draft = next((d for d in waiting(ledger) if d.id == number), None)
    if draft is None:
        raise FinanceError(f"There is no draft {number}. List them with: finance draft list")
    return draft


def save(draft: Draft, replaces: int | None = None) -> Draft:
    """Write a new draft, with a number of its own; the one it ``replaces`` is discarded."""
    before = None if replaces is None else get(draft.ledger, replaces)
    if before is None and len(waiting(draft.ledger)) >= MAX_WAITING:
        raise FinanceError(f"{MAX_WAITING} drafts are waiting; import or discard some of them first.")
    number = _new_file()
    saved = replace(draft, id=number, created=draft.created or datetime.now(UTC).replace(microsecond=0))
    config.write_private(folder() / f"draft-{number}.json", _dump(saved))
    if before is not None:
        remove(before)
    return saved


def update(draft: Draft) -> Draft:
    """Write a waiting draft again, with what the text of its PDF says; its lines are the same, and so is its number."""
    get(draft.ledger, draft.id)
    config.write_private(folder() / f"draft-{draft.id}.json", _dump(draft))
    return draft


def discard(ledger: Path | str, number: int) -> Draft:
    draft = get(ledger, number)
    remove(draft)
    return draft


def remove(draft: Draft) -> None:
    """Delete a draft's file, for one that is in the ledger now, for example. It may be gone already: the assistant can
    hand the statement in again at any moment."""
    (folder() / f"draft-{draft.id}.json").unlink(missing_ok=True)


# --------------------------------------------------------------------------- importing one


def import_draft(
    session: Session, draft: Draft, *, dry_run: bool = False, add_opening: bool = False, use_model: bool = True,
    payments_from: str | None = None, overrides: dict[int, str] | None = None,
) -> ImportResult:
    """Import a draft like the statement of a bank (``importer.import_statement``). Its file stays: the caller
    removes it when the ledger has the lines."""
    result = import_statement(
        session, draft.statement(), Path(draft.file_name), draft.account, dry_run=dry_run, add_opening=add_opening,
        use_model=use_model, payments_from=payments_from, overrides=overrides,
    )
    if result.batch_id is not None:
        session.get(ImportBatch, result.batch_id).file_sha256 = draft.sha256
    return result

