"""What needs attention in the ledger, for the start page.

Each alert has a code, a severity and its numbers; the interface words it.

- ``no_accounts``, ``no_transactions``: the ledger is new.
- ``uncategorized``: transactions waiting for a category.
- ``unusual``: payments of the last 30 days that cost more than expected, were charged twice or went to a payee
  not seen before (``reports.anomalies``; the lighter findings are left to the page of unusual payments).
- ``missing_price``: holdings without any price, left out of net worth.
- ``stale_price``: holdings valued with a price older than a week.
- ``bank_difference``: the ledger's balance at the end of the last imported
  statement of an account differs from the bank's (a transaction was deleted
  or changed since, or one is missing). A card's statement is compared with
  what the card has billed by then, without the installments to come.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from financeproject.core.kinds import BALANCE_SHEET_TYPES, LIABILITY
from financeproject.core.valuation import NetWorth
from financeproject.ledger.installments import not_billed_by
from financeproject.ledger.models import Account, ImportBatch, Transaction
from financeproject.ledger.queries import account_balance, uncategorized_count
from financeproject.reports.anomalies import WARNING as UNUSUAL
from financeproject.reports.anomalies import scan as scan_unusual

INFO, WARNING, CRITICAL = "info", "warning", "critical"


@dataclass(frozen=True)
class Alert:
    code: str
    severity: str
    params: dict = field(default_factory=dict)


def bank_differences(session: Session) -> list[tuple[ImportBatch, Decimal]]:
    """For every account, its last import with a bank balance, when the ledger now differs from it."""
    latest: dict[int, ImportBatch] = {}
    batches = session.scalars(
        select(ImportBatch)
        .where(ImportBatch.undone_at.is_(None), ImportBatch.statement_balance.is_not(None), ImportBatch.account_id.is_not(None))
        .order_by(ImportBatch.statement_end, ImportBatch.id)
    )
    for batch in batches:
        latest[batch.account_id] = batch
    out = []
    for batch in latest.values():
        account, commodity = batch.account, batch.account.commodity_code or "TRY"
        ledger = account_balance(session, account, batch.statement_end).get(commodity, Decimal(0))
        if account.type == LIABILITY:  # a card's statement owes only what it has billed of the purchases in installments
            ledger += not_billed_by(session, account, batch.statement_end)
        if ledger != batch.statement_balance:
            out.append((batch, ledger - batch.statement_balance))
    return out


UNUSUAL_DAYS = 30
"""How far back the start page looks for unusual payments."""


def alerts(session: Session, net_worth: NetWorth, today: date, simple: list | None = None) -> list[Alert]:
    """The alerts of the ledger; ``simple`` is ``ingest.learn.simple_transactions(session)`` when the caller has it."""
    out: list[Alert] = []
    accounts = session.scalar(select(func.count()).select_from(Account).where(Account.type.in_(BALANCE_SHEET_TYPES)))
    if not accounts:
        return [Alert("no_accounts", INFO)]
    if not session.scalar(select(func.count()).select_from(Transaction)):
        return [Alert("no_transactions", INFO)]
    for batch, difference in bank_differences(session):
        out.append(
            Alert(
                "bank_difference",
                CRITICAL,
                {"account": batch.account.path, "on": batch.statement_end, "difference": difference, "file": batch.file_name},
            )
        )
    if count := uncategorized_count(session):
        out.append(Alert("uncategorized", WARNING, {"count": count}))
    unusual = {f.transaction_id for f in scan_unusual(session, today, UNUSUAL_DAYS, simple=simple).findings if f.severity == UNUSUAL}
    if unusual:
        out.append(Alert("unusual", WARNING, {"count": len(unusual)}))
    if net_worth.missing:
        out.append(Alert("missing_price", WARNING, {"accounts": list(net_worth.missing)}))
    if net_worth.stale:
        out.append(Alert("stale_price", INFO, {"accounts": list(net_worth.stale)}))
    return out
