"""What an assistant can hand in: a statement it has read, as a draft for the user (``ingest.drafts``)."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, Strict

from financeproject.assistant.tools import Ledger, number, tidy
from financeproject.errors import FinanceError
from financeproject.ingest import drafts as waiting_room
from financeproject.ingest.banks import read_statement
from financeproject.ingest.drafts import BAD, GOOD, LOOK, MAX_LINES, DraftError, Sent
from financeproject.ingest.statement import StatementLine

Amount = Annotated[float, Strict(), Field(allow_inf_nan=False)]
"""A number, never text: "1.500" would be fifteen hundred to one reader and one and a half to another."""

STATES = {GOOD: "adds up", LOOK: "the user should look at some places", BAD: "does not add up"}
WHERE = "The user looks at it and imports it on the page Import (finance ui), or with: finance draft show {n}, finance draft import {n}"


class Line(BaseModel):
    """A line of the statement, copied as it is printed."""

    model_config = ConfigDict(extra="forbid")

    date: Annotated[dt.date, Field(description="As printed, of an installment too")]
    description: Annotated[str, Field(description="As printed, on one line")]
    amount: Annotated[Amount, Field(description=(
        "Money out of the account, or spending on the card: negative. Money in, a refund, or a payment made to the card: positive"
    ))]
    balance: Annotated[Amount | None, Field(description="The balance printed in the line; a card's debt is positive")] = None
    payee: Annotated[str | None, Field(description="The shop or person in the description, without codes, places and dates")] = None
    reference: Annotated[str | None, Field(description="The receipt or reference number printed in the line")] = None
    installment: Annotated[
        str | None, Field(pattern=r"^\d{1,2}/\d{1,2}$", description="On a card: 3/6 for the third of six installments")
    ] = None
    purchase_total: Annotated[Amount | None, Field(description="Of an installment: the whole purchase, if printed")] = None
    purchase_date: Annotated[dt.date | None, Field(description="Of an installment: its day, if printed besides the line's own")] = None
    card_payment: Annotated[bool, Field(description="On a card: a payment made to it")] = False
    category: Annotated[
        str | None, Field(description="One of the tool categories, when the text makes it clear; the user's own rules go first")
    ] = None


def _exact(value: float | None) -> Decimal | None:
    """The number as it was written: 1234.5, not the binary fraction next to it."""
    return None if value is None else Decimal(repr(value).removesuffix(".0"))


def _line(line: Line) -> StatementLine:
    k, n = (int(x) for x in line.installment.split("/")) if line.installment else (None, None)
    return StatementLine(
        date=line.date, description=line.description, amount=_exact(line.amount), balance=_exact(line.balance),
        payee=line.payee, reference=line.reference, kind="payment" if line.card_payment else None, installment=k,
        installment_count=n, purchase_total=_exact(line.purchase_total), purchase_date=line.purchase_date,
        category=line.category,
    )


def _pdf(text: str) -> Path:
    path = Path(text).expanduser()
    if path.suffix.lower() != ".pdf" or not path.is_file():
        raise FinanceError(f"There is no PDF at {text!r} on this computer. Leave pdf_path out if the file is somewhere else.")
    return path


def _read_by_the_program(path: Path) -> str | None:
    """The bank whose template reads this file, if there is one."""
    try:
        return read_statement(path).bank
    except FinanceError:
        return None


def draft_statement(
    ledger: Ledger,
    account: Annotated[str, Field(description="The account or card it belongs to, as the tool accounts names it")],
    file_name: Annotated[str, Field(description="The name of the file it was read from")],
    lines: Annotated[list[Line], Field(min_length=1, max_length=MAX_LINES, description="Every line, in the printed order")],
    currency: Annotated[str | None, Field(description="As printed: TRY, USD")] = None,
    first_day: Annotated[dt.date | None, Field(description="The first day of the statement's period, if printed")] = None,
    last_day: Annotated[dt.date | None, Field(description="The last day of it")] = None,
    opening_balance: Annotated[Amount | None, Field(description="Printed before the first line: the balance, or a card's debt")] = None,
    closing_balance: Annotated[Amount | None, Field(description="Printed after the last line: the balance, or a card's debt")] = None,
    total_out: Annotated[Amount | None, Field(description="The printed total of the money out or the spending")] = None,
    total_in: Annotated[Amount | None, Field(description="The printed total of the money in or the payments")] = None,
    pdf_path: Annotated[
        str | None, Field(description="The full path of the PDF, if it is on this computer: its own text is compared with the lines")
    ] = None,
    accept_mismatch: Annotated[
        bool, Field(description="Only after reading again: the statement itself prints figures that do not add up")
    ] = False,
    replaces: Annotated[
        int | None, Field(description="The number of a draft this one takes the place of; this one gets a new number")
    ] = None,
    *,
    reader: str | None = None,
) -> dict:
    """Hand in a bank or card statement you have read (a PDF, a photo, a receipt) as a draft. It does not go into the ledger:
    the user looks at the draft and imports it.

    Copy every line and every figure as it is printed, in the printed order. Compute nothing, leave nothing out, and leave a
    field empty when it is not printed. Never change a figure or add a line to make a sum fit. Write amounts as numbers with
    a decimal point: 1.234,56 is 1234.56. A card's debt, balances and totals are written without a sign, as they are
    printed; only an overdrawn account has a negative balance.

    The amounts are then compared with the printed balances and totals. If they contradict each other, nothing is saved and
    the answer says where to read again. Give every balance and total that is printed: without them nothing can be checked."""
    path = _pdf(pdf_path) if pdf_path else None
    if path and (bank := _read_by_the_program(path)):
        raise FinanceError(
            f"The program reads this file by itself, exactly ({bank}); no draft is needed. The user can import the file on the "
            "page Import (finance ui), or with: finance import FILE --account ACCOUNT"
        )
    days = [d for d in (first_day, last_day) if d is not None]
    draft = waiting_room.prepare(
        ledger.session,
        Sent(
            account=account, lines=[_line(line) for line in lines], file_name=file_name, currency=currency,
            period=(days[0], days[1]) if len(days) == 2 else None, opening=_exact(opening_balance), closing=_exact(closing_balance),
            money_out=_exact(total_out), money_in=_exact(total_in),
        ),
        ledger.path, today=ledger.today, mismatch=accept_mismatch, reader=reader,
    )
    if path:
        draft = waiting_room.look_in_pdf(draft, path)
    alike = None
    if replaces is None:
        replaces, alike = _read_before(ledger, draft)
    return _answer(waiting_room.save(draft, replaces), replaces, alike)


def _read_before(ledger: Ledger, draft: waiting_room.Draft) -> tuple[int | None, int | None]:
    """The waiting draft of the same statement, read before: of the same file, account and days, with at least half of the
    lines alike. Otherwise one that only looks like it: two receipts of a day may both be called photo.jpg."""
    def key(d: waiting_room.Draft) -> tuple:
        st = d.statement()
        return d.file_name, d.account, st.start, st.end

    def lines(d: waiting_room.Draft) -> Counter:
        return Counter((x.date, x.amount) for x in d.lines)

    alike = None
    for d in waiting_room.waiting(ledger.path):
        if key(d) == key(draft):
            if 2 * (lines(d) & lines(draft)).total() >= max(len(d.lines), len(draft.lines)):
                return d.id, None
            alike = d.id
    return None, alike


def _answer(draft: waiting_room.Draft, replaced: int | None, alike: int | None) -> dict:
    st = draft.statement()
    sign = -1 if draft.card else 1
    flags = waiting_room.flags(draft)
    other_file = draft.pdf is not None and 2 * draft.pdf.found < len(draft.lines)
    checks = []
    for r in waiting_room.remarks(draft):
        if other_file and r.rows:  # do not tell an assistant what is in a file that is not the statement
            continue
        checks.append(tidy(level=r.level, says=str(r)))
    if other_file:
        checks.insert(0, tidy(level=LOOK, says="Fewer than half of the lines are in the text of this PDF. Is it the right file?"))
    return tidy(
        draft=draft.id, replaced_draft=replaced, account=draft.account, lines=len(draft.lines),
        first_day=st.start, last_day=st.end, state=STATES[waiting_room.level(draft)], checks=checks,
        read_again=[
            tidy(
                line=k, date=draft.lines[k - 1].date, description=draft.lines[k - 1].description,
                amount=number(draft.lines[k - 1].amount, draft.decimals),
                balance=None if draft.lines[k - 1].balance is None else number(sign * draft.lines[k - 1].balance, draft.decimals),
                not_confirmed=list(what),
            )
            for k, what in flags.items()
        ],
        line_numbers="of the draft, oldest line first",
        notes=[
            f"Draft {alike} has the same file name, account and days, but other figures. If it is the same document, tell the user "
            f"to discard draft {alike}."
        ] if alike else [],
        next=(f"Read these places of the statement again. If something was misread, hand the whole statement in again with "
              f"replaces={draft.id}. " if flags or waiting_room.level(draft) == BAD else "") + WHERE.format(n=draft.id),
    )


def drafts(ledger: Ledger) -> dict:
    """The statements read by an assistant that wait for the user."""
    found = waiting_room.waiting(ledger.path)
    return tidy(
        drafts=[
            tidy(
                draft=d.id, file=d.file_name, account=d.account, first_day=d.statement().start, last_day=d.statement().end,
                lines=len(d.lines), state=STATES[waiting_room.level(d)], read_by=d.reader,
            )
            for d in found
        ],
        notes=[] if found else ["No draft is waiting."],
    )


def refusal(error: DraftError) -> str:
    """What the assistant is told when nothing was saved."""
    places = "\n".join(f"- {p}" for p in error.problems)
    if not error.arithmetic:
        return f"Nothing was saved:\n{places}"
    return (
        f"Nothing was saved, for the figures contradict each other:\n{places}\n"
        "Read these places of the statement again and hand the whole statement in once more. Do not change a figure or add a "
        "line to make a sum fit: if it is printed like this, hand it in as it is with accept_mismatch=true, and the user sees "
        "the difference."
    )
