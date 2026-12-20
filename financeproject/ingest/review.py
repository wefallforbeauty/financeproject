"""The uncategorized transactions with a suggested category for each, for review.

A suggestion comes from the first matching rule, otherwise from the learned
model (``ingest.learn``) with its probability. Nothing changes until a
suggestion is accepted or another category is chosen; every change is
recorded in the change history.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from financeproject.core.kinds import BALANCE_SHEET_TYPES, EXPENSE, INCOME
from financeproject.errors import LedgerError
from financeproject.ingest import learn
from financeproject.ingest.rules import rule_matches
from financeproject.ingest.transfers import Placed, movement_of, pair, place, place_all
from financeproject.ledger.accounts import find_account
from financeproject.ledger.models import Account, ImportLink, Posting, Transaction
from financeproject.ledger.queries import UNCATEGORIZED


@dataclass(frozen=True)
class ReviewItem:
    transaction: Transaction
    posting: Posting
    """The uncategorized leg."""
    account: Account | None
    """The asset or liability account the money moved through."""
    amount: Decimal
    """The change of that account (money out negative)."""
    suggestion: Account | None
    confidence: float | None
    """The model's probability; ``None`` for a rule."""
    how: str
    """``rule #n``, ``model`` or empty."""
    booked: int | None = None
    """The transaction that holds this line's transfer already, from the other account."""

    @property
    def confident(self) -> bool:
        """True for a rule, or a guess at least as sure as the import's threshold."""
        if self.suggestion is None or self.booked is not None:
            return False
        return self.confidence is None or self.confidence >= learn.DEFAULT_MIN_CONFIDENCE


def review(session: Session) -> list[ReviewItem]:
    """Every uncategorized leg with its suggestion, newest first."""
    rules = {posting.id: rule for _, posting, rule in rule_matches(session)}
    model = learn.train(session)
    postings = session.scalars(
        select(Posting)
        .join(Account, Posting.account_id == Account.id)
        .where(Account.path.in_(UNCATEGORIZED))
        .options(
            selectinload(Posting.transaction).options(
                selectinload(Transaction.postings).selectinload(Posting.account),
                selectinload(Transaction.import_link).selectinload(ImportLink.batch),
            )
        )
    )
    out = []
    for posting in postings:
        tx = posting.transaction
        own = next((p for p in tx.postings if p.account.type in BALANCE_SHEET_TYPES), None)
        suggestion, confidence, how = None, None, ""
        if posting.id in rules:
            rule = rules[posting.id]
            suggestion, how = rule.account, f"rule #{rule.rule_id}"
        elif model is not None and own is not None and len(tx.postings) == 2:
            guess = model.guess(tx.description, tx.payee, own.account_id, own.amount)
            if guess is not None and guess.account.commodity_code in (None, posting.commodity_code):
                suggestion, confidence, how = guess.account, guess.confidence, "model"
        out.append(
            ReviewItem(
                tx, posting, own.account if own else None, own.amount if own else -posting.amount,
                suggestion, confidence, how,
            )
        )
    out.sort(key=lambda item: (item.transaction.date, item.transaction.id), reverse=True)
    # a line that nothing is known about, or that goes to an own account, may be a transfer the ledger has already
    asked = []
    for i, item in enumerate(out):
        if item.suggestion is None or item.suggestion.type in BALANCE_SHEET_TYPES:
            if (movement := movement_of(item.posting, item.suggestion)) is not None:
                asked.append((i, movement))
    for k, side in pair(session, [m for _, m in asked]).items():
        if side.open_leg is None:
            i = asked[k][0]
            out[i] = replace(out[i], booked=side.transaction.id)
    return out


def categorize(session: Session, transaction_id: int, account: str | Account) -> tuple[Transaction, int | None]:
    """Put the uncategorized leg of a transaction into ``account``: a category, or an account of one's own.

    Either kind of category fits either sign: money coming back from a shop (a
    refund) goes to the expense category it was spent on. An account makes the
    transaction a transfer; the second value is the other account's line that
    was joined with it, if one waited in the ledger (``transfers.place``).
    """
    target = find_account(session, account)
    tx = session.get(Transaction, transaction_id)
    leg = next((p for p in tx.postings if p.account.path in UNCATEGORIZED), None) if tx else None
    if leg is None:
        raise LedgerError(f"Transaction #{transaction_id} has no uncategorized leg.")
    if target.type not in (INCOME, EXPENSE, *BALANCE_SHEET_TYPES):
        raise LedgerError(f"Choose an income or expense category, or one of your accounts, not {target.path}.")
    if target.commodity_code and target.commodity_code != leg.commodity_code:
        raise LedgerError(f"{target.path} holds only {target.commodity_code}; this transaction is in {leg.commodity_code}.")
    return tx, place(session, leg, target)


def accept_confident(session: Session) -> Placed:
    """Accept every rule's suggestion and every guess that reaches the threshold."""
    return place_all(session, [(item.posting, item.suggestion) for item in review(session) if item.confident])
