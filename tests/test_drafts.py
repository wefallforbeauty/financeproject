"""Statements an assistant read: what is refused, what is kept as a draft, and how a draft becomes transactions."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from financeproject import config
from financeproject.cli import app
from financeproject.errors import FinanceError
from financeproject.ingest import drafts
from financeproject.ingest.drafts import (
    BAD,
    GOOD,
    LOOK,
    NOTE,
    DraftError,
    Sent,
    import_draft,
    prepare,
    remarks,
)
from financeproject.ingest.importer import Row, import_rows, import_statement
from financeproject.ingest.pdfcheck import PdfCheck
from financeproject.ingest.rules import add_rule
from financeproject.ingest.statement import Statement, StatementLine
from financeproject.ledger.accounts import create_account, find_account
from financeproject.ledger.db import create_ledger, make_engine, session_scope
from financeproject.ledger.installments import (
    billed_after,
    matching_plan,
    plans,
    record_installment_purchase,
)
from financeproject.ledger.models import ImportBatch, Transaction
from financeproject.ledger.queries import account_balance
from financeproject.ledger.transactions import opening_balance, record_expense
from financeproject.reports.alerts import bank_differences

D = Decimal
BANK, CARD, SAVINGS = "Assets:Bank:Checking", "Liabilities:Credit Card:Blue", "Assets:Bank:Savings"
GROCERIES = "Expenses:Food:Groceries"
TODAY = date(2026, 12, 1)
LEDGER = "made-up.sqlite"


def line(day: int, description: str, amount, balance=None, **more) -> StatementLine:
    return StatementLine(date(2026, 11, day), description, D(str(amount)), None if balance is None else D(str(balance)), **more)


LINES = [
    line(2, "EFT SAMPLE EMPLOYER", 40000, 45000),
    line(3, "RENT NOVEMBER", -15000, 30000),
    line(5, "SAMPLE MARKET 12", "-1250.40", "28749.60", category="Groceries"),
    line(5, "SAMPLE MARKET 12", "-1250.40", "27499.20"),
    line(9, "CARD PAYMENT", -7000, "20499.20", category="Blue"),
]


@pytest.fixture
def books(session):
    create_account(session, BANK, kind="checking", commodity="TRY")
    create_account(session, SAVINGS, kind="time_deposit", commodity="TRY")
    create_account(session, "Assets:Bank:Dollars", kind="fx", commodity="USD")
    create_account(session, CARD, kind="credit_card", commodity="TRY")
    for path in (GROCERIES, "Expenses:Rent", "Expenses:Home", "Income:Salary"):
        create_account(session, path)
    session.flush()
    return session


def sent(lines=None, account=BANK, **more) -> Sent:
    return Sent(account, LINES if lines is None else lines, more.pop("file_name", "november.pdf"), **more)


def codes(draft) -> dict[str, str]:
    return {r.code: r.level for r in remarks(draft)}


# --------------------------------------------------------------------------- what is refused


def test_figures_that_add_up_make_a_draft(books):
    draft = prepare(books, sent(opening=D(5000), closing=D("20499.20")), LEDGER, today=TODAY, reader="test 1.0")
    assert draft.reading.ok and draft.lines[2].category == GROCERIES and draft.lines[4].category == CARD
    assert codes(draft) == {"all_confirmed": GOOD, "no_pdf": NOTE}
    st = draft.statement()
    assert (st.opening_balance, st.closing_balance, st.drafted, st.source if hasattr(st, "source") else "") == (D(5000), D("20499.20"), True, "")
    # printed newest first: the balances tell the order
    turned = prepare(books, sent(LINES[::-1]), LEDGER, today=TODAY)
    assert turned.lines == draft.lines and turned.reading.ok


def test_a_misread_line_is_refused_with_its_place(books):
    wrong = [*LINES[:1], replace(LINES[1], amount=D(-1500)), *LINES[2:]]
    with pytest.raises(DraftError) as info:
        prepare(books, sent(wrong), LEDGER, today=TODAY)
    (problem,) = info.value.problems
    assert info.value.arithmetic and problem.startswith("Line 2 (2026-11-03, RENT NOVEMBER): the balance before is 45000.00 ")
    assert "which makes 43500.00, but the balance after is given as 30000.00 (off by 13500.00)." in problem and "misread, or a line is missing" in problem
    # numbered as they were sent, also newest first
    with pytest.raises(DraftError, match=r"^Line 4 \(2026-11-03"):
        prepare(books, sent(wrong[::-1]), LEDGER, today=TODAY)
    # a misread balance breaks two places that cancel out
    wrong = [*LINES[:1], replace(LINES[1], balance=D(3000)), *LINES[2:]]
    with pytest.raises(DraftError) as info:
        prepare(books, sent(wrong), LEDGER, today=TODAY)
    assert len(info.value.problems) == 2 and all(p.endswith("The balance of line 2 looks misread.") for p in info.value.problems)
    # a line left out, where only the ends are printed
    bare = [replace(x, balance=None) for x in LINES]
    with pytest.raises(DraftError, match=r"Lines 1 to 4 \(2026-11-02 to 2026-11-09\).*off by 1250.40"):
        prepare(books, sent(bare[:2] + bare[3:], opening=D(5000), closing=D("20499.20")), LEDGER, today=TODAY)
    with pytest.raises(DraftError, match="The money out adds up to 24500.80, but its total is given as 24500.00"):
        prepare(books, sent(bare, money_out=D(24500)), LEDGER, today=TODAY)
    with pytest.raises(DraftError, match="The amounts have the wrong signs"):
        prepare(books, sent([replace(x, amount=-x.amount) for x in LINES]), LEDGER, today=TODAY)
    # its reader looked again, and it is printed so: the user is told
    draft = prepare(books, sent(wrong), LEDGER, today=TODAY, mismatch=True)
    assert [r.level for r in remarks(draft)][:2] == [BAD, BAD]
    assert str(remarks(draft)[0]) == "Line 2: from 45000.00 the amounts lead to 30000.00, but 3000.00 is printed. The balance of line 2 looks misread."
    # what may be missing has the sign its line would have, on a card too, where the debt is printed without one
    draft = prepare(books, sent([*LINES[:2], *LINES[3:]]), LEDGER, today=TODAY, mismatch=True)
    assert str(remarks(draft)[0]) == (
        "Line 3: from 30000.00 the amounts lead to 28749.60, but 27499.20 is printed. A line of -1250.40 may be missing there, or a figure was misread."
    )
    on_card = [line(3, "MARKET", -200), line(5, "CAFE", -50)]
    draft = prepare(books, sent(on_card, CARD, opening=D(1000), closing=D(1330)), LEDGER, today=TODAY, mismatch=True)
    assert "from 1000.00 the amounts lead to 1250.00, but 1330.00 is printed. A line of -80.00 may be missing there" in str(remarks(draft)[0])


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"amount": D(0)}, "its amount is zero"),
        ({"amount": D("-1.005")}, "more than 2 decimals"),
        ({"balance": D("1.005")}, "its balance has more than 2 decimals"),
        ({"date": date(2026, 12, 2)}, "in the future"),
        ({"description": " \n"}, "no description"),
        ({"category": "Expenses:Travel"}, "there is no single category or account 'Expenses:Travel'"),
        ({"category": BANK}, "cannot be its other side"),
        ({"category": "Opening Balances"}, "cannot be its other side"),
        ({"category": "Dollars"}, "Assets:Bank:Dollars is in USD"),
        ({"installment": 4, "installment_count": 3}, "its installment must be"),
        ({"installment": 4}, "its installment must be"),
        ({"installment": 1, "installment_count": 40}, "a count of at most 36"),
    ],
)
def test_a_line_that_cannot_be_right_is_refused(books, change, problem):
    with pytest.raises(DraftError, match=problem) as info:
        prepare(books, sent([LINES[0], replace(LINES[1], **change)]), LEDGER, today=TODAY)
    assert not info.value.arithmetic and info.value.problems[0].startswith("line 2 (")


def test_a_statement_that_cannot_be_right_is_refused(books):
    with pytest.raises(FinanceError, match="There are no lines"):
        prepare(books, sent([]), LEDGER, today=TODAY)
    with pytest.raises(FinanceError, match="The statement is in USD, and Assets:Bank:Checking is in TRY"):
        prepare(books, sent(currency="usd"), LEDGER, today=TODAY)
    with pytest.raises(FinanceError, match="belongs to a bank account or a credit card, not to Expenses:Rent"):
        prepare(books, sent(account="Rent"), LEDGER, today=TODAY)
    with pytest.raises(FinanceError, match="No account matches 'Nowhere'"):
        prepare(books, sent(account="Nowhere"), LEDGER, today=TODAY)
    with pytest.raises(FinanceError, match="ends before it begins"):
        prepare(books, sent(period=(date(2026, 11, 30), date(2026, 11, 1))), LEDGER, today=TODAY)
    with pytest.raises(FinanceError, match="at most 2000 lines"):
        prepare(books, sent([LINES[0]] * 2001), LEDGER, today=TODAY)


def test_text_from_a_statement_is_only_text(books):
    draft = prepare(books, sent([line(3, "A\x1b[31m\nB\u202e  C" + "x" * 600, -5, payee="P" * 300)], file_name="../../etc/x\x00.pdf"), LEDGER, today=TODAY)
    assert draft.lines[0].description.startswith("A [31m B C") and len(draft.lines[0].description) == 500
    assert len(draft.lines[0].payee) == 200 and draft.file_name == "x .pdf"
    assert codes(draft) == {"none_confirmed": LOOK, "no_pdf": NOTE}


def test_dates_that_look_misread_are_pointed_out(books):
    bare = [line(d, f"SHOP {d}", -10 - d) for d in range(1, 21)]
    astray = [*bare[:6], replace(bare[6], date=date(2026, 7, 11)), *bare[7:]]
    draft = prepare(books, sent(astray, period=(date(2026, 11, 1), date(2026, 11, 30))), LEDGER, today=TODAY)
    found = {r.code: r.args for r in remarks(draft)}
    assert found["order"] == {"lines": "7"} and found["outside"] == {"lines": "7"} and not draft.in_parts
    assert [x.date for x in draft.lines] == [x.date for x in astray]  # the line stays where it was printed
    # a statement in two parts (two cards) is put in the order of its dates
    draft = prepare(books, sent(bare[10:] + bare[:10]), LEDGER, today=TODAY)
    assert draft.in_parts and [x.date.day for x in draft.lines] == list(range(1, 21)) and codes(draft)["parts"] == NOTE
    # an old installment is not out of order, nor does it make a line next to it so
    lines = [line(20, "NEW 1/6", -90, installment=1, installment_count=6), line(1, "OLD 5/9", -70, installment=5, installment_count=9), line(28, "CAFE", -5)]
    lines[1] = replace(lines[1], date=date(2026, 7, 4))
    draft = prepare(books, sent(lines, CARD), LEDGER, today=TODAY)
    assert draft.billed == (0,) and not draft.misplaced and [x.date.day for x in draft.lines] == [4, 20, 28]
    twice = prepare(books, sent([bare[0], bare[1], bare[1], bare[2]]), LEDGER, today=TODAY)
    assert {r.code: r.args for r in remarks(twice)}["twice"] == {"lines": "2, 3"}


# --------------------------------------------------------------------------- the PDF's text


def test_the_figures_are_looked_up_in_the_pdf(books, fixtures):
    from financeproject.ingest.banks import read_statement

    lines = [replace(x, kind=None) for x in read_statement(fixtures / "ziraat_card.pdf").lines]
    pdf = fixtures / "ziraat_card.pdf"
    draft = drafts.look_in_pdf(prepare(books, sent(lines, CARD), LEDGER, today=TODAY), pdf)
    assert codes(draft) == {"no_sum": NOTE, "in_text": GOOD} and len(draft.sha256) == 64 and drafts.flags(draft) == {}
    assert drafts.level(draft) == GOOD
    wrong = [replace(lines[0], amount=D("-64.50")), replace(lines[2], date=date(2026, 9, 3)), *lines[1:2], *lines[3:]]
    draft = drafts.look_in_pdf(prepare(books, sent(wrong, CARD, closing=D("940.25"), opening=D("18")), LEDGER, today=TODAY, mismatch=True), pdf)
    found = codes(draft)
    assert found["not_in_text"] == found["date_apart"] == found["figure_not_in_text"] == LOOK and found["gap"] == BAD
    # a date that does not stand next to the amount: either of the two may be the misread one
    assert sorted(drafts.flags(draft).values()) == [("amount",), ("date", "amount")] and drafts.level(draft) == BAD


def test_an_amount_the_balances_pin_is_not_marked_for_its_date(books):
    lines = [line(3, "A", -100, 900), line(4, "B", -50), line(5, "C", -20, 830), line(6, "D", -30, 800)]
    draft = prepare(books, sent(lines, opening=D(1000)), LEDGER, today=TODAY)
    apart = PdfCheck(1, (("date",), ("date",), (), ("description",)), (), ())
    # the first stands alone between two balances; the second and third could be exchanged
    assert drafts.flags(replace(draft, pdf=apart)) == {1: ("date",), 2: ("date", "amount"), 4: ("amount",)}


# --------------------------------------------------------------------------- waiting on disk


def test_drafts_wait_in_files_only_the_user_can_read(books, tmp_path):
    ledger, other = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    first = drafts.save(prepare(books, sent(opening=D(5000), period=(date(2026, 11, 1), date(2026, 11, 30))), ledger, today=TODAY, reader="x"))
    second = drafts.save(prepare(books, sent([line(3, "ÇAY ŞEKER", "-5.10", reference="A1")]), ledger, today=TODAY))
    third = drafts.save(prepare(books, sent(), other, today=TODAY))
    assert (first.id, second.id, third.id) == (1, 2, 3)
    assert drafts.waiting(ledger) == [first, second] and drafts.waiting(other) == [third]
    assert drafts.get(ledger, 1).statement() == first.statement()
    if os.name == "posix":
        assert drafts.folder().stat().st_mode & 0o777 == 0o700
        assert {p.stat().st_mode & 0o777 for p in drafts.folder().iterdir()} == {0o600}
    with pytest.raises(FinanceError, match="There is no draft 3"):
        drafts.get(ledger, 3)  # another ledger's
    better = drafts.save(prepare(books, sent([line(3, "ÇAY ŞEKER", "-5.20")]), ledger, today=TODAY), replaces=2)
    # another reading has another number, so that nobody imports under a number what was not looked at under it
    assert better.id == 4 and drafts.waiting(ledger) == [first, better] and better.lines[0].amount == D("-5.20")
    with pytest.raises(FinanceError, match="There is no draft 9"):
        drafts.save(first, replaces=9)
    first = drafts.update(replace(first, scan=True))  # what the PDF says of the same lines: the same draft
    assert drafts.waiting(ledger) == [first, better]
    with pytest.raises(FinanceError, match="There is no draft 2"):
        drafts.update(second)
    drafts.remove(second)  # gone already, which is no error for one that was imported meanwhile
    # a file that is being written, or is something else, is passed over
    (drafts.folder() / "draft-7.json").write_text("")
    (drafts.folder() / "draft-8.json").write_text('{"lines": 3}')
    (drafts.folder() / "notes.txt").write_text("x")
    assert [d.id for d in drafts.waiting(ledger)] == [1, 4]
    assert drafts.save(first).id == 9
    drafts.discard(ledger, 1)
    assert [d.id for d in drafts.waiting(ledger)] == [4, 9]
    for path in drafts.folder().glob("draft-*.json"):
        path.unlink()
    assert drafts.save(first).id == 10  # also when none is left


def test_only_so_many_wait(books, tmp_path, monkeypatch):
    monkeypatch.setattr(drafts, "MAX_WAITING", 2)
    draft = prepare(books, sent(), tmp_path / "a.sqlite", today=TODAY)
    drafts.save(draft)
    drafts.save(draft)
    with pytest.raises(FinanceError, match="2 drafts are waiting"):
        drafts.save(draft)


# --------------------------------------------------------------------------- importing


def test_a_draft_is_imported_like_a_statement(books):
    add_rule(books, "rent", "Expenses:Rent")
    draft = replace(prepare(books, sent([replace(LINES[0]), replace(LINES[1], category="Expenses:Home"), *LINES[2:]]), LEDGER, today=TODAY), sha256="f" * 64)
    preview = import_draft(books, draft, dry_run=True, add_opening=True)
    assert [(r.counter_account, r.how) for r in preview.rows[1:]] == [
        ("Expenses:Rent", "rule #1"),  # the user's rule before the assistant's suggestion
        (GROCERIES, "suggested"), ("Expenses:Uncategorized", "uncategorized"), (CARD, "suggested"),
    ]
    assert preview.balance_check.ok and preview.opening == (date(2026, 11, 2), D(5000)) and not preview.written
    result = import_draft(books, draft, add_opening=True, overrides={4: GROCERIES})
    assert result.written and result.added == 5 and result.balance_check.ok
    batch = books.get(ImportBatch, result.batch_id)
    assert (batch.file_name, batch.source, batch.file_sha256) == ("november.pdf", "Assistant draft", "f" * 64)
    assert batch.statement_balance == D("20499.20") and batch.statement_end == date(2026, 11, 9)
    assert set(books.scalars(select(Transaction.source).where(Transaction.import_key.is_not(None)))) == {"assistant:november.pdf"}
    assert account_balance(books, find_account(books, BANK), date(2026, 11, 30)) == {"TRY": D("20499.20")}
    again = import_draft(books, draft)
    assert again.added == 0 and again.duplicates == 5 and again.alike == 0


def bank_file(lines) -> Statement:
    """The same movements in the bank's own words."""
    return Statement("Sample Bank", "xlsx", tuple(replace(x, description=f"{x.description} REF {k}", category=None) for k, x in enumerate(lines)))


def test_a_movement_is_booked_once_whoever_read_it(books, tmp_path):
    file = tmp_path / "bank.xlsx"
    draft = prepare(books, sent(), LEDGER, today=TODAY)
    assert import_draft(books, draft, add_opening=True).added == 5
    # the bank's file later: the two lines alike are two transactions, both there
    result = import_statement(books, bank_file(LINES), file, BANK)
    assert result.added == 0 and result.alike == 5 and result.balance_check.ok
    # a third payment of the same day and amount is a new one
    third = [*LINES[:4], line(5, "SAMPLE MARKET 12", "-1250.40", "26248.80"), replace(LINES[4], balance=D("19248.80"))]
    result = import_statement(books, bank_file(third), file, BANK, dry_run=True)
    assert result.new == 1 and result.alike == 5


def test_a_draft_does_not_repeat_the_banks_file_nor_what_was_entered(books, tmp_path):
    file = tmp_path / "bank.xlsx"
    opening_balance(books, BANK, D(5000), date(2026, 11, 1))
    record_expense(books, D("1250.40"), GROCERIES, BANK, date(2026, 11, 5), "by hand")
    assert import_statement(books, bank_file(LINES[:2]), file, BANK).added == 2
    result = import_draft(books, prepare(books, sent(), LEDGER, today=TODAY))
    assert result.added == 2 and result.alike == 3 and result.balance_check.ok
    # the bank's files are not compared by day and amount among themselves
    other = Statement("Sample Bank", "xlsx", (line(5, "ANOTHER SHOP", "-1250.40"),))
    result = import_statement(books, other, file, BANK, dry_run=True)
    assert result.new == 0 and result.alike == 1  # it is the draft's line
    other = Statement("Sample Bank", "xlsx", (line(3, "ANOTHER RENT", -15000),))
    assert import_statement(books, other, file, BANK, dry_run=True).new == 1


def test_a_transfer_already_there_is_not_used_twice(books):
    """The draft's line is the transfer the other account's file has booked; its neighbour of the next day is not."""
    rows = [Row(1, date(2026, 11, 9), "to savings", D(-500), counter_account=SAVINGS)]
    import_rows(books, rows, path=__file__, source="CSV", transaction_source="csv:x", account=BANK)
    lines = [line(9, "FROM CHECKING", 500, category=BANK), line(10, "FROM CHECKING", 500, category=BANK)]
    result = import_draft(books, prepare(books, sent(lines, SAVINGS), LEDGER, today=TODAY), dry_run=True)
    assert [(r.duplicate, r.how.split(" #")[0]) for r in result.rows] == [(True, "same day and amount as"), (False, "suggested")]


def test_a_suggestion_the_ledger_no_longer_has_is_dropped(books):
    draft = prepare(books, sent(), LEDGER, today=TODAY)
    find_account(books, GROCERIES).path = "Expenses:Food:Shopping"
    books.flush()
    result = import_draft(books, draft, dry_run=True)
    assert result.rows[2].how == "uncategorized" and not result.errors


# --------------------------------------------------------------------------- cards


def test_a_card_statement_owes_what_it_has_billed(books):
    """A printed debt is a positive number; purchases in installments are owed whole in the ledger, and only what was
    billed of them on the statement."""
    opening_balance(books, CARD, D(2000), date(2026, 10, 15))
    lines = [
        line(1, "PAYMENT THANK YOU", 2000, kind="payment"),
        line(3, "SAMPLE ELECTRONICS 1/6", -500, installment=1, installment_count=6),
        line(8, "SAMPLE CAFE", "-120.50", installment=1, installment_count=1),
        line(15, "INTEREST", -30),
    ]
    period = (date(2026, 10, 16), date(2026, 11, 15))
    draft = prepare(books, sent(lines, CARD, opening=D(2000), closing=D("650.50"), period=period), LEDGER, today=TODAY)
    assert draft.card and draft.opening == D(-2000) and draft.reading.ok and draft.lines[2].installment is None
    for dry in (True, False):
        result = import_draft(books, draft, dry_run=dry, payments_from=BANK)
        assert result.balance_check.ok, (dry, result.balance_check)
        assert result.balance_check.bank == D("650.50") and result.balance_check.card and result.installment_purchases == 1
    (plan,) = plans(books)
    assert (plan.total, plan.count, plan.first_due) == (D(3000), 6, date(2026, 11, 1))
    assert account_balance(books, find_account(books, CARD), period[1]) == {"TRY": D("-3150.50")}
    assert bank_differences(books) == []  # nor does the start page miss the installments to come
    # next month the second installment is counted already, whichever day the bank prints with it
    for on in (date(2026, 12, 3), date(2026, 11, 3)):
        lines = [
            StatementLine(on, "SAMPLE ELECTRONICS 2/6", D(-500), installment=2, installment_count=6),
            StatementLine(date(2026, 12, 9), "SAMPLE CAFE", D("-80")),
        ]
        december = prepare(
            books, sent(lines, CARD, opening=D("650.50"), closing=D("1230.50"), period=(date(2026, 11, 16), date(2026, 12, 15))),
            LEDGER, today=date(2026, 12, 20),
        )
        assert december.lines[0].date == date(2026, 12, 3) and december.lines[0].purchase_date in (None, date(2026, 11, 3))
        result = import_draft(books, december, dry_run=True)
        assert result.covered_installments == 1 and result.new == 1 and result.balance_check.ok


def test_a_new_card_starts_at_what_its_statement_owed(books):
    lines = [line(20, "FRIDGE 1/6", -2500, installment=1, installment_count=6, category="Expenses:Home"), line(28, "PAYMENT", 9000)]
    draft = prepare(books, sent(lines, CARD, opening=D(9000), closing=D(2500)), LEDGER, today=TODAY)
    for dry in (True, False):
        result = import_draft(books, draft, dry_run=dry, add_opening=True)
        assert result.opening == (date(2026, 11, 20), D(9000)) and result.balance_check.ok, dry
    assert account_balance(books, find_account(books, CARD), date(2026, 11, 30)) == {"TRY": D(-15000)}
    # an installment purchase goes into an expense category, whatever its reader suggests
    odd = [replace(lines[0], category="Income:Salary", date=date(2026, 11, 21), amount=D(-90))]
    assert import_draft(books, prepare(books, sent(odd, CARD), LEDGER, today=TODAY), dry_run=True).rows[0].how.startswith("uncategorized")


def test_an_installment_of_an_older_purchase_belongs_to_its_statement(books):
    """Printed with the day of a purchase the ledger does not know, it is booked in the month it is billed."""
    lines = [
        StatementLine(date(2026, 7, 31), "OLD PURCHASE 5/6", D(-100), installment=5, installment_count=6),
        line(20, "CAFE", -50), line(28, "CAFE", -60),
    ]
    draft = prepare(books, sent(lines, CARD), LEDGER, today=TODAY)
    assert [(x.date, x.purchase_date) for x in draft.lines] == [
        (date(2026, 11, 20), None), (date(2026, 11, 28), date(2026, 7, 31)), (date(2026, 11, 28), None),
    ]
    assert draft.billed == (1,) and not draft.misplaced and codes(draft)["billed"] == NOTE
    result = import_draft(books, draft)
    assert result.added == 3 and result.older_installments == 1
    tx = books.scalar(select(Transaction).where(Transaction.description == "OLD PURCHASE 5/6"))
    assert tx.note == "Installment 5/6 of a purchase of 600 on 2026-07-31"


def test_an_installment_plan_is_found_from_one_installment(books):
    record_installment_purchase(books, D(1000), "Expenses:Home", CARD, date(2026, 9, 10), "Chair", 3)
    card = find_account(books, CARD)
    # 333.34 + 333.33 + 333.33: worked out from one of them the total is off by the kuruş of the first
    for part, found in ((D("333.34"), True), (D("333.33"), True), (D("333.30"), False)):
        plan = matching_plan(books, card, part * 3, 3, date(2026, 9, 10), slack=D("0.06"))
        assert (plan is not None) is found
    assert matching_plan(books, card, D("999.99"), 3, date(2026, 9, 10)) is None
    assert billed_after(D(1000), 3, date(2026, 9, 1), date(2026, 9, 10), date(2026, 9, 9)) == D(1000)
    assert billed_after(D(1000), 3, date(2026, 9, 1), date(2026, 9, 10), date(2026, 9, 10)) == D("666.66")
    assert billed_after(D(1000), 3, date(2026, 10, 1), date(2026, 9, 30), date(2026, 11, 29)) == D("666.66")
    assert billed_after(D(1000), 3, date(2026, 10, 1), date(2026, 8, 31), date(2026, 11, 30)) == D("333.33")


# --------------------------------------------------------------------------- the commands


def test_the_draft_commands(tmp_path, monkeypatch, fixtures):
    monkeypatch.setenv("COLUMNS", "200")
    db = tmp_path / "ledger.sqlite"
    create_ledger(db)
    engine = make_engine(db)
    with session_scope(engine) as s:
        create_account(s, BANK, kind="checking", commodity="TRY")
        create_account(s, CARD, kind="credit_card", commodity="TRY")
        create_account(s, GROCERIES)
        drafts.save(prepare(s, sent(opening=D(5000)), db, today=TODAY, reader="helper 2"))
        drafts.save(prepare(s, sent([line(3, "X", -5)]), db, today=TODAY))
    engine.dispose()

    def run(*args):
        result = CliRunner().invoke(app, ["-d", str(db), "draft", *args])
        return result.exit_code, " ".join(result.output.split())

    code, text = run("list")
    assert code == 0 and "november.pdf" in text and "look at it" in text and "ok" in text
    code, text = run("show", "1", "--opening")
    assert code == 0 and "Draft 1: november.pdf into Assets:Bank:Checking, 2026-11-02 – 2026-11-09, 5 lines; balance 5,000.00 → 20,499.20" in text
    assert "(read by helper 2, " in text and "agree with all 5 amounts" in text and "Dry run: 5 new" in text
    code, text = run("check", "2", str(fixtures / "ziraat_card.pdf"))
    assert code == 0 and "A figure is not in the PDF's own text, line 1" in text
    code, text = run("import", "1", "--opening")
    assert code == 0 and "5 transactions added" in text and "the ledger's is the same" in text
    assert len(list(config.backup_dir().iterdir())) == 1
    code, text = run("import", "1")
    assert code == 1 and "There is no draft 1" in text
    code, text = run("discard", "2")
    assert code == 0 and "Draft 2 discarded" in text
    assert "No draft is waiting" in run("list")[1]


def test_days_after_the_last_line_do_not_matter_for_the_figures(books):
    """The bank's balance is that of the end of the period; a period that is not over ends today."""
    draft = prepare(books, sent(period=(date(2026, 11, 1), date(2026, 11, 30))), LEDGER, today=TODAY)
    result = import_draft(books, draft, add_opening=True, dry_run=True)
    assert result.balance_check.on == min(date(2026, 11, 30), max(date.today(), date(2026, 11, 9)))
    assert timedelta(0) <= result.balance_check.on - date(2026, 11, 9)
