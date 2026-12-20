"""A transfer between one's own accounts stands on both accounts' statements: it is booked once, whichever comes first
and whenever somebody says what it is."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import event, func, select

from financeproject.errors import FinanceError
from financeproject.ingest.importer import Row, import_rows, undo_import
from financeproject.ingest.review import accept_confident, categorize, review
from financeproject.ingest.rules import (
    add_rule,
    apply_rules_to_uncategorized,
    compile_pattern,
    load_rules,
    match,
)
from financeproject.ledger.accounts import create_account, find_account
from financeproject.ledger.history import DELETE, RECATEGORIZE, history_of
from financeproject.ledger.installments import record_installment_purchase
from financeproject.ledger.loans import define_loan
from financeproject.ledger.models import Transaction
from financeproject.ledger.queries import (
    account_balance,
    commodity_totals,
    uncategorized_count,
)
from financeproject.ledger.transactions import (
    delete_transaction,
    opening_balance,
    record_expense,
    record_transfer,
)

BANK, CARD = "Assets:Bank:Checking", "Liabilities:Credit Card:Bonus"
DAY = date(2026, 7, 27)


@pytest.fixture
def book(session):
    """A bank account with 20,000 and a card that owes 5,000."""
    s = session
    create_account(s, BANK, kind="checking")
    create_account(s, CARD, kind="credit_card")
    create_account(s, "Expenses:Food:Groceries")
    opening_balance(s, "Checking", D(20000), date(2026, 6, 1))
    opening_balance(s, "Bonus", D(5000), date(2026, 6, 1))
    return s


def lines(s, account: str, *rows: tuple, dry_run: bool = False):
    """Import (day, text, amount[, counter account]) lines of a statement of ``account``."""
    read = [
        Row(i, on, text, D(amount), counter_account=other[0] if other else None)
        for i, (on, text, amount, *other) in enumerate(rows, 1)
    ]
    return import_rows(s, read, path=Path("list"), source="test", transaction_source="test", account=account, dry_run=dry_run)


def balances(s) -> tuple[D, D]:
    assert all(v == 0 for v in commodity_totals(s).values())
    return tuple(account_balance(s, find_account(s, a), date(2026, 12, 31)).get("TRY", D(0)) for a in (BANK, CARD))


PAID = (D(15000), D(0))
"""The balances after the card's 5,000 were paid from the bank, once."""
AT_BANK = (DAY, "KREDI KARTI ODEMESI", -5000)
AT_CARD = (DAY - timedelta(days=1), "ODEME TESEKKURLER", 5000)


def test_the_other_side_completes_a_line_without_a_category(book):
    """The bank's line came first and nobody knew what it was; then the card's list said it was paid from the bank."""
    s = book
    bank = lines(s, BANK, AT_BANK)
    assert bank.uncategorized == 1
    number = s.scalar(select(func.max(Transaction.id)))
    before = s.scalar(select(func.count()).select_from(Transaction))
    card = lines(s, CARD, (*AT_CARD, BANK), dry_run=True)
    assert (card.matched_transfers, card.completed) == (0, [(DAY, D(5000))]) and balances(s) == (D(15000), D(-5000))
    card = lines(s, CARD, (*AT_CARD, BANK))
    assert card.rows[0].how == f"transfer #{number}" and card.rows[0].duplicate and card.added == 0
    assert balances(s) == PAID and s.scalar(select(func.count()).select_from(Transaction)) == before
    assert uncategorized_count(s) == 0 and history_of(s, number)[0].action == RECATEGORIZE
    # both lists again: nothing new
    assert lines(s, CARD, (*AT_CARD, BANK)).added == lines(s, BANK, AT_BANK).added == 0 and balances(s) == PAID


def test_a_line_without_a_category_finds_the_whole_transfer(book):
    """The card's list came first and booked both sides; the bank's line has no rule, but it is the same movement."""
    s = book
    assert lines(s, CARD, (*AT_CARD, BANK)).added == 1 and balances(s) == PAID
    bank = lines(s, BANK, AT_BANK)
    assert bank.matched_transfers == 1 and bank.added == 0 and bank.rows[0].counter_account == CARD
    assert balances(s) == PAID
    # another amount, another week, or a category of its own: something else
    other = lines(s, BANK, (DAY, "HAVALE", -5001), (DAY + timedelta(days=9), "HAVALE", -5000), (DAY, "MARKET", -5000, "Expenses:Food:Groceries"))
    assert other.added == 3


def test_transfers_entered_by_hand_are_found_on_the_statement(book):
    s = book
    record_transfer(s, D(5000), "Checking", "Bonus", DAY, "Paying the card")
    assert lines(s, BANK, AT_BANK).matched_transfers == 1 and balances(s) == PAID
    # the payout of a loan is one too
    define_loan(s, "Car loan", "Liabilities:Loans:Car", principal=D(100000), count=12, first_due=date(2026, 8, 20),
                monthly_rate=D("0.03"), kind="consumer_loan", disbursed=date(2026, 7, 20), disburse_to="Checking")
    paid_out = lines(s, BANK, (date(2026, 7, 20), "KREDI KULLANDIRIM", 100000))
    assert paid_out.matched_transfers == 1 and balances(s)[0] == D(115000)


@pytest.mark.parametrize("by_hand, listed", [("700", "700.00"), ("1250.50", "1250.5"), ("0.75", "0.75"), ("999.99", "999.990")])
def test_an_amount_is_the_same_however_it_is_written(book, by_hand, listed):
    """Amounts are stored as they were written, and the ledger is asked only for those that can be the other side."""
    s = book
    record_transfer(s, D(by_hand), "Checking", "Bonus", DAY, "Paying the card")
    for account, sign in ((BANK, "-"), (CARD, "")):
        assert lines(s, account, (DAY, "ODEME", sign + listed), (DAY, "MARKET", "-3")).matched_transfers == 1


def test_the_ledger_is_not_asked_once_for_every_line(book):
    asked = []
    event.listen(book.get_bind(), "before_cursor_execute", lambda *args: asked.append(args[2]))

    def statements(rows: int) -> int:
        lines(book, BANK, *((DAY + timedelta(days=i), f"SHOP {rows} {i}", -(i + 10)) for i in range(rows)))
        book.expunge_all()
        asked.clear()
        assert len(review(book)) == uncategorized_count(book) >= rows
        return len(asked)

    assert statements(5) == statements(60)


def test_a_rule_joins_the_two_lines(book):
    """Neither list knew; a rule made later says where the bank's line went. The card's line is the same movement."""
    s = book
    lines(s, BANK, AT_BANK, (DAY, "MARKET 12", -300))
    lines(s, CARD, AT_CARD, (DAY, "MARKET 99", -70))
    assert uncategorized_count(s) == 4
    card_line = s.scalar(select(Transaction.id).where(Transaction.description == AT_CARD[1]))
    add_rule(s, "kredi karti odemesi", "Bonus")
    placed = apply_rules_to_uncategorized(s)
    assert len(placed) == 1 and placed.joined == [card_line] and placed.held == []
    assert history_of(s, card_line)[0].action == DELETE  # with a copy of it
    assert uncategorized_count(s) == 2 and balances(s) == (D(14700), D(-70))
    # the card's list again (the next one has the same days in it): its line is not booked a second time
    again = lines(s, CARD, AT_CARD, (DAY, "MARKET 99", -70))
    assert again.added == 0 and again.matched_transfers == 1 and balances(s) == (D(14700), D(-70))


def test_a_transfer_that_is_in_twice_already_is_shown_not_repeated(book):
    s = book
    lines(s, BANK, AT_BANK)
    twice = s.scalar(select(func.max(Transaction.id)))
    whole = record_transfer(s, D(5000), "Checking", "Bonus", DAY, "Paying the card").id  # entered by hand as well
    (item,) = review(s)
    assert (item.booked, item.suggestion, item.confident) == (whole, None, False)
    add_rule(s, "kredi karti", "Bonus")
    (item,) = review(s)
    assert (item.booked, item.suggestion.path, item.confident) == (whole, CARD, False)
    assert len(accept_confident(s)) == 0
    placed = apply_rules_to_uncategorized(s)
    assert len(placed) == 0 and [(tx.id, booked) for tx, booked in placed.held] == [(twice, whole)]
    with pytest.raises(FinanceError, match=f"#{whole} already holds the transfer of #{twice}"):
        categorize(s, twice, "Bonus")
    assert uncategorized_count(s) == 1
    delete_transaction(s, twice)
    assert balances(s) == PAID


def test_two_equal_payments_of_one_account_are_two(book):
    """The second one was taken for the first when it came with the next statement, and lost."""
    s = book
    add_rule(s, "kredi karti odemesi", "Bonus")
    assert lines(s, BANK, AT_BANK).added == 1
    assert lines(s, BANK, (DAY + timedelta(days=2), AT_BANK[1], -5000)).added == 1
    assert balances(s) == (D(10000), D(5000))
    # on the card's list both are there already, each with its own
    card = lines(s, CARD, AT_CARD, (DAY + timedelta(days=2), AT_CARD[1], 5000), (DAY + timedelta(days=2), "IADE", 5000))
    assert card.matched_transfers == 2 and card.added == 1
    # categorized by hand it is the same: two lines of one account are never one transfer
    first, second = (record_expense(s, D(40), "Expenses:Uncategorized", "Checking", DAY, "TO THE CARD").id for _ in range(2))
    assert categorize(s, first, "Bonus")[1] is None and categorize(s, second, "Bonus")[1] is None


def test_the_nearest_day_is_the_other_side(book):
    s = book
    lines(s, CARD, (*AT_CARD, BANK))
    bank = lines(s, BANK, (DAY - timedelta(days=3), "HAVALE ALI", -5000), (DAY, AT_BANK[1], -5000))
    assert [r.duplicate for r in bank.rows] == [False, True]


def test_a_line_chosen_to_be_a_transfer_takes_the_other_one_along(book):
    s = book
    lines(s, BANK, AT_BANK)
    lines(s, CARD, AT_CARD)
    items = {item.account.path: item for item in review(s)}
    tx, joined = categorize(s, items[CARD].transaction.id, "Checking")
    assert joined == items[BANK].transaction.id and balances(s) == PAID and uncategorized_count(s) == 0
    assert lines(s, BANK, AT_BANK).added == 0


def test_an_installment_purchase_is_not_the_side_of_a_transfer(book):
    s = book
    purchase = record_installment_purchase(s, D(900), "Expenses:Uncategorized", "Bonus", DAY, "PHONE", 3)
    add_rule(s, "nakit avans", "Bonus")
    assert lines(s, BANK, (DAY, "NAKIT AVANS", 900)).added == 1 and s.get(Transaction, purchase.id) is not None


def test_rules_that_cannot_be_meant_are_passed_over(book):
    """The rule for the bank's line is in the text of the card's own list too: there it made a transfer from the card
    to itself, and the payment was lost. A rule to an account of another unit stopped the whole page."""
    s = book
    create_account(s, "Assets:FX:Dollars", kind="fx", commodity="USD")
    add_rule(s, "odeme", "Bonus", priority=2)
    add_rule(s, "doviz", "Dollars", priority=1)
    add_rule(s, "doviz alim", "Groceries")
    card = lines(s, CARD, AT_CARD)
    assert card.rows[0].how == "uncategorized" and balances(s)[1] == D(0)
    bank = lines(s, BANK, (DAY, "DOVIZ ALIM", -100), (DAY, "DOVIZ SATIS", -200))
    assert [r.counter_account for r in bank.rows] == ["Expenses:Food:Groceries", "Expenses:Uncategorized"] and bank.written
    assert {item.how for item in review(s)} == {""} and len(apply_rules_to_uncategorized(s)) == 0
    refused = lines(s, BANK, (DAY, "X", -1, BANK))
    assert refused.errors == [f"line 1: the other account of a movement on {BANK} cannot be that account itself"]


def test_regular_expressions_keep_their_meaning(book):
    """Folding made small letters of the whole expression: ``\\S`` (no space) became ``\\s`` (a space)."""
    text = "migros 1234 kadikoy"
    for pattern, matches in (
        (r"^\S+ \d+", True), (r"^\S+\d", False), (r"^\D+$", False), (r"\bKADIKÖY\b", True), (r"\BKADIKÖY", False),
        (r"(?P<Shop>MİGROS)  \d", True), (r"mi\w+\W\d", True), (r"[A-Z]{6}\. x", False), (r"1234\ kadıköy", True),
    ):
        assert bool(compile_pattern(pattern).search(text)) is matches, pattern
    s = book
    add_rule(s, r"^MİGROS \d+ \S+$", "Groceries", is_regex=True)
    assert match(load_rules(s), "MİGROS 1234 KADIKÖY").account.path == "Expenses:Food:Groceries"
    assert match(load_rules(s), "MİGROS 1234 KADIKÖY İST") is None


def test_undoing_an_import_leaves_what_it_completed(book):
    s = book
    lines(s, BANK, AT_BANK)
    card = lines(s, CARD, (*AT_CARD, BANK), (DAY, "MARKET 99", -70))
    assert undo_import(s, card.batch_id) == 1 and balances(s) == PAID  # the bank did pay the card
