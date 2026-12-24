"""Reports: the balance sheet, income statement, cash flow, where the money went (Sankey), the change in
net worth, household ratios, your inflation, recurring payments, the cash forecast, the scenarios and unusual payments.
Each page is the matching command of the command line. The summary, their first page, is in ``views/summary.py``."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from financeproject import config
from financeproject.core import coicop
from financeproject.core.anomaly import MAX_PAYEE, NEW_LEAST, NEW_MIN_DAYS
from financeproject.core.anomaly import SENSITIVITY as ANOMALY_SENSITIVITY
from financeproject.core.dates import add_months, month_end, month_start
from financeproject.core.kinds import TERMS, TIERS, debt_term
from financeproject.core.recurring import ACTIVE, LATE, STOPPED
from financeproject.errors import FinanceError
from financeproject.ledger.models import Commodity, Person
from financeproject.reports.anomalies import KIND_LABELS as ANOMALY_KINDS
from financeproject.reports.anomalies import WHAT as ANOMALY_WHAT
from financeproject.reports.anomalies import label_of as anomaly_label
from financeproject.reports.anomalies import scan as scan_anomalies
from financeproject.reports.anomalies import what as anomaly_what
from financeproject.reports.balance_sheet import build_balance_sheet
from financeproject.reports.basket import NOTES as BASKET_NOTES
from financeproject.reports.basket import (
    choose_group,
    chosen_groups,
    note_fields,
    personal_inflation,
)
from financeproject.reports.cashflow import LINES, cash_flow
from financeproject.reports.change import UNITS as CHANGE_UNITS
from financeproject.reports.change import networth_change
from financeproject.reports.context import load_market_data
from financeproject.reports.forecast import INTERVALS as FORECAST_INTERVALS
from financeproject.reports.forecast import LABELS as FORECAST_LABELS
from financeproject.reports.forecast import LINES as FORECAST_LINES
from financeproject.reports.forecast import NOTES as FORECAST_NOTES
from financeproject.reports.forecast import PRICE_SOURCES
from financeproject.reports.forecast import backtest as run_backtest
from financeproject.reports.forecast import forecast as run_forecast
from financeproject.reports.income import IncomeStatement, income_statement
from financeproject.reports.ratios import BELOW, DANGER, OK, household_ratios
from financeproject.reports.recurring import recurring, upcoming
from financeproject.reports.sankey import build as build_sankey
from financeproject.reports.scenario import DRAWS as SCENARIO_DRAWS
from financeproject.reports.scenario import EPISODE_NAMES
from financeproject.reports.scenario import INTEREST as SCENARIO_INTEREST
from financeproject.reports.scenario import NOTES as SCENARIO_NOTES
from financeproject.reports.scenario import Event as ScenarioEvent
from financeproject.reports.scenario import scenario as run_scenario
from financeproject.reports.scenario import sensitivity as run_sensitivity
from financeproject.reports.scenario import stress as run_stress
from financeproject.web.app import (
    flash,
    ledger_session,
    money,
    percent,
    price_info,
    redirect,
    render,
    short,
    signed,
)
from financeproject.web.forms import (
    amount_value,
    bounded,
    day_value,
    month_range,
    month_value,
    optional,
    percent_value,
    whole_value,
)
from financeproject.web.i18n import translator
from financeproject.web.views.dashboard import coming_text

router = APIRouter()

TABS = (
    ("summary", "Summary"),
    ("balance-sheet", "Balance sheet"),
    ("income", "Income statement"),
    ("cash-flow", "Cash flow"),
    ("sankey", "Where the money went"),
    ("change", "Change in net worth"),
    ("ratios", "Ratios"),
    ("inflation", "Your inflation"),
    ("recurring", "Recurring payments"),
    ("forecast", "Forecast"),
    ("scenarios", "Scenarios"),
    ("anomalies", "Unusual"),
)
SCENARIO_LINE_LABELS = {"interest": "Interest on cash"}
SCENARIO_TABS = (
    ("scenarios", "What if", "/reports/scenarios"),
    ("stress", "Past crises", "/reports/scenarios/stress"),
    ("sensitivity", "What matters most", "/reports/scenarios/sensitivity"),
)
FACTOR_LABELS = {
    "inflation": "Inflation",
    "lira": "The dollar and the euro beyond prices",
    "gold": "Gold in dollars",
    "rate": "The policy rate",
    "raises": "Raises",
    "spending": "Spending without a schedule",
}

BASKET_DEFAULTS = ("From its name: {group}", "From the category above: {group}")
"""The group of a category that has none of its own: told from its name, or the one of a category above it."""


CHANGE_LABELS = {"try": "TRY", "real": "Real TRY", "usd": "USD", "gold": "Gold (g)"}
CHANGE_LINES = (
    ("exchange", "Exchange results (buying and selling currency or gold)"),
    ("opening", "Opening balances (accounts added to the ledger)"),
    ("equity", "Other equity"),
    ("unvalued", "Moved to or from assets without a price"),
)
RATIO_TEXTS = {
    "emergency": ("Emergency fund", "≥ {n} months", "liquid assets / monthly expenses (incl. loan principal)"),
    "emergency_wide": ("Emergency fund, wider", "", "also counting gold, funds and stocks (sellable within a week)"),
    "savings": ("Savings rate", "≥ 10%", "(income − expenses) / income; below zero = spending more than income"),
    "nonmortgage": ("Non-mortgage debt payments", "≤ 15%; danger ≥ 20%", "loan payments and card installments / income"),
    "all_debt": ("All debt payments", "≤ 35%; danger ≥ 45%", "including mortgage payments"),
    "liquid_share": ("Liquid assets / net worth", "≥ 15%", ""),
    "investment_share": ("Investment assets / net worth", "≥ 50%", "gold, funds, stocks, private pension"),
    "inflation": ("Inflation protection", "≥ 2", "growth of net worth / CPI inflation"),
    "debt_assets": ("Debt / assets", "", "solvency: net worth below zero means insolvent (DeVaney & Lytton 1995)"),
}
INFLATION_REASONS = {
    "no_cpi": "no CPI",
    "short_cpi": "the CPI does not go back a year",
    "no_net_worth": "no positive net worth a year earlier",
    "no_inflation": "no inflation in the window",
}
STATUS = {OK: ("good", "ok"), BELOW: ("warning", "below"), DANGER: ("critical", "danger")}
SERIES_STATUS = {ACTIVE: "active", LATE: "late", STOPPED: "stopped?"}
BENCHMARK_FIELDS = {"emergency": {"n": Decimal("2.5")}}
"""Numbers in the benchmarks, written in the chosen number format."""
ANOMALY_SENSITIVITY_LABELS = {"low": "Fewer", "normal": "Normal", "high": "More"}
"""How many findings each sensitivity gives, as the form words it."""
RATIO_INPUTS = (
    ("Income", "income"),
    ("Expenses", "expenses"),
    ("Loan principal repaid", "principal_repaid"),
    ("Monthly expenses (incl. principal)", "monthly_expenses"),
    ("Loan payments (non-mortgage)", "loan_payments"),
    ("Mortgage payments", "mortgage_payments"),
    ("Card installments due", "installments_due"),
    ("Liquid assets", "liquid"),
    ("Investment assets", "investments"),
    ("Net worth", "net_worth"),
)
TEXTS = (
    *(label for _, label in TABS), *CHANGE_LABELS.values(), *(label for _, label in CHANGE_LINES),
    *(text for texts in RATIO_TEXTS.values() for text in texts if text), *INFLATION_REASONS.values(),
    *(label for _, label in STATUS.values()), *SERIES_STATUS.values(), *(label for label, _ in RATIO_INPUTS),
    *(label for _, label, _parts in LINES), *TIERS.values(), *TERMS.values(), "Income", "Expenses",
    *FORECAST_NOTES.values(), *FORECAST_LABELS.values(), *PRICE_SOURCES.values(), *ANOMALY_WHAT.values(),
    *ANOMALY_KINDS.values(), *ANOMALY_SENSITIVITY_LABELS.values(), *SCENARIO_LINE_LABELS.values(),
    *(label for _, label, _url in SCENARIO_TABS), *FACTOR_LABELS.values(), *SCENARIO_NOTES.values(), *EPISODE_NAMES.values(),
    *coicop.CHOICE_NAMES.values(), *BASKET_NOTES.values(), *BASKET_DEFAULTS,
)
"""Texts this module translates through a variable (the translation test reads them)."""


def _page(request: Request, template: str, tab: str, **context):
    return render(request, template, section="reports", tabs=TABS, tab=tab, **context)


@router.get("/reports")
def reports_home():
    return redirect("/reports/summary")


# --------------------------------------------------------------------------- balance sheet


@router.get("/reports/balance-sheet")
def balance_sheet_page(request: Request, on: str = Query("", alias="date"), owner: str = ""):
    at = day_value(on) if optional(on) else date.today()
    with ledger_session(request) as s:
        market = load_market_data(s)
        bs = build_balance_sheet(s, at, owner=owner or None, market=market)
        people = list(s.scalars(select(Person.name).order_by(Person.name)))
        decimals = {c.code: c.decimals for c in s.scalars(select(Commodity))}
        prices = {code: price_info(market.book, code, at) for code in ("USD", "XAU_G")}
        return _page(
            request, "reports_balance_sheet.html", "balance-sheet", bs=bs, at=at, owner=owner, people=people,
            decimals=decimals, prices=prices, base_month=market.base_month, tiers=TIERS, terms=TERMS,
            debt_term=debt_term,
        )


# --------------------------------------------------------------------------- income statement


def _table_rows(table: dict[str, dict[date, Decimal]], months: list[date]) -> list[dict]:
    rows = []
    for key, total in IncomeStatement.totals(table).items():
        rows.append({"label": short(key), "cells": [table[key].get(m) for m in months], "total": total})
    return rows


def _sum_rows(rows: list[dict], count: int) -> list[Decimal]:
    return [sum((r["cells"][i] or Decimal(0) for r in rows), Decimal(0)) for i in range(count)]


@router.get("/reports/income")
def income_page(
    request: Request, start: str = "", end: str = "", months: int | None = None, depth: int | None = None, real: str = ""
):
    today = date.today()
    first, last = month_range(start, end, bounded(months, 6, 1, 36), today)
    depth_ = bounded(depth, 2, 1, 4)
    _ = translator(config.language())
    with ledger_session(request) as s:
        market = load_market_data(s)
        st = income_statement(s, first, last, depth_, "real" if real else "try", market, end=today)
    n = len(st.months)
    income, expenses = _table_rows(st.income, st.months), _table_rows(st.expenses, st.months)
    income_totals, expense_totals = _sum_rows(income, n), _sum_rows(expenses, n)
    chart = {
        "categories": [m.strftime("%Y-%m") for m in st.months],
        "series": [
            {"key": "income", "name": _("Income"), "values": [float(v) for v in income_totals]},
            {"key": "expenses", "name": _("Expenses"), "values": [float(v) for v in expense_totals]},
        ],
        "suffix": "TRY",
        "decimals": 0,
        "summary": _(
            "Income and expenses by month from {first} to {last}.",
            first=st.months[0].strftime("%Y-%m") if st.months else "", last=st.months[-1].strftime("%Y-%m") if st.months else "",
        ),
    }
    partial = bool(st.months) and st.end < month_end(st.months[-1])
    return _page(
        request, "reports_income.html", "income", st=st, months=st.months, income=income, expenses=expenses,
        income_totals=income_totals, expense_totals=expense_totals, net=[st.net(m) for m in st.months],
        rates=[st.savings_rate(m) for m in st.months], count=n, partial=partial, chart=chart, depth=depth_,
        real=bool(real), base_month=market.base_month, form={"start": start, "end": end, "months": bounded(months, 6, 1, 36)},
    )


# --------------------------------------------------------------------------- cash flow


@router.get("/reports/cash-flow")
def cash_flow_page(request: Request, start: str = "", end: str = "", months: int | None = None, real: str = ""):
    today = date.today()
    first, last = month_range(start, end, bounded(months, 6, 1, 36), today)
    with ledger_session(request) as s:
        market = load_market_data(s)
        flows = cash_flow(s, first, last, "real" if real else "try", market, end=today)
    rows = []
    for key, label, _parts in LINES:
        values = [f.line(key) for f in flows]
        always = key in ("income", "expenses", "operating", "investing", "cards", "loans")
        if always or any(abs(v) >= Decimal("0.5") for v in values):
            rows.append({"key": key, "label": label, "values": values, "total": sum(values, Decimal(0))})
    revaluation = [f.revaluation for f in flows]
    unvalued = sorted({item for f in flows for item in f.decomposition.unvalued})
    return _page(
        request, "reports_cash_flow.html", "cash-flow", flows=flows, rows=rows, revaluation=revaluation,
        revaluation_total=sum(revaluation, Decimal(0)), unvalued=unvalued, real=bool(real), base_month=market.base_month,
        form={"start": start, "end": end, "months": bounded(months, 6, 1, 36)},
    )


# --------------------------------------------------------------------------- Sankey


@router.get("/reports/sankey")
def sankey_page(request: Request, month: str = "", start: str = "", end: str = "", depth: int | None = None):
    today = date.today()
    if optional(month):
        first = last = month_value(month)
    elif optional(start) or optional(end):
        first, last = month_range(start, end, 1, today)
    else:
        first = last = add_months(month_start(today), -1)
    depth_ = bounded(depth, 2, 1, 4)
    _ = translator(config.language())
    with ledger_session(request) as s:
        st = income_statement(s, first, last, depth_, "try", load_market_data(s), end=today)
    data = build_sankey(IncomeStatement.totals(st.income), IncomeStatement.totals(st.expenses), min_share=Decimal("0.02"))
    names = {"Saved": _("Saved"), "From savings": _("From savings"), "Other": _("Other")}

    def nodes(items, side: str) -> list[dict]:
        out = []
        for k, node in enumerate(items):
            special = node.label in ("Saved", "From savings")
            share = float(node.value / data.total_income) if data.total_income else None
            out.append({
                "id": f"{side}{k}", "label": names.get(node.label, node.label), "value": float(node.value),
                "role": "savings" if special else ("income" if side == "in" else "expenses"), "share": share,
            })
        return out

    left, right = nodes(data.left, "in"), nodes(data.right, "out")
    chart = {
        "left": left, "right": right, "budget": {"id": "budget", "label": _("Budget"), "value": float(data.budget)},
        "suffix": "TRY", "share_text": _("{share} of income"),
        "summary": _(
            "Where the money went from {start} to {end}: income {income}, expenses {expenses}.",
            start=st.start, end=st.end, income=money(data.total_income, 0), expenses=money(data.total_expenses, 0),
        ),
    }
    return _page(
        request, "reports_sankey.html", "sankey", st=st, data=data, left=left, right=right, chart=chart,
        empty=not data.total_income and not data.total_expenses, depth=depth_,
        form={"month": month or (first.strftime("%Y-%m") if first == last else ""), "start": start, "end": end},
    )


# --------------------------------------------------------------------------- change in net worth


@router.get("/reports/change")
def change_page(
    request: Request, month: str = "", start: str = "", end: str = "", unit: str = "try", top: int | None = None
):
    if unit not in CHANGE_UNITS:
        raise FinanceError(f"Unknown unit {unit!r}.")
    today = date.today()
    if optional(month):
        m = month_value(month)
        a, b = month_start(m) - timedelta(days=1), min(month_end(m), today)
    else:
        a = day_value(start, "start date") if optional(start) else month_start(today) - timedelta(days=1)
        b = day_value(end, "end date") if optional(end) else today
    if a >= b:
        raise FinanceError("The start is not before the end.")
    top_ = bounded(top, 5, 1, 30)
    with ledger_session(request) as s:
        market = load_market_data(s)
        d = networth_change(s, a, b, unit, market)
    decimals = 2 if unit in ("usd", "gold") else 0
    groups = []
    for key, label in (("income", "Income"), ("expenses", "Expenses")):
        detail = sorted(d.details.get(key, {}).items(), key=lambda kv: -abs(kv[1]))
        rest = detail[top_:]
        groups.append({
            "label": label, "value": d.flows.get(key, Decimal(0)),
            "detail": [(short(path), v) for path, v in detail[:top_]],
            "rest": (len(rest), sum((v for _, v in rest), Decimal(0))) if rest else None,
        })
    shown = Decimal(1).scaleb(-decimals) / 2
    others = [(label, d.flows[key]) for key, label in CHANGE_LINES if abs(d.flows.get(key, Decimal(0))) >= shown]
    revaluation = sorted(d.revaluation.items(), key=lambda kv: -abs(kv[1]))
    return _page(
        request, "reports_change.html", "change", d=d, a=a, b=b, unit=unit, units=CHANGE_LABELS, decimals=decimals,
        suffix={"try": "TRY", "real": "TRY", "usd": "USD", "gold": "g"}[unit], groups=groups, others=others,
        saving=d.flows.get("income", Decimal(0)) + d.flows.get("expenses", Decimal(0)), revaluation=revaluation,
        base_month=market.base_month, form={"month": month, "start": start, "end": end}, top=top_,
    )


# --------------------------------------------------------------------------- ratios


def ratio_texts(ratio, _) -> dict:
    """A ratio's name, value, benchmark and note in the interface's language."""
    name, benchmark, note = RATIO_TEXTS.get(ratio.key, (ratio.name, ratio.benchmark, ratio.note))
    if ratio.key == "inflation":
        detail = ratio.detail
        if "reason" in detail:
            extra = _(INFLATION_REASONS.get(detail["reason"], detail["reason"]))
        else:
            extra = _(
                "net worth {growth}, CPI {inflation} ({start} – {end})", growth=percent(detail["growth"] / 100, 1, sign=True),
                inflation=percent(detail["inflation"] / 100, 1, sign=True), start=detail["start"], end=detail["end"],
            )
            if detail["added"]:
                extra += ", " + _("without the {added} TRY of accounts added to the ledger since", added=money(detail["added"], 0))
        note = f"{_(note)}; {extra}"
    else:
        note = _(note) if note else ""
    if ratio.value is None:
        value = "—"
    elif ratio.unit == "months":
        value = _("{n} months", n=money(ratio.value, 1))
    elif ratio.unit == "%":
        value = percent(ratio.value / 100, 1)
    else:
        value = f"{money(ratio.value, 2)} ×"
    tone, label = STATUS.get(ratio.status, ("", ""))
    fields = {k: money(v, 1) for k, v in BENCHMARK_FIELDS.get(ratio.key, {}).items()}
    return {"name": _(name), "value": value, "benchmark": _(benchmark, **fields) if benchmark else "", "note": note,
            "tone": tone, "status": _(label) if label else ""}


@router.get("/reports/ratios")
def ratios_page(request: Request, on: str = Query("", alias="date"), months: int | None = None):
    at = day_value(on) if optional(on) else date.today()
    months_ = bounded(months, 12, 1, 36)
    _ = translator(config.language())
    with ledger_session(request) as s:
        report = household_ratios(s, at, months_, load_market_data(s))
    inputs = [(label, getattr(report, attr)) for label, attr in RATIO_INPUTS]
    return _page(
        request, "reports_ratios.html", "ratios", report=report, ratios=[ratio_texts(r, _) for r in report.ratios],
        inputs=inputs, at=at, months=months_, covered=money(report.months, 0 if report.months % 1 == 0 else 1),
    )


# --------------------------------------------------------------------------- your inflation


def _group_label(code: str, _) -> str:
    name = _(coicop.CHOICE_NAMES[code])
    return f"{code} {name}" if code[0].isdigit() else name


def _inflation_chart(r, _) -> dict:
    """The changes over twelve months, the household's and the CPI's, month by month; the months whose year starts
    before the ledger's first whole month are shaded (the basket priced back)."""
    back = [m for m in r.months if m < add_months(r.first, 12)]
    return {
        "months": [m.isoformat() for m in r.months],
        "series": [
            {"name": _("Your inflation"), "values": [round(r.yours[m], 5) for m in r.months]},
            {"name": _("CPI"), "values": [round(r.cpi[m], 5) for m in r.months]},
        ],
        "before": back[-1].isoformat() if back else None,
        "summary": _(
            "Over the 12 months to {month} your prices rose {yours}, the CPI {cpi}.",
            month=f"{r.month:%Y-%m}", yours=percent(r.change, 1), cpi=percent(r.cpi_change, 1),
        ),
    }


@router.get("/reports/inflation")
def inflation_page(request: Request, month: str = ""):
    _ = translator(config.language())
    r, error = None, None
    with ledger_session(request) as s:
        try:
            r = personal_inflation(s, month_value(month) if optional(month) else None)
        except FinanceError as exc:
            error = str(exc)
        chosen = chosen_groups(s)
    context: dict = {"r": r, "error": error, "form": {"month": month}}
    if r is not None:
        context["chart"] = _inflation_chart(r, _)
        context["groups"] = [(row, _group_label(row.group, _)) for row in r.rows]
        context["known"] = all(row.cpi_part is not None for row in r.rows if row.group != coicop.CPI)
        context["cpi_total"] = sum(row.cpi_part or 0.0 for row in r.rows)
        items = []
        for c in r.categories:
            own = chosen.get(c.path)
            above = {path: group for path, group in chosen.items() if path != c.path}
            group, inherited = coicop.group_of(c.path, above)
            text = BASKET_DEFAULTS[inherited]
            items.append({"c": c, "own": own, "default": _(text, group=_group_label(group, _))})
        context["categories"] = items
        context["choices"] = [(code, _group_label(code, _)) for code in coicop.CHOICES]
        context["notes"] = [_(BASKET_NOTES[code], **note_fields(args, lambda v: percent(v, 1))) for code, args in r.notes]
        context["back"] = [m for m in r.months if m < add_months(r.first, 12)]
    return _page(request, "reports_inflation.html", "inflation", **context)


@router.post("/reports/inflation/groups")
async def inflation_groups(request: Request):
    """The groups chosen for the categories of the basket: a ``path`` and a ``group`` field each, the group empty for
    "from its name"."""
    form = await request.form()
    _ = translator(config.language())
    paths, groups = form.getlist("path"), form.getlist("group")
    changed = 0
    with ledger_session(request) as s:
        chosen = chosen_groups(s)
        for path, group in zip(paths, groups):
            if not isinstance(path, str) or not isinstance(group, str) or (group and group not in coicop.CHOICES):
                continue
            if chosen.get(path) != (group or None):
                choose_group(s, path, group or None)
                changed += 1
    flash(request, "ok", _.n("{n} category changed.", "{n} categories changed.", changed) if changed else _("Nothing changed."))
    month = form.get("month")
    return redirect("/reports/inflation" + (f"?month={month}" if isinstance(month, str) and optional(month) else ""))


# --------------------------------------------------------------------------- recurring payments


@router.get("/reports/recurring")
def recurring_page(request: Request, show_all: str = Query("", alias="all")):
    today = date.today()
    _ = translator(config.language())
    with ledger_session(request) as s:
        series = recurring(s)
        coming = upcoming(s, today, 60, series)
    shown = [x for x in series if show_all or x.status(today) != STOPPED]
    monthly: dict[str, Decimal] = {}
    for x in shown:
        if x.direction < 0 and x.status(today) != STOPPED:
            monthly[x.commodity] = monthly.get(x.commodity, Decimal(0)) + x.typical * Decimal(30.44 / x.period.days)
    rows = [
        {"series": x, "status": x.status(today), "status_label": _(SERIES_STATUS[x.status(today)])} for x in shown
    ]
    this_month = month_start(today)
    return _page(
        request, "reports_recurring.html", "recurring", rows=rows, show_all=bool(show_all),
        monthly=" + ".join(f"{money(v, 0)} {c}" for c, v in sorted(monthly.items())),
        coming=[(item, *coming_text(item, _, this_month)) for item in coming], today=today,
        hidden=sum(1 for x in series if x.status(today) == STOPPED) if not show_all else 0,
    )


# --------------------------------------------------------------------------- unusual payments


@router.get("/reports/anomalies")
def anomalies_page(
    request: Request, days: int | None = None, sensitivity: str = "normal", on: str = Query("", alias="date")
):
    _ = translator(config.language())
    form = {"days": bounded(days, 60, 7, 730), "sensitivity": sensitivity, "date": on}
    more_active = int(optional(on) is not None) + int(sensitivity != "normal")
    common = {"form": form, "more_active": more_active, "levels": ANOMALY_SENSITIVITY_LABELS}
    try:
        today = day_value(on) if optional(on) else date.today()
        with ledger_session(request) as s:
            report = scan_anomalies(s, today, form["days"], sensitivity)
    except FinanceError as exc:
        return _page(request, "reports_anomalies.html", "anomalies", report=None, error=str(exc), **common)
    level = ANOMALY_SENSITIVITY[sensitivity]
    rows = []
    for f in report.findings:
        code, parts = anomaly_what(f, money, percent)
        rows.append({"f": f, "label": _(anomaly_label(f)), "text": _(ANOMALY_WHAT[code], **parts)})
    lighter = any(f.severity != "warning" for f in report.findings)
    return _page(
        request, "reports_anomalies.html", "anomalies", report=report, error=None, rows=rows, lighter=lighter,
        level=level, most=MAX_PAYEE, least=NEW_LEAST, new_days=NEW_MIN_DAYS, **common,
    )


# --------------------------------------------------------------------------- forecast

FORECAST_MARKS = (7, 14, 30, 60, 90, 180, 270)
"""The days ahead the table of the range's growth shows (and the last day)."""
BAND_SHARES = (0.95, 0.8, 0.5)
"""The ranges the chart shades, widest first."""


def _forecast_inputs(days: int | None, buffer: str, on: str, inflation: str) -> dict:
    """What the form asked for, read; a bad value is a ``FinanceError``."""
    out: dict = {"days": bounded(days, 90, 1, 366), "origin": day_value(on) if optional(on) else date.today()}
    out["buffer"] = None
    if optional(buffer):
        keep = amount_value(buffer, "amount to keep", positive=False)
        if keep < 0:
            raise FinanceError("The amount to keep cannot be negative.")
        out["buffer"] = float(keep)
    out["inflation"] = float(percent_value(inflation, "inflation", negative=True)) if optional(inflation) else None
    return out


def _fan(f, buffer: float | None, _) -> dict:
    """The chart of a forecast: the day it starts from, then every day's median and ranges."""
    start = [f.start]
    dates = [f.origin.isoformat(), *(d.isoformat() for d in f.dates)]

    def series(level: float) -> list[float]:
        return [round(v, 2) for v in [*start, *f.paths[level].tolist()]]

    bands = [
        {"share": percent(share, 0), "low": series(FORECAST_INTERVALS[share][0]), "high": series(FORECAST_INTERVALS[share][1])}
        for share in BAND_SHARES
    ]
    threshold = {"value": buffer, "label": _("Amount to keep")} if buffer else {"value": 0.0, "label": _("Zero")}
    low, high = bands[0]["low"], bands[0]["high"]
    return {
        "dates": dates, "median": series(0.5), "bands": bands, "threshold": threshold, "decimals": 0, "suffix": "TRY",
        "labels": {"expected": _("Expected"), "range": _("{share} range")},
        "summary": _(
            "Cash from {first} to {last}: {start} on the first day, {end} expected on the last ({share} range {low} – {high}).",
            first=dates[0], last=dates[-1], start=money(f.start, 0), end=money(f.median[-1], 0), share=percent(0.8, 0),
            low=money(f.paths[0.1][-1], 0), high=money(f.paths[0.9][-1], 0),
        ),
        "extent": [min(low), max(high)],
    }


def _expected_payments(f, _) -> list[dict]:
    rows = []
    for k in f.known:
        notes = []
        if k.late:
            notes.append(_("late"))
        if k.kind == "card":
            notes.append(_("so far: what is still to be bought will be added") if k.more else _("statement closed"))
            if k.parts:
                notes.append(_("{parts} of it installments", parts=money(k.parts, 0)))
        elif k.kind == "loan":
            notes.append(_("loan installment"))
        elif k.raised:
            notes.append(_("with the raise expected by then"))
        rows.append({"known": k, "notes": "; ".join(notes)})
    return rows


@router.get("/reports/forecast")
def forecast_page(
    request: Request, days: int | None = None, buffer: str = "", on: str = Query("", alias="date"), inflation: str = ""
):
    _ = translator(config.language())
    form = {"days": bounded(days, 90, 1, 366), "buffer": buffer, "date": on, "inflation": inflation}
    more_active = sum(1 for key in ("date", "inflation") if optional(form[key]))
    common = {"form": form, "more_active": more_active}
    try:
        asked = _forecast_inputs(days, buffer, on, inflation)
        thresholds = (0.0,) if asked["buffer"] is None else (0.0, asked["buffer"])
        with ledger_session(request) as s:
            f = run_forecast(s, asked["origin"], asked["days"], inflation=asked["inflation"], thresholds=thresholds)
    except FinanceError as exc:
        return _page(request, "reports_forecast.html", "forecast", f=None, error=str(exc), **common)
    chance = f.below[asked["buffer"]] if asked["buffer"] else f.below[0.0]
    marks = sorted({d for d in FORECAST_MARKS if d < f.days} | {f.days})
    shown = [
        line for line in FORECAST_LINES
        if line in ("income", "expenses", "investing", "cards", "loans") or any(abs(m.flows.get(line, 0.0)) >= 0.5 for m in f.months)
    ]
    months = [{"row": m, "partial": m.first != m.month or m.last != month_end(m.month)} for m in f.months]
    code, fields = f.inflation_basis
    return _page(
        request, "reports_forecast.html", "forecast", f=f, error=None, chart=_fan(f, asked["buffer"], _), chance=chance,
        keep=asked["buffer"], marks=marks, months=months, lines=[(line, FORECAST_LABELS[line]) for line in shown],
        net_total=sum(f.totals.values()), price_source=_(PRICE_SOURCES[code], **fields), payments=_expected_payments(f, _),
        notes=[
            {"text": _(FORECAST_NOTES[n.code], **n.args), "tone": "info" if n.code == "fx" else "warning"} for n in f.notes
        ],
        cards=[c for c in f.cards if c.modeled], **common,
    )


@router.get("/reports/forecast/backtest")
def forecast_backtest_page(request: Request, days: int | None = None, step: int | None = None):
    form = {"days": bounded(days, 60, 1, 366), "step": bounded(step, 14, 1, 120)}
    try:
        with ledger_session(request) as s:
            bt = run_backtest(s, days=form["days"], step=form["step"])
    except FinanceError as exc:
        return _page(request, "reports_forecast_backtest.html", "forecast", bt=None, error=str(exc), form=form)
    return _page(
        request, "reports_forecast_backtest.html", "forecast", bt=bt, error=None, form=form, shares=tuple(FORECAST_INTERVALS),
        first=bt.origins[0], last=bt.origins[-1],
    )


# --------------------------------------------------------------------------- scenarios (08)

SCENARIO_BANDS = ((0.9, 0.05, 0.95), (0.8, 0.1, 0.9), (0.5, 0.25, 0.75))
"""The ranges the scenario's chart shades, widest first: the share, its low and its high level."""
SCENARIO_FIELDS = (
    "months", "buffer", "date", "inflation", "draws",
    "stop", "stop_from", "stop_of", "dollar", "dollar_in", "spending", "spending_from", "pay", "pay_on", "pay_keep",
    "income", "income_from", "raise_of", "raise_by", "raise_in", "loan", "loan_count", "loan_rate", "loan_on",
    "gold", "gold_in", "rate", "rate_from",
)
WHAT_IF_FIELDS = ("stop", "dollar", "spending", "pay")
"""The what-if options in sight: a fold opens when one of them is used."""
MORE_FIELDS = ("date", "inflation", "draws", "income", "raise_by", "loan", "gold", "rate")


def _scenario_form(request: Request) -> dict:
    form = {key: request.query_params.get(key, "").strip() for key in SCENARIO_FIELDS}
    form["months"] = str(bounded(_int(form["months"]), 24, 1, 60))
    return form


def _int(text: str) -> int | None:
    return int(text) if text.lstrip("-").isdecimal() else None


def _when(text: str, field: str, day: bool = False) -> date | None:
    if not optional(text):
        return None
    return day_value(text, field) if day else month_value(text, field)


def _scenario_events(form: dict) -> list[ScenarioEvent]:
    """The what-if options of the form as events; a bad value is a ``FinanceError``."""
    events: list[ScenarioEvent] = []
    if optional(form["inflation"]):
        events.append(ScenarioEvent("inflation", None, float(percent_value(form["inflation"], "inflation", negative=True))))
    if optional(form["stop"]):
        months = whole_value(form["stop"], "months without income")
        events.append(ScenarioEvent("stop", _when(form["stop_from"], "month the income stops"), count=months, label=form["stop_of"]))
    if optional(form["income"]):
        change = float(percent_value(form["income"], "change of the income", negative=True))
        events.append(ScenarioEvent("income", _when(form["income_from"], "month the income changes"), change, label=form["stop_of"]))
    for kind, value, when, name in (
        ("lira", "dollar", "dollar_in", "jump of the dollar"),
        ("spending", "spending", "spending_from", "change of spending"),
        ("gold", "gold", "gold_in", "change of gold"),
    ):
        if optional(form[value]):
            events.append(ScenarioEvent(kind, _when(form[when], "month"), float(percent_value(form[value], name, negative=True))))
    if optional(form["rate"]):
        events.append(ScenarioEvent("rate", _when(form["rate_from"], "month"), float(percent_value(form["rate"], "policy rate"))))
    if optional(form["raise_by"]):
        if not optional(form["raise_of"]):
            raise FinanceError("Choose the amount that is raised.")
        events.append(
            ScenarioEvent("raise", _when(form["raise_in"], "month of the raise"), float(percent_value(form["raise_by"], "raise")),
                          label=form["raise_of"])
        )
    if optional(form["pay"]):
        amount = float(amount_value(form["pay"], "payment"))
        events.append(ScenarioEvent("payment", _when(form["pay_on"], "day of the payment", day=True), amount, keep=form["pay_keep"] == "keep",
                                    label="purchase" if form["pay_keep"] == "keep" else "payment"))
    if optional(form["loan"]):
        events.append(
            ScenarioEvent(
                "loan", _when(form["loan_on"], "day of the loan", day=True), float(amount_value(form["loan"], "loan")),
                count=whole_value(form["loan_count"], "number of installments", least=1),
                rate=float(percent_value(form["loan_rate"], "monthly rate")),
            )
        )
    return events


def _event_line(e: ScenarioEvent, first: date, _) -> str:
    """What an event says, in the interface's language; ``first``: the month of an event that does not say one."""
    month = (e.on or first).strftime("%Y-%m")
    if e.kind == "inflation":
        return _("prices rise {rate} a year", rate=percent(e.value, 1))
    if e.kind == "lira":
        return _("the dollar and the euro cost {change} more in {month}", change=percent(e.value, 0), month=month)
    if e.kind == "gold":
        return _("gold changes by {change} in dollars in {month}", change=percent(e.value, 0, sign=True), month=month)
    if e.kind == "rate":
        return _("the policy rate is {rate} from {month} on", rate=percent(e.value, 1), month=month)
    if e.kind == "stop":
        whose = e.label or _("all of it")
        if not e.count:
            return _("the income ({whose}) stops for good from {month}", whose=whose, month=month)
        return _.n("the income ({whose}) stops for {n} month from {month}", "the income ({whose}) stops for {n} months from {month}",
                   e.count, whose=whose, month=month)
    if e.kind == "income":
        return _("the income ({whose}) changes by {change} from {month} on", whose=e.label or _("all of it"),
                 change=percent(e.value, 0, sign=True), month=month)
    if e.kind == "spending":
        return _("spending without a schedule changes by {change} from {month} on", change=percent(e.value, 0, sign=True), month=month)
    if e.kind == "raise":
        return _("{name} is raised by {change} in {month}", name=e.label, change=percent(e.value, 0), month=month)
    day = (e.on or first).isoformat()
    if e.kind == "payment":
        if e.keep:
            return _("{amount} in today's prices paid on {day} for something that keeps its value", amount=money(e.value, 0), day=day)
        return _("{amount} in today's prices spent on {day}", amount=money(e.value, 0), day=day)
    return _("a loan of {amount} on {day}, {n} installments at {rate} a month", amount=money(e.value, 0), day=day, n=e.count,
             rate=percent(e.rate, 2))


def first_month(setup) -> date:
    """The month an event happens in when it does not say: the first whole month after the origin."""
    grid = setup.grid
    return grid.months[min(grid.first + 1, len(grid.months) - 1)]


def _scenario_notes(notes, _) -> list[dict]:
    out = []
    for n in notes:
        text = SCENARIO_NOTES.get(n.code) or FORECAST_NOTES[n.code]
        out.append({"text": _(text, **n.args), "tone": "info" if n.code in ("kept_real", "deposit_interest", "other_fx") else "warning"})
    return out


def _worth_chart(r, _) -> dict:
    """Net worth in today's prices month by month: the middle of the futures, three ranges, today's dashed, and the
    futures without the what-if."""
    o = r.outcome
    dates = [m.end.isoformat() for m in o.months]
    bands = [
        {"share": percent(share, 0), "low": [round(m.worth[lo], 2) for m in o.months], "high": [round(m.worth[hi], 2) for m in o.months]}
        for share, lo, hi in SCENARIO_BANDS
    ]
    median = [round(m.worth[0.5], 2) for m in o.months]
    chart = {
        "dates": dates, "median": median, "bands": bands, "monthly": True, "decimals": 0, "suffix": "TRY",
        "threshold": {"value": o.start_worth, "label": _("Today")},
        "labels": {"expected": _("Middle of the futures"), "range": _("{share} range")},
        "extent": [min(bands[0]["low"]), max(bands[0]["high"])],
        "summary": _(
            "Net worth in today's prices from {first} to {last}: {start} now, {end} in the middle of the futures at the end ({share} range {low} – {high}).",
            first=dates[0], last=dates[-1], start=money(o.start_worth, 0), end=money(o.end_worth[0.5], 0), share=percent(0.8, 0),
            low=money(o.end_worth[0.1], 0), high=money(o.end_worth[0.9], 0),
        ),
    }
    if r.baseline is not None:
        chart["other"] = {"label": _("Without the what-if"), "values": [round(m.worth[0.5], 2) for m in r.baseline.months]}
        chart["extent"] = [min(chart["extent"][0], *chart["other"]["values"]), max(chart["extent"][1], *chart["other"]["values"])]
    return chart


def _cash_chart(r, buffer: float | None, _) -> dict:
    o = r.outcome
    dates = [m.end.isoformat() for m in o.months]
    bands = [
        {"share": percent(share, 0), "low": [round(m.cash[lo], 2) for m in o.months], "high": [round(m.cash[hi], 2) for m in o.months]}
        for share, lo, hi in SCENARIO_BANDS
    ]
    threshold = {"value": buffer, "label": _("Amount to keep")} if buffer else {"value": 0.0, "label": _("Zero")}
    return {
        "dates": dates, "median": [round(m.cash[0.5], 2) for m in o.months], "bands": bands, "monthly": True, "decimals": 0,
        "suffix": "TRY", "threshold": threshold, "labels": {"expected": _("Middle of the futures"), "range": _("{share} range")},
        "extent": [min(bands[0]["low"]), max(bands[0]["high"])],
        "summary": _("Cash in today's prices at the end of each month, from {first} to {last}.", first=dates[0], last=dates[-1]),
    }


def _scenario_page(request: Request, template: str, page: str, **context):
    return _page(request, template, "scenarios", scenario_tabs=SCENARIO_TABS, scenario_tab=page, **context)


@router.get("/reports/scenarios")
def scenarios_page(request: Request):
    _ = translator(config.language())
    form = _scenario_form(request)
    common = {
        "form": form, "what_if_active": sum(1 for key in WHAT_IF_FIELDS if optional(form[key])),
        "more_active": sum(1 for key in MORE_FIELDS if optional(form[key])), "incomes": [], "raisable": [],
    }
    try:
        events = _scenario_events(form)
        buffer = None
        if optional(form["buffer"]):
            keep = amount_value(form["buffer"], "amount to keep", positive=False)
            if keep < 0:
                raise FinanceError("The amount to keep cannot be negative.")
            buffer = float(keep)
        draws = bounded(_int(form["draws"]), SCENARIO_DRAWS, 100, 5000)
        origin = day_value(form["date"]) if optional(form["date"]) else date.today()
        with ledger_session(request) as s:
            r = run_scenario(s, origin, int(form["months"]), events, draws=draws, buffer=buffer or 0.0)
    except FinanceError as exc:
        return _scenario_page(request, "reports_scenarios.html", "scenarios", r=None, error=str(exc), **common)
    common.update(incomes=r.setup.incomes, raisable=r.setup.raisable)
    o = r.outcome
    months = int(form["months"])
    step = 3 if months <= 24 else 6
    marks = sorted({k for k in range(step, months + 1, step)} | {1, months})
    lines = [line for line in (*FORECAST_LINES, SCENARIO_INTEREST) if any(abs(m.flows.get(line, 0.0)) >= 0.5 for m in o.months)]
    return _scenario_page(
        request, "reports_scenarios.html", "scenarios", r=r, o=o, error=None, events=[_event_line(e, first_month(r.setup), _) for e in r.events],
        chart=_worth_chart(r, _), cash_chart=_cash_chart(r, buffer, _), keep=buffer, marks=marks,
        lines=[(line, SCENARIO_LINE_LABELS.get(line) or FORECAST_LABELS[line]) for line in lines],
        notes=_scenario_notes(r.notes, _), **common,
    )


@router.get("/reports/scenarios/stress")
def stress_page(request: Request):
    _ = translator(config.language())
    form = _scenario_form(request)
    common = {"form": form, "more_active": sum(1 for key in ("date",) if optional(form[key]))}
    try:
        origin = day_value(form["date"]) if optional(form["date"]) else date.today()
        with ledger_session(request) as s:
            r = run_stress(s, origin, int(form["months"]))
    except FinanceError as exc:
        return _scenario_page(request, "reports_scenarios_stress.html", "stress", r=None, error=str(exc), **common)
    episodes = sorted(r.episodes, key=lambda e: e.end_worth)
    worst = min([r.central.end_worth, *(e.end_worth for e in episodes)])
    best = max([r.central.end_worth, *(e.end_worth for e in episodes)])
    chart = None
    if len(r.starts) >= 2:
        values = [round(float(v), 2) for v in r.every_worth]
        chart = {
            "dates": [m.isoformat() for m in r.starts], "median": values, "bands": [], "monthly": True, "decimals": 0, "suffix": "TRY",
            "threshold": {"value": r.central.end_worth, "label": _("As expected")},
            "labels": {"expected": _("Net worth at the end, starting as in"), "range": _("{share} range")},
            "extent": [min(values + [r.central.end_worth]), max(values + [r.central.end_worth])],
            "summary": _("Net worth at the end in today's prices, for every past start from {first} to {last}.",
                         first=r.starts[0].strftime("%Y-%m"), last=r.starts[-1].strftime("%Y-%m")),
        }
    q = np.quantile(r.every_worth, [0.1, 0.5, 0.9]) if len(r.starts) else None
    return _scenario_page(
        request, "reports_scenarios_stress.html", "stress", r=r, error=None, episodes=episodes, chart=chart, quantiles=q,
        span=(worst, best), names={key: EPISODE_NAMES[key] for key in EPISODE_NAMES}, notes=_scenario_notes(r.notes, _),
        worst_start=r.starts[int(np.argmin(r.every_worth))] if len(r.starts) else None,
        best_start=r.starts[int(np.argmax(r.every_worth))] if len(r.starts) else None, **common,
    )


@router.get("/reports/scenarios/sensitivity")
def sensitivity_page(request: Request):
    _ = translator(config.language())
    form = _scenario_form(request)
    common = {"form": form, "more_active": sum(1 for key in ("date",) if optional(form[key]))}
    try:
        origin = day_value(form["date"]) if optional(form["date"]) else date.today()
        with ledger_session(request) as s:
            r = run_sensitivity(s, origin, int(form["months"]))
    except FinanceError as exc:
        return _scenario_page(request, "reports_scenarios_sensitivity.html", "sensitivity", r=None, error=str(exc), **common)

    def assumed(factor: str) -> str:
        lo, hi = r.ranges[factor]
        if factor == "rate":
            return _("{low} to {high} points by the end", low=signed(lo * 100, 0), high=signed(hi * 100, 0))
        if factor == "raises":
            return _("from the smallest of the past to the largest")
        if factor == "spending":
            return _("{low} to {high}", low=percent(lo, 0, sign=True), high=percent(hi, 0, sign=True))
        return _("{low} to {high} a year", low=percent(lo, 0, sign=True), high=percent(hi, 0, sign=True))

    tables = []
    for outcome, ix in r.indices.items():
        order = sorted(range(len(ix.names)), key=lambda i: -ix.total[i])
        rows = [
            {"name": FACTOR_LABELS[ix.names[i]], "assumed": assumed(ix.names[i]), "first": max(float(ix.first[i]), 0.0),
             "total": max(float(ix.total[i]), 0.0), "low": max(float(ix.total_range[i][0]), 0.0), "high": max(float(ix.total_range[i][1]), 0.0)}
            for i in order
        ]
        tables.append({"outcome": outcome, "ix": ix, "rows": [] if r.steady(outcome) else rows})
    return _scenario_page(
        request, "reports_scenarios_sensitivity.html", "sensitivity", r=r, error=None, tables=tables,
        horizon=r.setup.grid.ends[-1], notes=_scenario_notes(r.notes, _), runs=r.runs,
        **common,
    )
