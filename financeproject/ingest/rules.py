"""Categorization rules: "description contains X → account Y".

Matching ignores case, accents and Turkish letters (``MİGROS`` matches the
rule ``migros``). Rules with a higher priority are tried first; among equals
the older rule wins. A rule can also be a regular expression: its letters are
folded like the description's, what its escapes mean is not (``\\S`` stays
"anything but a space").
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from financeproject.core.text import fold, fold_letters
from financeproject.errors import FinanceError
from financeproject.ingest.transfers import Placed, place_all
from financeproject.ledger.accounts import find_account
from financeproject.ledger.db import UNCATEGORIZED_EXPENSE, UNCATEGORIZED_INCOME
from financeproject.ledger.models import Account, Posting, Rule, Transaction


@dataclass(frozen=True, slots=True)
class CompiledRule:
    rule_id: int
    account: Account
    matcher: re.Pattern | str

    def matches(self, folded_text: str) -> bool:
        if isinstance(self.matcher, str):
            return self.matcher in folded_text
        return self.matcher.search(folded_text) is not None


_KEPT = re.compile(r"(\\.|\(\?P)", re.DOTALL)
"""What has a meaning of its own in a regular expression, in which capital and small letters differ."""


def compile_pattern(pattern: str) -> re.Pattern:
    """A rule's regular expression, for folded texts."""
    parts = _KEPT.split(pattern.strip())
    return re.compile("".join(p if i % 2 else re.sub(r"\s+", " ", fold_letters(p)) for i, p in enumerate(parts)))


def add_rule(session: Session, pattern: str, account: str | Account, is_regex: bool = False, priority: int = 0) -> Rule:
    if not pattern.strip():
        raise FinanceError("The rule text cannot be empty.")
    if is_regex:
        try:
            compile_pattern(pattern)
        except re.error as exc:
            raise FinanceError(f"Invalid regular expression: {exc}") from exc
    target = find_account(session, account)
    rule = Rule(pattern=pattern.strip(), is_regex=is_regex, account=target, priority=priority)
    session.add(rule)
    session.flush()
    return rule


def delete_rule(session: Session, rule_id: int) -> None:
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise FinanceError(f"No rule #{rule_id}")
    session.delete(rule)


def load_rules(session: Session) -> list[CompiledRule]:
    rules = session.scalars(
        select(Rule).options(selectinload(Rule.account)).order_by(Rule.priority.desc(), Rule.id)
    )
    return [
        CompiledRule(r.id, r.account, compile_pattern(r.pattern) if r.is_regex else fold(r.pattern))
        for r in rules
    ]


def match(
    rules: list[CompiledRule], text: str, own: Collection[int] = (), commodity: str | None = None
) -> CompiledRule | None:
    """The first rule whose text is in ``text``.

    Rules that cannot be meant are passed over: one that points to an account of ``own`` (the ids of the accounts the
    money moved on: a rule that sends card payments to the card says nothing about the card's own list), or to an
    account that holds another unit than ``commodity``.
    """
    key = fold(text)
    for rule in rules:
        if rule.account.id in own or (commodity and rule.account.commodity_code not in (None, commodity)):
            continue
        if rule.matches(key):
            return rule
    return None


def rule_matches(session: Session) -> list[tuple[Transaction, Posting, CompiledRule]]:
    """Uncategorized postings and the first rule that matches their transaction."""
    rules = load_rules(session)
    if not rules:
        return []
    placeholders = [
        a.id for a in session.scalars(select(Account).where(Account.path.in_([UNCATEGORIZED_EXPENSE, UNCATEGORIZED_INCOME])))
    ]
    postings = session.scalars(
        select(Posting)
        .where(Posting.account_id.in_(placeholders))
        .options(selectinload(Posting.transaction).selectinload(Transaction.postings))
    )
    out = []
    for posting in postings:
        tx = posting.transaction
        own = {p.account_id for p in tx.postings if p is not posting}
        rule = match(rules, " ".join(filter(None, [tx.description, tx.payee])), own, posting.commodity_code)
        if rule is not None and rule.account.id != posting.account_id:
            out.append((tx, posting, rule))
    return out


def apply_rules_to_uncategorized(session: Session) -> Placed:
    """Move postings from the ``Uncategorized`` accounts to the account of the first matching rule."""
    return place_all(session, [(posting, rule.account) for _, posting, rule in rule_matches(session)])
