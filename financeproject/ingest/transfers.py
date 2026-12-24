"""The two sides of a transfer between one's own accounts, booked once.

Money paid from the bank to a card stands on both statements. In the ledger it
is one transaction with a leg in each account, so only one of the two lines may
add one. When the second line comes, the ledger has either

- the **whole** transfer, booked from the other account's statement or entered
  by hand: the line adds nothing; or
- the other account's side alone, **waiting** without a category: the line is
  what it waited for, and its open leg goes to this account.

The two sides have opposite amounts and are at most ``TRANSFER_DAYS`` apart.
Two lines from the statements of the same account are never two sides of one
transfer, however alike: an account shows each movement once.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import Integer, cast, select
from sqlalchemy.orm import Session, selectinload

from financeproject.core.kinds import BALANCE_SHEET_TYPES
from financeproject.errors import LedgerError
from financeproject.ledger.models import Account, ImportLink, Posting, Transaction
from financeproject.ledger.queries import UNCATEGORIZED
from financeproject.ledger.transactions import delete_transaction, move_posting

TRANSFER_DAYS = 3
"""The two sides of a transfer are at most this many days apart."""


@dataclass(frozen=True, slots=True)
class Movement:
    """Money in (positive) or out of an account of one's own."""

    account: Account
    amount: Decimal
    commodity: str
    on: date
    counter: Account | None
    """The account at the other end; ``None`` when nothing says which."""
    statement_of: int | None
    """The account (its id) whose statement shows the movement; ``None`` if it was entered by hand."""
    transaction_id: int | None = None
    """Its transaction, if the ledger has it."""


@dataclass(frozen=True, slots=True)
class OtherSide:
    transaction: Transaction
    open_leg: Posting | None
    """The leg without a category when the transaction is the other account's side alone; ``None`` for a whole transfer."""


def _statement_of(tx: Transaction) -> int | None:
    return tx.import_link.batch.account_id if tx.import_link else None


def pair(session: Session, movements: list[Movement], spoken_for: Iterable[int] = ()) -> dict[int, OtherSide]:
    """The movements (by their place in the list) whose other side is in the ledger, in a transaction that is not one of
    ``spoken_for``.

    Movements with a known other end choose first, then the nearest day; no
    transaction is the other side of two movements. Without a known other end
    only a whole transfer counts: a lone amount on another account could be
    anything.
    """
    if not movements:
        return {}
    margin = timedelta(days=TRANSFER_DAYS)
    # either side of a transfer has a leg of the movement's amount; amounts are stored as text ("700", "700.00"), of which
    # SQLite's cast takes the whole part, as int() does
    whole_parts = {int(m.amount) for m in movements}
    whole: dict[tuple, list[tuple[Transaction, int]]] = defaultdict(list)
    waiting: dict[tuple, list[tuple[Transaction, Posting]]] = defaultdict(list)
    for tx in session.scalars(
        select(Transaction)
        .where(
            Transaction.date >= min(m.on for m in movements) - margin,
            Transaction.date <= max(m.on for m in movements) + margin,
            Transaction.postings.any(cast(Posting.amount, Integer).in_(whole_parts)),
        )
        .options(
            selectinload(Transaction.postings).selectinload(Posting.account),
            selectinload(Transaction.import_link).selectinload(ImportLink.batch),
            selectinload(Transaction.installment_plan),
        )
    ):
        if len(tx.postings) != 2 or tx.postings[0].commodity_code != tx.postings[1].commodity_code:
            continue
        a, b = tx.postings
        for leg, other in ((a, b), (b, a)):
            if leg.account.type not in BALANCE_SHEET_TYPES:
                continue
            key = (leg.account_id, leg.commodity_code, leg.amount)
            if other.account.type in BALANCE_SHEET_TYPES:
                whole[key].append((tx, other.account_id))
            elif other.account.path in UNCATEGORIZED and tx.installment_plan is None:
                waiting[key].append((tx, other))

    found: list[tuple[tuple, int, OtherSide]] = []
    for i, m in enumerate(movements):
        sides = [
            OtherSide(tx, None)
            for tx, other in whole.get((m.account.id, m.commodity, m.amount), ())
            if (m.counter is None or other == m.counter.id) and _statement_of(tx) != m.statement_of
        ]
        if m.counter is not None:
            sides += [OtherSide(tx, leg) for tx, leg in waiting.get((m.counter.id, m.commodity, -m.amount), ())]
        for side in sides:
            apart = abs((side.transaction.date - m.on).days)
            if apart <= TRANSFER_DAYS and side.transaction.id != m.transaction_id:
                order = (m.counter is None, side.open_leg is not None, apart, i, side.transaction.id)
                found.append((order, i, side))
    out: dict[int, OtherSide] = {}
    taken = set(spoken_for)
    for _, i, side in sorted(found, key=lambda x: x[0]):
        if i not in out and side.transaction.id not in taken:
            out[i] = side
            taken.add(side.transaction.id)
    return out


def movement_of(leg: Posting, counter: Account | None) -> Movement | None:
    """The movement of one's own account in a transaction whose other leg is ``leg``, if it has just the two."""
    tx = leg.transaction
    own = [p for p in tx.postings if p is not leg]
    if len(own) != 1 or own[0].account.type not in BALANCE_SHEET_TYPES:
        return None
    return Movement(own[0].account, own[0].amount, own[0].commodity_code, tx.date, counter, _statement_of(tx), tx.id)


class AlreadyBooked(LedgerError):
    """The ledger has the transfer already, from its other side."""

    def __init__(self, transaction_id: int, booked: int):
        super().__init__(
            f"Transaction #{booked} already holds the transfer of #{transaction_id}, from the other account. "
            f"If they are the same movement, delete #{transaction_id}."
        )
        self.booked = booked


def place(session: Session, leg: Posting, account: Account) -> int | None:
    """Put the uncategorized leg of a transaction into ``account``.

    An account of one's own makes the transaction a transfer, whose other side
    may be in the ledger. If it waits there without a category, the two become
    one: that transaction is deleted (the history keeps a copy) and its number
    returned. If the whole transfer is there, nothing changes and
    ``AlreadyBooked`` is raised.
    """
    tx, joined = leg.transaction, None
    if account.type in BALANCE_SHEET_TYPES:
        if any(p.account_id == account.id for p in tx.postings):
            raise LedgerError(f"#{tx.id} is on {account.path} itself: choose the account at the other end.")
        movement = movement_of(leg, account)
        side = pair(session, [movement]).get(0) if movement else None
        if side is not None and side.open_leg is None:
            raise AlreadyBooked(tx.id, side.transaction.id)
        if side is not None:
            joined = side.transaction.id
            delete_transaction(session, joined)
    move_posting(session, leg, account)
    return joined


@dataclass
class Placed:
    """What became of the uncategorized legs that had an account to go to."""

    moved: list[tuple[Transaction, Account]] = field(default_factory=list)
    joined: list[int] = field(default_factory=list)
    """Transactions deleted because they were the other side of one that moved."""
    held: list[tuple[Transaction, int]] = field(default_factory=list)
    """Left as they were, with the transaction that already holds their transfer."""

    def __len__(self) -> int:
        return len(self.moved)


def place_all(session: Session, legs: Iterable[tuple[Posting, Account]]) -> Placed:
    """``place`` for many legs; a transfer the ledger already has is left alone."""
    out = Placed()
    for leg, account in legs:
        tx = leg.transaction
        if tx is None or tx.id in out.joined:
            continue
        try:
            joined = place(session, leg, account)
        except AlreadyBooked as exc:
            out.held.append((tx, exc.booked))
            continue
        out.moved.append((tx, account))
        if joined is not None:
            out.joined.append(joined)
    return out
