"""Goals: what is there for each now, what each needs a month, the chance of reaching it; adding, changing and
removing one. The page is the command ``finance goal``."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request

from financeproject import config
from financeproject.core.dates import month_start
from financeproject.errors import FinanceError
from financeproject.reports.forecast import NOTES as FORECAST_NOTES
from financeproject.reports.goals import (
    COVERED,
    LIKELY_NAME,
    MISSED,
    NOTES,
    POSSIBLE,
    REACHED,
    SAVINGS,
    UNLIKELY,
    WORTH,
    goal_report,
    goal_rows,
    remove_goal,
    set_goal,
)
from financeproject.web.app import flash, ledger_session, money, redirect, render
from financeproject.web.forms import amount_value, month_value, optional
from financeproject.web.i18n import translator

router = APIRouter()

STATUS = {
    LIKELY_NAME: "good", POSSIBLE: "warning", UNLIKELY: "critical", REACHED: "good", MISSED: "critical",
    COVERED: "good",
}
ADDED, CHANGED = "Goal added: {name}, {amount} by {month}.", "Goal changed: {name}, {amount} by {month}."
TEXTS = (*STATUS, *NOTES.values(), ADDED, CHANGED)
"""Texts this module translates through a variable (the translation test reads them)."""


def _page(request: Request, form: dict | None = None, error: str | None = None, status: int = 200):
    _ = translator(config.language())
    with ledger_session(request) as s:
        r = goal_report(s)
        rows = goal_rows(s)
    lines = [
        {"line": line, "tone": STATUS.get(line.status, ""), "status": _(line.status) if line.status else ""}
        for line in r.lines
    ]
    notes = [_(FORECAST_NOTES[n.code], **n.args) for n in r.warnings]
    notes += [_(NOTES[code], months=r.months) for code in r.notes]
    growth = r.growth.get(SAVINGS)
    return render(
        request, "goals.html", status, section="goals", r=r, lines=lines, rows=rows, form=form or {}, error=error,
        notes=notes, growth=growth, this_month=f"{month_start(date.today()):%Y-%m}", SAVINGS=SAVINGS, WORTH=WORTH,
    )


@router.get("/goals")
def goals_page(request: Request):
    return _page(request)


@router.post("/goals")
async def add(request: Request):
    form = await request.form()
    data = {k: v for k, v in form.items() if isinstance(v, str)}
    _ = translator(config.language())
    try:
        due = month_value(data.get("due"), "month")
        with ledger_session(request) as s:
            row, new = set_goal(
                s, data.get("name", ""), amount_value(data.get("amount"), "amount"), due,
                WORTH if data.get("counts") == WORTH else SAVINGS, optional(data.get("note")),
            )
            name, amount = row.name, row.amount
    except (FinanceError, ValueError) as exc:
        return _page(request, data, str(exc), 400)
    flash(request, "ok", _(ADDED if new else CHANGED, name=name, amount=money(amount, 0), month=f"{due:%Y-%m}"))
    return redirect("/goals")


@router.post("/goals/remove")
async def remove(request: Request):
    form = await request.form()
    _ = translator(config.language())
    name = form.get("name")
    try:
        with ledger_session(request) as s:
            removed = remove_goal(s, name if isinstance(name, str) else "")
    except FinanceError as exc:
        flash(request, "error", str(exc))
    else:
        flash(request, "ok", _("Goal removed: {name}.", name=removed))
    return redirect("/goals")
