"""Budgets: this month's budgets of the categories, setting and removing one, suggestions from the spending. The
page is the command ``finance budget``."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request

from financeproject import config
from financeproject.core.dates import add_months, month_start
from financeproject.errors import FinanceError
from financeproject.reports.basket import categories
from financeproject.reports.budgets import (
    FIXED,
    OK,
    OVER,
    PRICES,
    TIGHT,
    budget_report,
    budget_rows,
    remove_budget,
    set_budget,
    suggestions,
)
from financeproject.web.app import flash, ledger_session, money, redirect, render, short
from financeproject.web.forms import amount_value, month_value, optional
from financeproject.web.i18n import translator

router = APIRouter()

STATUS = {OK: ("good", "ok"), TIGHT: ("warning", "tight"), OVER: ("critical", "over")}
TEXTS = (*(label for _, label in STATUS.values()),)
"""Texts this module translates through a variable (the translation test reads them)."""


def _month(text: str) -> date:
    return month_value(text) if optional(text) else month_start(date.today())


def _page(request: Request, month: date, form: dict | None = None, error: str | None = None, status: int = 200):
    _ = translator(config.language())
    with ledger_session(request) as s:
        r = budget_report(s, month)
        rows = budget_rows(s)
        ideas = suggestions(s)
        paths = categories(s)
    lines = [
        {"line": line, "tone": STATUS[line.status][0], "status": _(STATUS[line.status][1])} for line in r.lines
    ]
    today = date.today()
    return render(
        request, "budgets.html", status, section="budgets", r=r, lines=lines, rows=rows, ideas=ideas,
        options=[{"value": p, "label": short(p)} for p in paths], form=form or {}, error=error,
        month=f"{r.month:%Y-%m}", previous=f"{add_months(r.month, -1):%Y-%m}", following=f"{add_months(r.month, 1):%Y-%m}",
        this_month=f"{month_start(today):%Y-%m}", carried=any(line.row.carry for line in r.lines),
        budget_total=sum(line.budget for line in r.lines), coming_total=sum(line.still_to_come for line in r.lines),
    )


@router.get("/budgets")
def budgets_page(request: Request, month: str = ""):
    try:
        chosen = _month(month)
    except FinanceError as exc:
        return _page(request, month_start(date.today()), error=str(exc), status=400)
    return _page(request, chosen)


@router.post("/budgets")
async def add(request: Request):
    form = await request.form()
    data = {k: v for k, v in form.items() if isinstance(v, str)}
    _ = translator(config.language())
    back = data.get("month", "")
    try:
        start = month_value(data.get("start"), "first month") if optional(data.get("start")) else month_start(date.today())
        with ledger_session(request) as s:
            path, row = set_budget(
                s, data.get("category", ""), amount_value(data.get("amount"), "amount", positive=False), start,
                PRICES if data.get("follows") == PRICES else FIXED, bool(data.get("carry")), optional(data.get("note")),
            )
            amount = row.amount
    except (FinanceError, ValueError) as exc:
        try:
            month = _month(back)
        except FinanceError:
            month = month_start(date.today())
        return _page(request, month, data, str(exc), 400)
    flash(request, "ok", _("Budget set: {category}, {amount} a month from {month}.", category=short(path),
                           amount=money(amount, 0), month=f"{start:%Y-%m}"))
    return redirect("/budgets" + (f"?month={back}" if optional(back) else ""))


@router.post("/budgets/remove")
async def remove(request: Request):
    form = await request.form()
    _ = translator(config.language())
    category = form.get("category")
    back = form.get("month")
    try:
        with ledger_session(request) as s:
            path, _n = remove_budget(s, category if isinstance(category, str) else "")
    except FinanceError as exc:
        flash(request, "error", str(exc))
    else:
        flash(request, "ok", _("Budget removed: {category}.", category=short(path)))
    return redirect("/budgets" + (f"?month={back}" if isinstance(back, str) and optional(back) else ""))
