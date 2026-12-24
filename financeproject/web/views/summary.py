"""The summary of a week or a month: ``finance week`` and ``finance month``, as a page."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Query, Request

from financeproject import config
from financeproject.core.dates import month_start
from financeproject.errors import FinanceError
from financeproject.ledger.queries import transaction_date_range
from financeproject.reports.anomalies import WHAT, label_of, what
from financeproject.reports.budgets import OK
from financeproject.reports.summary import (
    AHEAD,
    KINDS,
    NOTES,
    OUTLOOK_DAYS,
    WEEK,
    Summary,
    earlier,
    last_whole,
    period_of,
    summary,
)
from financeproject.web.app import ledger_session, money, percent, render
from financeproject.web.forms import day_value, optional
from financeproject.web.i18n import translator
from financeproject.web.views.budgets import STATUS
from financeproject.web.views.dashboard import coming_text
from financeproject.web.views.reports import TABS

router = APIRouter()

TEXTS = tuple(NOTES.values())
"""Texts this module translates through a variable (the translation test reads them)."""
TOP = 5
"""The categories listed under what made the difference; the others are behind "More details"."""


def _ahead(r: Summary, _) -> list[dict]:
    """What the next days bring, by day: the expected payments and the card bills."""
    out = [
        {"on": u.on, "label": label, "note": note, "amount": u.amount * u.direction, "unit": u.commodity}
        for u in r.coming
        for label, note in [coming_text(u, _, month_start(r.period.end))]
    ]
    out += [
        {
            "on": k.on, "label": _("{card}: card bill", card=k.label), "amount": Decimal(str(round(k.amount, 2))), "unit": "TRY",
            "note": _("so far: what is still to be bought will be added") if k.more else _("statement closed"),
        }
        for k in r.bills
    ]
    return sorted(out, key=lambda x: (x["on"], x["amount"]))


@router.get("/reports/summary")
def summary_page(request: Request, kind: str = WEEK, on: str = Query("", alias="date")):
    _ = translator(config.language())
    today = date.today()
    kind = kind if kind in KINDS else WEEK
    common = {"section": "reports", "tabs": TABS, "tab": "summary", "kind": kind}
    try:
        period = period_of(kind, day_value(on), today) if optional(on) else last_whole(kind, today)
        with ledger_session(request) as s:
            first = transaction_date_range(s)[0]
            if first is None or first > period.end:  # nothing to sum up yet
                return render(request, "reports_summary.html", r=None, error=None, period=period, first=first, **common)
            r = summary(s, period)
    except FinanceError as exc:
        return render(request, "reports_summary.html", 400, r=None, error=str(exc), period=None, first=None, **common)
    c = r.comparison
    saved = r.worth.flows.get("income", Decimal(0)) + r.worth.flows.get("expenses", Decimal(0))
    prices = r.worth.revaluation_total + r.worth.flows.get("exchange", Decimal(0))
    over = [(line, STATUS[line.status][0]) for line in (r.budgets.lines if r.budgets else []) if line.status != OK]
    found = []
    for f in r.unusual.findings:
        code, parts = what(f, money, percent)
        found.append({"f": f, "label": _(label_of(f)), "text": _(WHAT[code], **parts)})
    following = period.last + timedelta(days=1)
    return render(
        request, "reports_summary.html", r=r, error=None, period=period, first=first, c=c, top=TOP,
        previous=earlier(period, 1).start, following=following if following <= today else None,
        ahead=_ahead(r, _), days=AHEAD[kind], outlook_days=OUTLOOK_DAYS,
        missing=[(u, *coming_text(u, _, month_start(period.end))) for u in r.missing],
        unusual=found, over=[line for line, tone in over if tone == "critical"],
        tight=[line for line, tone in over if tone != "critical"],
        saved=saved, prices=prices, other=r.worth.change - saved - prices,
        notes=[_(NOTES[n.code], **n.args) for n in r.notes], **common,
    )
