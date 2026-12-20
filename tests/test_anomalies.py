"""Unusual payments in a ledger (reports.anomalies): a small household with one oddity at a time, and the made-up
households of ``anomaly_bench`` with planted ones."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from anomaly_bench import TWICE, check, cpi_session, found, household, plant
from sqlalchemy import delete

from financeproject.core.anomaly import SENSITIVITY
from financeproject.core.dates import add_months, month_end, month_start
from financeproject.core.inflation import Deflator
from financeproject.errors import FinanceError
from financeproject.ingest.learn import simple_transactions
from financeproject.ledger.accounts import create_account
from financeproject.ledger.db import init_db, make_engine, session_scope
from financeproject.ledger.models import IndexValue
from financeproject.ledger.transactions import record_expense, record_income
from financeproject.prices.store import load_index
from financeproject.prices.update import load_bundled_cpi
from financeproject.reports.anomalies import INFO, WARNING, WHAT, label_of, scan, what

FIRST = date(2025, 1, 1)
LAST = date(2026, 2, 28)
BASKET = ("512.40", "478.90", "601.15", "455.00", "530.75", "498.20", "567.35", "620.10", "489.95")
BILL = ("905.10", "948.60", "871.30", "930.25", "889.90", "961.40", "918.75")


def spend(session, amount, category, on, payee, account="Card"):
    return record_expense(session, D(str(amount)), category, account, on, payee, payee=payee).id


@pytest.fixture
def home(session):
    """Fourteen quiet months: salary, rent, a subscription, an electricity bill and a shop every fourth day."""
    create_account(session, "Assets:Bank:Checking", kind="checking")
    create_account(session, "Liabilities:Credit Card:Card", kind="credit_card")
    create_account(session, "Assets:Cash:Dollars", kind="cash", commodity="USD")
    for path in ("Income:Salary", "Expenses:Rent", "Expenses:Subscriptions", "Expenses:Electricity", "Expenses:Groceries", "Expenses:Home"):
        create_account(session, path)
    month, index = FIRST, 0
    while month <= LAST:
        record_income(session, D(60000), "Salary", "Checking", month, "EMPLOYER", payee="EMPLOYER")
        spend(session, 20000, "Rent", month + timedelta(days=2), "LANDLORD", "Checking")
        spend(session, 200, "Subscriptions", month + timedelta(days=6), "VIDEO STREAMING")
        spend(session, BILL[index % len(BILL)], "Electricity", month + timedelta(days=9), "ELECTRICITY COMPANY", "Checking")
        month, index = add_months(month, 1), index + 1
    on, index = FIRST + timedelta(days=1), 0
    while on <= LAST:
        spend(session, BASKET[index % len(BASKET)], "Groceries", on, f"CORNER MARKET {1000 + index}")
        on, index = on + timedelta(days=4), index + 1
    return session


def all_of(session, sensitivity="normal", today=LAST + timedelta(days=60)):
    return scan(session, today, (today - FIRST).days + 1, sensitivity)


def shown(f) -> str:
    code, parts = what(f, lambda v, d: f"{v:.{d}f}", lambda v, d: f"{v * 100:.{d}f}%")
    return f"{label_of(f)}: {WHAT[code].format(**parts)}"


# ------------------------------------------------------------------ nothing unusual


def test_a_quiet_household_has_nothing_unusual(home):
    for sensitivity in SENSITIVITY:
        assert all_of(home, sensitivity).findings == []
    report = scan(home, LAST, 30)
    assert report.checked == 4 + 7 and report.compared == report.checked and report.payments == 0 and report.notes == []
    assert report.first == FIRST and report.chance == {"series": 0.01, "payee": 0.01}
    assert report.matter == pytest.approx(0.001 * 25_250, rel=0.03)  # a thousandth of a month's spending


def test_an_empty_or_a_new_ledger(session):
    report = scan(session, LAST)
    assert (report.findings, report.checked, report.compared, report.first) == ([], 0, 0, None)
    create_account(session, "Assets:Cash:Wallet", kind="cash")
    create_account(session, "Expenses:Food")
    spend(session, 5000, "Food", LAST - timedelta(days=3), "SOMEWHERE", "Wallet")
    report = scan(session, LAST)
    assert report.findings == [] and report.checked == 1 and report.compared == 0 and report.notes == ["short"]


def test_what_was_asked_must_make_sense(home):
    with pytest.raises(FinanceError, match="low, normal, high"):
        scan(home, LAST, sensitivity="max")
    with pytest.raises(FinanceError, match="at least one day"):
        scan(home, LAST, 0)


# ------------------------------------------------------------------ recurring payments


def test_a_fixed_amount_that_changed_is_news_once(home):
    changed = [spend(home, 260, "Subscriptions", date(2026, k, 7), "VIDEO STREAMING") for k in (3, 4, 5)]
    raised = spend(home, 27000, "Rent", date(2026, 3, 3), "LANDLORD", "Checking")
    report = all_of(home, today=date(2026, 5, 31))
    assert {(f.transaction_id, f.basis, f.severity) for f in report.findings} == {(changed[0], "fixed", INFO), (raised, "fixed", INFO)}
    subscription = next(f for f in report.findings if f.transaction_id == changed[0])
    assert shown(subscription) == "Amount changed: It was 200.00 the last 14 times; now 260.00 (+30%)." and subscription.chance == 0.0


def test_a_bill_far_from_its_level(home):
    def bill(amount, month):
        return spend(home, amount, "Electricity", date(2026, month, 10), "ELECTRICITY COMPANY", "Checking")

    high = bill(3100, 3)
    bill(2900, 4)  # the same news as the month before
    for month, amount in ((5, 920), (6, 905), (7, 940), (8, 915)):
        bill(amount, month)  # back at what was usual: far from the last two, but no news
    low = bill(210, 9)
    bill(930, 10)
    findings = {f.transaction_id: f for f in all_of(home, today=date(2026, 10, 31)).findings}
    assert set(findings) == {high, low}
    assert (findings[high].severity, findings[high].basis, findings[high].count) == (WARNING, "level", 13)
    assert shown(findings[high]).startswith("Far from its usual: 3.4× what to expect from its earlier payments (9")
    assert findings[low].severity == INFO and "2% of what to expect" in shown(findings[low])  # it costs less


def test_a_bill_that_stays_high_is_told_once(home):
    first = spend(home, 3100, "Electricity", date(2026, 3, 10), "ELECTRICITY COMPANY", "Checking")
    for month, amount in ((4, 2950), (5, 3240), (6, 3080), (7, 3010), (8, 3150)):
        spend(home, amount, "Electricity", date(2026, month, 10), "ELECTRICITY COMPANY", "Checking")
    assert [f.transaction_id for f in all_of(home, today=date(2026, 8, 31)).findings] == [first]


def test_a_lower_salary_is_a_warning_and_a_higher_one_news(home):
    for k, amount in enumerate((61200, 59100, 60700, 58800, 61900, 60100), 3):  # it varies now: overtime
        record_income(home, D(amount), "Salary", "Checking", date(2026, k, 1), "EMPLOYER", payee="EMPLOYER")
    low = record_income(home, D(21000), "Salary", "Checking", date(2026, 9, 1), "EMPLOYER", payee="EMPLOYER").id
    record_income(home, D(60500), "Salary", "Checking", date(2026, 10, 1), "EMPLOYER", payee="EMPLOYER")
    high = record_income(home, D(150000), "Salary", "Checking", date(2026, 11, 1), "EMPLOYER", payee="EMPLOYER").id
    findings = {f.transaction_id: f for f in all_of(home, today=date(2026, 11, 30)).findings if f.label == "EMPLOYER"}
    assert {k: (f.severity, f.direction) for k, f in findings.items()} == {low: (WARNING, 1), high: (INFO, 1)}


def test_a_bill_with_a_season_is_compared_with_the_year_before():
    """A gas bill six times as high in winter: the first winter stands out, the next one only if it is out of line."""
    with cpi_session() as s:
        home = household(3, Deflator(load_index(s)), purchases=20, steps=False)
        gas = [p for p in home.payments if p.payee == "GAS COMPANY"]
        last_winter = [p for p in gas if date(2025, 11, 1) <= p.on <= date(2026, 3, 31)]
        ids = {f.transaction_id for f in check(s, home, "normal").findings}
        assert not ids & {p.id for p in last_winter}
        last_winter[2].amount *= 4
        finding = next(f for f in check(s, home, "normal").findings if f.transaction_id == last_winter[2].id)
        assert finding.basis == "season" and finding.severity == WARNING and 2.5 < finding.ratio < 6
        assert "same month a year before" in shown(finding) and label_of(finding) == "Far from its season"


# ------------------------------------------------------------------ other payments


def test_a_large_purchase_at_a_known_shop(home):
    large = spend(home, 4800, "Groceries", date(2026, 3, 2), "CORNER MARKET 77")
    spend(home, 900, "Groceries", date(2026, 3, 6), "CORNER MARKET 78")
    spend(home, 12, "Groceries", date(2026, 3, 8), "CORNER MARKET 79")  # a small one is nothing
    (finding,) = all_of(home).findings
    assert finding.transaction_id == large and finding.basis == "payee" and finding.severity == WARNING and finding.count == 16
    assert shown(finding).startswith("Large for this payee: 9.") and "the usual payment here (51" in shown(finding)
    assert 0 < finding.chance < 1e-6


def test_a_big_basket_every_month_is_told_once(home):
    """Small baskets and a big one each month at the same shop: the first is news, the ones about as large are not."""
    months = ((6, 4100), (7, 3900), (8, 4700), (9, 4250), (10, 4400))
    first, *_ = [spend(home, amount, "Groceries", date(2025, month, 20), "CORNER MARKET 5") for month, amount in months]
    larger = spend(home, 6500, "Groceries", date(2025, 11, 20), "CORNER MARKET 5")  # well above the largest before it
    spend(home, 5900, "Groceries", date(2025, 12, 20), "CORNER MARKET 5")
    for sensitivity in SENSITIVITY:
        assert [f.transaction_id for f in all_of(home, sensitivity).findings] == [larger, first], sensitivity


@pytest.mark.parametrize("again, told", [(date(2026, 3, 10), 1), (date(2026, 4, 20), 2)])
def test_what_is_bought_once_a_year_is_remembered_for_a_year_and_a_month(home, again, told):
    spend(home, 5200, "Groceries", date(2025, 3, 1), "CORNER MARKET 5")  # the shopping before a holiday
    spend(home, 5600, "Groceries", again, "CORNER MARKET 5")  # 374 days later, or 415
    assert len(all_of(home).findings) == told


def test_prices_that_rose_do_not_make_a_purchase_large():
    """The same basket now and then in 2021 and again in the middle of 2023, when prices had more than doubled."""
    days = [date(2021, 1, 5) + timedelta(days=k) for k in (0, 9, 50, 61, 95, 140, 149, 190, 222, 268)] + [date(2023, 6, 5)]

    def last_is_large(cpi: bool, currency: str = "TRY") -> bool:
        engine = make_engine(":memory:")
        init_db(engine)
        with session_scope(engine) as s:
            load_bundled_cpi(s)
            level = Deflator(load_index(s)).level
            if not cpi:
                s.execute(delete(IndexValue))
            create_account(s, "Assets:Cash:Wallet", kind="cash", commodity=currency)
            create_account(s, "Expenses:Tools")
            amounts = [round(100 * level(on) / level(days[0]), 2) for on in days]
            assert amounts[-1] > 2.2 * amounts[-2]
            last = [spend(s, amount, "Tools", on, "HARDWARE", "Wallet") for on, amount in zip(days, amounts)][-1]
            findings = scan(s, days[-1], 60).findings
            assert all(f.transaction_id == last and f.basis == "payee" for f in findings)
            return bool(findings)

    assert not last_is_large(cpi=True)
    assert last_is_large(cpi=False)
    assert last_is_large(cpi=True, currency="USD")  # the index is for lira: dollars are taken as they are


def test_a_charge_made_twice(home):
    first = spend(home, 1340, "Home", date(2026, 3, 4), "CORNER MARKET 1")
    second = spend(home, 1340, "Home", date(2026, 3, 6), "CORNER MARKET 2")
    (twin,) = [f for f in all_of(home).findings if f.kind == "duplicate"]
    assert (twin.transaction_id, twin.other_id, twin.other_on, twin.severity) == (second, first, date(2026, 3, 4), WARNING)
    assert shown(twin) == "Charged twice: The same amount was charged to this payee on 2026-03-04 too."
    # another account, another amount, a week later, too small to matter: not twins
    spend(home, 777, "Home", date(2026, 3, 10), "CORNER MARKET 3")
    spend(home, 777, "Home", date(2026, 3, 10), "CORNER MARKET 4", "Checking")
    spend(home, "777.10", "Home", date(2026, 3, 11), "CORNER MARKET 5")
    spend(home, 777, "Home", date(2026, 3, 17), "CORNER MARKET 6")
    for _ in range(2):
        spend(home, 15, "Home", date(2026, 3, 20), "CORNER MARKET 7")
    assert [f.transaction_id for f in all_of(home).findings if f.kind == "duplicate"] == [second]


def test_a_payee_that_is_paid_twice_by_habit(home):
    """A travel card topped up by the same sum, often twice a day: the first two pairs are listed, then it is known."""
    top_ups = [
        spend(home, 100, "Home", date(2026, 3, day), "TRAVEL CARD") for day in (2, 2, 9, 9, 16, 16, 23, 23)
    ]
    twice = [f for f in all_of(home).findings if f.kind == "duplicate"]
    assert sorted(f.transaction_id for f in twice) == [top_ups[1], top_ups[3]]
    assert shown(twice[-1]) == "Charged twice: The same amount was charged to this payee twice on 2026-03-02."


def test_a_large_payment_to_somebody_new(home):
    early = spend(home, 30000, "Home", date(2025, 2, 20), "FURNITURE WORLD")  # everybody is new at first
    roof = spend(home, 14000, "Home", date(2026, 3, 5), "ROOF REPAIR")
    spend(home, 15000, "Home", date(2026, 3, 25), "ROOF REPAIR")  # known by now
    spend(home, 1500, "Home", date(2026, 3, 9), "FLORIST")  # new, but not large
    spend(home, 9000, "Home", date(2026, 3, 12), "FURNITURE WORLD IZMIR")  # seen before, under nearly the same name
    (finding,) = [f for f in all_of(home).findings if f.kind == "new_payee"]
    assert finding.transaction_id == roof != early and finding.severity == WARNING and finding.chance is None
    # the middle one of the basket is 512.40; the year before held eleven rents and the rest, 23,411 a month
    assert shown(finding) == "New payee, large: First payment to this payee: 60% of a month's spending, 27.3× the usual one-off payment (512.40)."
    # 1,500 is under a tenth of a month's spending, and over a twentieth of it, but under three usual payments
    assert [f.label for f in all_of(home, "high").findings if f.kind == "new_payee"] == ["ROOF REPAIR"]
    assert [f.label for f in all_of(home, "low").findings if f.kind == "new_payee"] == ["ROOF REPAIR"]


def test_a_large_payment_to_somebody_hardly_known(home):
    """A small charge and then a large one: the large one is not to somebody new, and has no history either."""
    spend(home, "9.90", "Home", date(2026, 3, 5), "WEB SHOP")
    large = spend(home, 14000, "Home", date(2026, 3, 8), "WEB SHOP")
    spend(home, 35000, "Home", date(2026, 3, 20), "WEB SHOP")  # two and a half times that: not news any more
    spend(home, 1800, "Home", date(2026, 3, 21), "FLORIST")
    spend(home, 2200, "Home", date(2026, 3, 22), "FLORIST")  # not three times
    spend(home, 300, "Home", date(2026, 3, 23), "BAKERY")
    spend(home, 1400, "Home", date(2026, 3, 24), "BAKERY")  # more than three times, but not large for the household
    branch = spend(home, 7000, "Groceries", date(2026, 3, 26), "CORNER MARKET IZMIR")  # the market, by another name
    record_income(home, D(20), "Salary", "Checking", date(2026, 3, 27), "A FRIEND", payee="A FRIEND")
    friend = spend(home, 12000, "Home", date(2026, 3, 28), "A FRIEND")  # paid us before, but we never paid them
    findings = {f.transaction_id: f for f in all_of(home).findings}
    # the market was visited 106 times; 84 of the visits and the eight payments above fall in the year before the 28th
    assert {k: (f.kind, f.basis, f.severity, f.count) for k, f in findings.items()} == {
        large: ("amount", "few", WARNING, 1), branch: ("amount", "few", WARNING, 106), friend: ("new_payee", "", WARNING, 92),
    }
    assert shown(findings[large]) == (
        "Large for this payee: 1414.1× the largest payment made to this payee before (9.90); 60% of a month's spending."
    )
    assert findings[branch].usual == D("620.10") and findings[branch].chance is None


# ------------------------------------------------------------------ only what came before


def test_later_payments_do_not_change_what_was_found(home):
    spend(home, 4800, "Groceries", date(2025, 10, 2), "CORNER MARKET 77")
    spend(home, 14000, "Home", date(2025, 11, 5), "ROOF REPAIR")
    then = scan(home, date(2025, 11, 30), 90)
    assert len(then.findings) == 2
    now = scan(home, LAST, 1000)
    assert [f for f in now.findings if f.on <= then.today] == then.findings
    # asked about a past day, the scan does not see what came after it
    simple = [row for row in simple_transactions(home) if row[0].date <= then.today]
    assert scan(home, then.today, 90, simple=simple) == then


@pytest.fixture(scope="module")
def made_up():
    """Six small made-up households with planted anomalies, the prices they follow, and a session to scan them in."""
    with cpi_session() as s:
        deflator = Deflator(load_index(s))
        yield s, deflator, [plant(household(k, deflator, purchases=45), k) for k in range(6)]


def test_a_scan_every_month_finds_what_one_at_the_end_does(made_up):
    s, _, homes = made_up
    rows, by_month = homes[0].rows(), set()
    month = month_start(homes[0].start)
    while month <= homes[0].end:
        last = month_end(month)
        by_month |= {(f.transaction_id, f.kind) for f in scan(s, last, (last - month).days + 1, simple=rows).findings}
        month = add_months(month, 1)
    assert by_month == {(f.transaction_id, f.kind) for f in check(s, homes[0], "normal").findings} and len(by_month) > 10


def test_a_ledger_and_its_rows_give_the_same(made_up, session):
    """The benchmark hands the scan rows made by hand; the same payments written to a ledger give the same report."""
    _, deflator, _ = made_up
    home = plant(household(1, deflator, months=24, purchases=15, shops=12), 1, shops=3, twice=2)
    load_bundled_cpi(session)
    create_account(session, "Assets:Bank:Checking", kind="checking")
    create_account(session, "Liabilities:Credit Card:Card", kind="credit_card")
    for path in {p.category for p in home.payments}:
        create_account(session, path)
    ids = {}
    for p in home.payments:
        record = record_income if p.income else record_expense
        ids[record(session, D(f"{p.amount:.2f}"), p.category, p.account, p.on, f"POS {p.payee}", payee=p.payee).id] = p.id
    written, rows = scan(session, home.end, 800), scan(session, home.end, 800, simple=home.rows())
    assert len(rows.findings) >= 6 and (written.checked, written.compared, written.chance) == (rows.checked, rows.compared, rows.chance)
    assert [(ids[f.transaction_id], f.kind, f.basis, f.severity, f.usual, f.chance) for f in written.findings] == [
        (f.transaction_id, f.kind, f.basis, f.severity, f.usual, f.chance) for f in rows.findings
    ]


# ------------------------------------------------------------------ how well it works


def test_the_planted_anomalies_are_found(made_up):
    s, _, homes = made_up
    planted, hits = {}, {}
    for home in homes:
        there, got = found(home, check(s, home, "normal"))
        for tag, n in there.items():
            planted[tag] = planted.get(tag, 0) + n
            hits[tag] = hits.get(tag, 0) + got[tag]
    bills = [tag for tag in planted if tag.startswith("bill") and tag != "bill ×2"]
    assert sum(planted[t] for t in bills) >= 12 and sum(hits[t] for t in bills) >= 0.9 * sum(planted[t] for t in bills)
    assert planted[TWICE] == 36 and hits[TWICE] >= 30
    shops = [(planted[f"purchase ×{k}"], hits[f"purchase ×{k}"]) for k in (3, 5, 10)]
    assert [n for n, _ in shops] == [18, 18, 18] and shops[2][1] >= 15 and 0 < shops[0][1] < shops[1][1] < shops[2][1]


def test_false_alarms_stay_near_the_budget(made_up):
    """Households with nothing unusual in them: two kinds of judgment, so twice the budget a year in all."""
    s, deflator, _ = made_up
    homes = [household(k, deflator, purchases=45, steps=False) for k in range(6)]
    rates = {}
    for sensitivity, level in SENSITIVITY.items():
        rates[sensitivity] = sum(len(check(s, home, sensitivity).findings) for home in homes) / (3 * len(homes))
        assert rates[sensitivity] <= 1.5 * 2 * level.budget, sensitivity
    assert rates["low"] < rates["normal"] < rates["high"]


def test_a_big_basket_every_month_does_not_fill_the_list(made_up):
    """Before the most paid at a shop in the past year counted, most of them were listed: 25 a year."""
    s, deflator, _ = made_up
    homes = [household(k, deflator, purchases=45, steps=False, big=True) for k in range(4)]
    assert sum(len(check(s, home, "normal").findings) for home in homes) / (3 * len(homes)) <= 6


def test_a_higher_sensitivity_keeps_what_a_lower_one_found(made_up):
    s, _, homes = made_up
    for home in homes[:3]:
        ids = {}
        for sensitivity in SENSITIVITY:  # a series tells a change once, so there it may be told a payment earlier
            ids[sensitivity] = {(f.transaction_id, f.kind) for f in check(s, home, sensitivity).findings if f.basis not in ("level", "season")}
        assert ids["low"] <= ids["normal"] <= ids["high"]
