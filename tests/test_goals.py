"""Goals: kept in the order of their months, what is there for each, what each needs a month, and the chance of reaching
it in the futures of the scenarios."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pytest
from test_forecast import END, build
from typer.testing import CliRunner

from financeproject.cli import app
from financeproject.core import scenario as sc
from financeproject.errors import FinanceError
from financeproject.ledger.db import create_ledger, session_scope
from financeproject.ledger.models import Goal
from financeproject.prices.update import load_bundled_cpi
from financeproject.reports import goals as rg
from financeproject.reports import scenario as rs
from financeproject.reports.context import load_market_data

D = Decimal
TODAY = date(2026, 10, 15)


def test_goals_are_kept_by_name(session):
    first, new = rg.set_goal(session, "  Summer   holiday ", D(60000), date(2027, 7, 20), today=TODAY)
    assert new and first.name == "Summer holiday" and first.due == date(2027, 7, 1) and first.priced == TODAY
    changed, new = rg.set_goal(session, "summer holiday", D(70000), date(2027, 8, 1), rg.WORTH, "two weeks", today=TODAY)
    assert not new and changed.id == first.id and changed.amount == D(70000) and changed.counts == rg.WORTH
    rg.set_goal(session, "Car", D(900000), date(2028, 6, 1), today=TODAY)
    rg.set_goal(session, "Car tyres", D(20000), date(2026, 10, 1), today=TODAY)  # this month is allowed
    assert [g.name for g in rg.goal_rows(session)] == ["Car tyres", "summer holiday", "Car"]
    assert rg.find_goal(session, "TYRES").name == "Car tyres" and rg.find_goal(session, "car").name == "Car"
    with pytest.raises(FinanceError, match="more than one goal"):
        rg.find_goal(session, "a")
    with pytest.raises(FinanceError, match="No goal is named"):
        rg.find_goal(session, "boat")
    for args, message in (
        (("", D(1), date(2027, 1, 1)), "needs a name"),
        (("x" * 101, D(1), date(2027, 1, 1)), "at most 100"),
        (("Boat", D(0), date(2027, 1, 1)), "more than zero"),
        (("Boat", D(1), date(2026, 9, 1)), "2026-09 has passed"),
    ):
        with pytest.raises(FinanceError, match=message):
            rg.set_goal(session, *args, today=TODAY)
    with pytest.raises(FinanceError, match="counts savings or worth"):
        rg.set_goal(session, "Boat", D(1), date(2027, 1, 1), "cash", today=TODAY)
    assert rg.remove_goal(session, "tyres") == "Car tyres" and len(rg.goal_rows(session)) == 2
    assert rg.goal_report(session, TODAY).lines[0].goal.name == "summer holiday"


def futures(monkeypatch, savings: np.ndarray, worth: np.ndarray, start: tuple[float, float], prices=None, days=487):
    """The futures the report sees: these savings and net worths, in lira of each month's end."""
    household = SimpleNamespace(savings=start[0], worth=start[1])
    setup = SimpleNamespace(household=household, grid=SimpleNamespace(days=days), notes=[])
    prices = np.ones_like(savings) if prices is None else prices
    projection = sc.Projection(None, savings, worth, prices, prices, prices, {}, start[0], start[1], savings, start[0])
    asked = {}

    def prepare(session, origin, months, **kwargs):
        asked["months"] = months
        return setup

    monkeypatch.setattr(rs, "prepare", prepare)
    monkeypatch.setattr(rs, "apply", lambda setup, events: None)
    monkeypatch.setattr(rs, "run_draws", lambda setup, applied, draws, seed=0: SimpleNamespace(projection=projection))
    return asked


def test_goals_take_their_turn_in_the_order_of_their_months(session, monkeypatch):
    load_bundled_cpi(session)
    rg.set_goal(session, "A", D(600), date(2026, 12, 1), today=TODAY)
    rg.set_goal(session, "B", D(800), date(2027, 2, 1), today=TODAY)
    rg.set_goal(session, "C", D(3000), date(2027, 1, 1), rg.WORTH, today=TODAY)
    c = np.arange(17)
    savings = np.array([1000 + 300 * c, 1000 + 100 * c, 1000 + 0 * c, 1000 + 1000 * c], dtype=float)
    asked = futures(monkeypatch, savings, savings + 1000, (1000.0, 2000.0))
    r = rg.goal_report(session, TODAY, draws=4)
    assert asked["months"] == 4 + rg.AFTER and r.months == 16 and r.last == date(2028, 2, 1)
    a, c_, b = r.lines
    assert [line.goal.name for line in r.lines] == ["A", "C", "B"]
    # what is there now goes to the goals in their order; each counts its own measure, after the goals before it
    assert (a.before, a.have, a.short, a.needed) == (0, 600, 0, 0)
    assert (c_.before, c_.have, c_.short) == (600, 1400, 1600) and c_.needed == pytest.approx(1600 / 3)
    assert (b.before, b.have, b.short, b.needed) == (3600, 0, 3400, 850) and r.steady == 850
    # A: every future has 600 at the end of December
    assert (a.chance, a.when, a.status) == (1.0, date(2026, 12, 1), rg.LIKELY_NAME)
    # C needs 3,600 of net worth in January: one future of four; the futures reach it in months 3, 6, 16 and never
    assert (c_.chance, c_.when, c_.status) == (0.25, date(2027, 4, 1), rg.UNLIKELY)
    # B needs 4,400 of savings in February: months 4, 12, never, never
    assert (b.chance, b.when) == (0.25, date(2027, 10, 1))
    # the savings grow 4,800, 1,600, 0 and 16,000 in 16 months: the median, 3,200
    assert r.growth[rg.SAVINGS] == pytest.approx(3200 / (487 / rg.MONTH_DAYS))
    assert r.now == {rg.SAVINGS: 1000.0, rg.WORTH: 2000.0} and r.draws == 4 and not r.notes


def test_amounts_grow_with_prices_in_the_futures_and_since_they_were_set(session, monkeypatch):
    load_bundled_cpi(session)
    rg.set_goal(session, "Fund", D(1000), date(2027, 1, 1), today=date(2026, 4, 15))
    grown = load_market_data(session).deflator
    factor = grown.level(TODAY) / grown.level(date(2026, 4, 15))
    assert factor > 1.05  # six months of the CPI
    prices = np.ones((2, 16))
    prices[0, 3:], prices[1, 3:] = 1.3, 1.6  # prices 30 % and 60 % higher from January
    savings = np.full((2, 16), 1000 * factor * 1.4)  # enough at the first, not at the second
    futures(monkeypatch, savings, savings, (900.0, 900.0), prices)
    line = rg.goal_report(session, TODAY, draws=2).lines[0]
    assert line.amount == pytest.approx(1000 * factor) and line.months == 3
    at = prices[:, 3] * 1000 * factor
    assert line.chance == float(np.mean(savings[:, 3] >= at)) == 0.5


def test_goals_past_their_month_and_beyond_the_futures(session, monkeypatch):
    load_bundled_cpi(session)
    session.add(Goal(name="Old", amount=D(500), due=date(2026, 8, 1), priced=TODAY, counts=rg.SAVINGS))
    rg.set_goal(session, "Far", D(100), date(2032, 1, 1), today=TODAY)
    rg.set_goal(session, "Soon", D(100), date(2026, 11, 1), today=TODAY)
    futures(monkeypatch, np.full((1, 14), 650.0), np.full((1, 14), 650.0), (650.0, 650.0))
    r = rg.goal_report(session, TODAY, draws=1)
    old, soon, far = r.lines
    assert old.months == -2 and old.status == rg.REACHED and old.chance is None and old.needed == 0
    assert soon.have == 100 and soon.chance == 1.0
    assert far.months == 63 and far.chance is None and far.have == 50 and far.status == ""
    assert r.notes == ["beyond", "passed"] and r.months == 13
    assert rg.NOTES["beyond"].format(months=r.months).startswith("The futures run 13 months")


def test_goals_in_the_futures_of_a_household(monkeypatch):
    engine = build()
    with session_scope(engine) as s:
        r = rg.goal_report(s, END, draws=300)
        setup = rs.prepare(s, END, r.months)
        names = [line.goal.name for line in r.lines]
        assert names == ["Summer holiday", "New car"] and r.error is None and r.draws == 300
        assert r.now[rg.SAVINGS] == pytest.approx(setup.household.savings)
        assert 0 < r.now[rg.SAVINGS] < r.now[rg.WORTH]
        holiday, car = r.lines
        assert holiday.have == pytest.approx(holiday.amount) and holiday.chance > 0.9
        assert car.have == pytest.approx(r.now[rg.SAVINGS] - holiday.amount) and 0 <= car.chance <= 1
        # the same futures for the same seed; a dearer car is reached in fewer of them
        assert rg.goal_report(s, END, draws=300).lines[1].chance == car.chance
        rg.set_goal(s, "New car", D(3000000), car.goal.due, today=END)
        dearer = rg.goal_report(s, END, draws=300).lines[1]
        assert dearer.chance <= car.chance and dearer.needed > car.needed
    engine.dispose()


def test_the_goal_commands(tmp_path):
    db = tmp_path / "ledger.sqlite"
    create_ledger(db)
    runner = CliRunner(env={"COLUMNS": "200"})

    def run(*args, code: int = 0):
        out = runner.invoke(app, ["-d", str(db), *args])
        assert out.exit_code == code, out.output
        return out.output

    assert "No goals yet" in run("goal")
    assert "Goal added: Holiday, 60,000 in today's prices by 2031-07." in run("goal", "add", "Holiday", "60000", "--by", "2031-07")
    assert "Goal changed: holiday, 65,000" in run("goal", "add", "holiday", "65000", "--by", "2031-07", "--note", "a week")
    assert "Goal added: Worth" in run("goal", "add", "Worth", "100000", "--by", "2031-08", "--worth")
    out = run("goal", "list")
    assert "a week" in out and "worth" in out and "65,000" in out
    out = run("goal", "--draws", "100")
    assert "Goals ·" in out and "Worth (net worth)" in out and "docs/METHOD.md §38" in out
    assert "Goals · 2031-07-01 ·" in run("goal", "--date", "2031-07-01", "--draws", "100")
    assert "Goal removed: Worth." in run("goal", "remove", "wor")
    assert "No goal is named" in run("goal", "remove", "boat", code=1)
    assert "has passed" in run("goal", "add", "Old", "5", "--by", "2020-01", code=1)
