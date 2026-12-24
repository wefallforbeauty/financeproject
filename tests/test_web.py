"""The web interface (``finance ui``): who may use it, every page, the main tasks, the translation.

The application runs in the test process (FastAPI's test client): nothing
listens on a port and nothing goes to the internet. Templates run with
``StrictUndefined``, so a name a page uses but its view does not give fails
here instead of showing as an empty space.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from html import unescape
from html.parser import HTMLParser
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from jinja2 import StrictUndefined
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from financeproject import config
from financeproject.cli import app as cli_app
from financeproject.core.dates import add_months, month_end, month_start
from financeproject.core.kinds import KINDS
from financeproject.core.recurring import PERIODS
from financeproject.errors import FinanceError
from financeproject.ingest import drafts
from financeproject.ingest.rules import add_rule
from financeproject.ingest.statement import StatementLine
from financeproject.ledger.accounts import create_account, find_account
from financeproject.ledger.db import create_ledger, make_engine, session_scope
from financeproject.ledger.models import (
    Account,
    Change,
    ImportBatch,
    ImportLink,
    Transaction,
)
from financeproject.ledger.queries import account_balance
from financeproject.ledger.transactions import (
    opening_balance,
    record_expense,
    record_income,
)
from financeproject.web import security, server, shortcut
from financeproject.web.app import ACTION_LABELS, create_app, templates
from financeproject.web.forms import kind_groups, percent_value
from financeproject.web.i18n import LANGUAGES, Translator, catalog, translator
from financeproject.web.jobs import Jobs
from financeproject.web.views import drafts as drafts_view
from financeproject.web.views import imports as imports_view
from financeproject.web.views.accounts import SECTIONS
from financeproject.web.views.dashboard import UNITS

TOKEN = "token-for-the-tests-" + "x" * 23
BASE = "http://127.0.0.1:8765"
CSRF = security.csrf_for(TOKEN)
WEB = Path(str(resources.files("financeproject.web")))
TODAY = date.today()
NOW = (TODAY.isoformat(), (TODAY + timedelta(days=1)).isoformat())
"""The day a page says is today: the tests started on ``TODAY`` and may end after midnight."""
LAST_MONTH = add_months(month_start(TODAY), -1)


@pytest.fixture(autouse=True)
def strict_templates(monkeypatch):
    monkeypatch.setattr(templates.env, "undefined", StrictUndefined)


def make_client(db: Path, *, login: bool = True) -> TestClient:
    client = TestClient(create_app(db, token=TOKEN, port=8765), base_url=BASE)
    if login:
        assert client.get("/login", params={"token": TOKEN}, follow_redirects=False).status_code == 303
    return client


@contextlib.contextmanager
def opened(path: Path):
    engine = make_engine(path)
    try:
        with session_scope(engine) as s:
            yield s
    finally:
        engine.dispose()


@pytest.fixture
def ledger() -> Path:
    """A small household: a checking account, a credit card, a wallet; a salary and some spending last month."""
    path = config.default_db_path()
    create_ledger(path)
    with opened(path) as s:
        create_account(s, "Assets:Bank:Checking", kind="checking", institution="Bank A")
        create_account(s, "Liabilities:Credit Card:Bonus", kind="credit_card")
        create_account(s, "Assets:Cash:Wallet", kind="cash")
        create_account(s, "Expenses:Food:Groceries")
        create_account(s, "Income:Salary")
        start = add_months(LAST_MONTH, -2)
        opening_balance(s, "Checking", D(20000), start)
        opening_balance(s, "Wallet", D(500), start)
        record_income(s, D(40000), "Salary", "Checking", LAST_MONTH, "Salary")
        record_expense(s, D("1250.40"), "Groceries", "Bonus", LAST_MONTH + timedelta(days=2), "MARKET 1234", "Market")
        record_expense(s, D(300), "Expenses:Uncategorized", "Wallet", LAST_MONTH + timedelta(days=4), "KIOSK 99")
    return path


@pytest.fixture
def web(ledger) -> TestClient:
    return make_client(ledger)


def post(client: TestClient, url: str, data: dict | None = None, **kwargs):
    return client.post(url, data={"csrf_token": CSRF, **(data or {})}, follow_redirects=False, **kwargs)


def count(path: Path, model) -> int:
    with opened(path) as s:
        return s.scalar(select(func.count()).select_from(model))


def transaction_id(path: Path, description: str) -> int:
    with opened(path) as s:
        return s.scalar(select(Transaction.id).where(Transaction.description == description))


def hidden_fields(page: str, action: str) -> dict[str, str]:
    """The hidden inputs of the form that posts to ``action``."""
    start = page.index(f'action="{action}"')
    form = page[start : page.index("</form>", start)]
    return {k: unescape(v) for k, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', form)}


class FormReader(HTMLParser):
    """What a browser would send for each form of a page if nobody touched it: action → fields. In a list with nothing
    marked as chosen, that is its first option."""

    def __init__(self, page: str):
        super().__init__(convert_charrefs=True)
        self.forms: dict[str, dict[str, str]] = {}
        self._form: dict[str, str] | None = None
        self._select = self._text = None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = self.forms.setdefault(a.get("action", ""), {})
        elif self._form is None:
            return
        elif tag == "input" and a.get("name") and (a.get("type") not in ("checkbox", "radio") or "checked" in a):
            self._form[a["name"]] = a.get("value") or ""
        elif tag == "select":
            self._select = a.get("name")
        elif tag == "option" and self._select and (self._select not in self._form or "selected" in a):
            self._form[self._select] = a.get("value") or ""
        elif tag == "textarea":
            self._text = a["name"]
            self._form[self._text] = ""

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag == "select":
            self._select = None
        elif tag == "textarea":
            self._text = None

    def handle_data(self, data):
        if self._form is not None and self._text:
            self._form[self._text] += data


def wait_for_job(client: TestClient, seconds: float = 60.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = client.app.state.jobs.current
        if job is not None and not job.running:
            return job
        time.sleep(0.05)
    raise AssertionError("the task did not finish")


# --------------------------------------------------------------------------- who may use it


def test_pages_need_the_login_link(ledger):
    client = make_client(ledger, login=False)
    answer = client.get("/")
    assert answer.status_code == 401 and "finance ui" in answer.text
    assert client.post("/settings/backup", data={"csrf_token": CSRF}).status_code == 401
    assert client.get("/ping").text == "financeproject"
    assert client.get("/static/css/app.css").status_code == 200
    assert client.get("/login", params={"token": "wrong"}).status_code == 401
    answer = client.get("/login", params={"token": TOKEN}, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"] == "/"
    cookie = answer.headers["set-cookie"].lower()
    assert cookie.startswith("fp_session_8765=") and "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/").status_code == 200


def test_the_login_link_leads_only_to_this_site(ledger):
    client = make_client(ledger, login=False)
    for target, expected in [
        ("/transactions?q=a", "/transactions?q=a"),
        ("//evil.example/", "/"),
        ("/\\evil.example", "/"),
        ("https://evil.example/", "/"),
    ]:
        answer = client.get("/login", params={"token": TOKEN, "next": target}, follow_redirects=False)
        assert answer.headers["location"] == expected, target


def test_other_addresses_are_refused(web):
    assert web.get("/", headers={"host": "evil.example:8765"}).status_code == 400
    assert web.get("/", headers={"host": "127.0.0.1:9999"}).status_code == 400
    assert web.get("/", headers={"host": "localhost:8765"}).status_code == 200


def test_changes_need_the_form_token_and_this_site(web):
    assert web.post("/settings/backup", follow_redirects=False).status_code == 403
    assert web.post("/settings/backup", data={"csrf_token": "x"}, follow_redirects=False).status_code == 403
    assert web.post("/settings/backup", headers={"X-CSRF-Token": CSRF}, follow_redirects=False).status_code == 303
    assert post(web, "/settings/backup").status_code == 303
    assert post(web, "/settings/backup", headers={"Origin": "http://evil.example"}).status_code == 403
    assert post(web, "/settings/backup", headers={"Origin": "null"}).status_code == 403
    assert post(web, "/settings/backup", headers={"Origin": BASE}).status_code == 303


def test_responses_forbid_framing_outside_scripts_and_caching(web):
    answer = web.get("/")
    policy = answer.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy and "unsafe-eval" not in policy
    assert answer.headers["x-frame-options"] == "DENY" and answer.headers["cache-control"] == "no-store"
    # not no-referrer: then browsers send "Origin: null" with form posts, and the origin check refuses them
    assert answer.headers["referrer-policy"] == "same-origin" and '<meta name="referrer" content="same-origin">' in answer.text
    assert "no-store" not in web.get("/static/js/app.js").headers.get("cache-control", "")


def test_templates_have_no_inline_scripts():
    """The Content-Security-Policy would block them, so pages must not need them."""
    for path in sorted((WEB / "templates").glob("*.html")):
        text = path.read_text(encoding="utf-8")
        for tag in re.findall(r"<script\b[^>]*>", text):
            assert "src=" in tag or 'type="application/json"' in tag, (path.name, tag)
        assert not re.search(r"\son[a-z]+\s*=", text), path.name
        assert "javascript:" not in text and "hx-on" not in text and 'style="' not in text, path.name


def test_too_large_requests_are_refused(web, monkeypatch):
    monkeypatch.setattr(security, "MAX_BODY", 1000)
    answer = post(web, "/import/preview", files={"file": ("big.csv", b"x" * 5000, "text/csv")})
    assert answer.status_code == 413


# --------------------------------------------------------------------------- pages


@pytest.mark.parametrize("language", ["en", "tr"])
def test_every_page_renders(web, ledger, language):
    config.save_setting("display", "language", language)
    with opened(ledger) as s:
        transactions = list(s.scalars(select(Transaction.id)))
        accounts = list(s.scalars(select(Account.id)))
    pages = [
        "/", "/transactions", "/transactions?q=market", "/transactions?uncategorized=1", "/transactions?page=2",
        "/transactions/new", "/transactions/new?kind=income", "/transactions/new?kind=transfer",
        "/transactions/new?kind=exchange", "/transactions/new?kind=nonsense", "/import", "/imports", "/categorize",
        "/accounts", "/history", "/settings",
        *[f"/transactions/{n}" for n in transactions], *[f"/accounts/{n}" for n in accounts],
    ]
    for page in pages:
        answer = web.get(page)
        assert answer.status_code == 200, (page, answer.text[:300])
        assert f'<html lang="{language}"' in answer.text, page


def test_the_overview(web):
    page = web.get("/").text
    assert "58,950" in page  # 20,000 + 40,000 + 500 − 300 − 1,250.40 owed on the card
    assert "1 transaction needs a category." in page and 'href="/categorize"' in page
    found = re.search(r'<script type="application/json" id="networth-data">(.*?)</script>', page, re.DOTALL)
    chart = json.loads(found.group(1))
    assert chart["unit"] == "nominal_try" and chart["dates"][-1] in NOW
    assert chart["units"]["nominal_try"][-1] == pytest.approx(58949.60)
    assert "usd" not in chart["summaries"]  # no dollar price in this ledger
    assert chart["summaries"]["nominal_try"].startswith("Net worth in TRY from ")
    assert 'data-unit-table="nominal_try"' in page  # the same numbers as a table
    assert "40,000" in page  # last month's income


def test_an_empty_ledger_and_errors(ledger):
    web = make_client(ledger)
    assert web.get("/transactions/99999").status_code == 404
    assert "Not found" in web.get("/accounts/99999").text
    missing = web.get("/no/such/page")
    assert missing.status_code == 404 and "<html" in missing.text and "Not found" in missing.text
    icon = make_client(ledger, login=False).get("/favicon.ico")  # browsers ask before logging in
    assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
    fresh = config.data_dir() / "other.sqlite"
    create_ledger(fresh)
    page = make_client(fresh).get("/").text
    assert "Start by adding your accounts" in page and "The chart appears once there are transactions." in page


def test_the_welcome_page_until_there_is_a_ledger():
    path = config.default_db_path()
    web = make_client(path)
    answer = web.get("/", follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"] == "/welcome"
    assert "Create my ledger" in web.get("/welcome").text
    answer = post(web, "/welcome/create")
    assert answer.status_code == 303 and answer.headers["location"] == "/accounts"
    assert path.exists()
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "Your ledger is ready" in web.get("/accounts").text
    assert web.get("/welcome", follow_redirects=False).headers["location"] == "/"


def test_a_file_that_is_not_a_ledger():
    path = config.data_dir() / "notes.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as con:
        con.execute("CREATE TABLE notes (text TEXT)")
        con.commit()
    answer = make_client(path).get("/")
    assert answer.status_code == 400 and "is not a financeproject ledger" in answer.text


def test_a_ledger_made_by_version_03_gets_the_new_tables(ledger):
    with contextlib.closing(sqlite3.connect(ledger)) as con:  # as 03 left it: no history, no import records
        con.executescript("DROP TABLE import_transactions; DROP TABLE imports; DROP TABLE changes;")
    web = make_client(ledger)
    assert web.get("/history").status_code == 200 and web.get("/imports").status_code == 200
    with contextlib.closing(sqlite3.connect(ledger)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"changes", "imports", "import_transactions"} <= tables


def test_a_busy_ledger(web, monkeypatch):
    from financeproject.web.views import history

    def locked(*args, **kwargs):
        raise OperationalError("SELECT", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(history, "recent_changes", locked)
    answer = web.get("/history")
    assert answer.status_code == 503 and "The ledger is busy" in answer.text


def test_numbers_and_accounts_as_pages_show_them():
    from financeproject.web.app import money, percent, route, row_amount

    assert money(D("-1250.4")) == "\u22121,250.40" and money(None) == "—"
    assert (percent(0.063, 1, sign=True), percent(-0.0412, 1), percent(0.5), percent(None)) == ("+6.3%", "\u22124.1%", "50%", "—")
    config.save_setting("display", "language", "tr")
    assert percent(0.063, 1, sign=True) == "+%6.3"
    row = lambda amount, accounts, categories=(): SimpleNamespace(
        amount=D(amount), accounts=accounts, categories=categories, commodity="TRY"
    )
    payment = row("22312.82", ("Liabilities:Credit Card:Bonus", "Assets:Bank:Checking"))
    assert route(payment) == ["Bank:Checking", "Credit Card:Bonus"]  # money out first
    assert row_amount(payment) == "22,312.82"  # a transfer has no sign
    assert row_amount(row("-649", ("Assets:Bank:Checking",), ("Expenses:Bills",))) == "\u2212649.00"
    assert row_amount(row("100", ("Assets:Bank:Checking",), ("Income:Salary",))) == "+100.00"


def test_upcoming_payments_in_the_interface_language():
    from financeproject.reports.recurring import Upcoming
    from financeproject.web.views.dashboard import coming_text

    month = month_start(TODAY)
    card = Upcoming(month, "Card installments (Bonus)", D(100), "TRY", -1, "installments", "due this month", account="Bonus")
    later = Upcoming(add_months(month, 1), "…", D(100), "TRY", -1, "installments", "due this month", account="Bonus")
    loan = Upcoming(TODAY, "Car: installment 3", D(5), "TRY", -1, "loan", "3 of 24", loan="Car", number=3, count=24)
    rent = Upcoming(TODAY, "Landlord", D(9), "TRY", -1, "recurring", "monthly, about", period="monthly", late=True)
    waiting = replace(rent, late=False, waiting=True)
    en, tr = translator("en"), translator("tr")
    assert coming_text(card, en, month) == ("Card installments (Bonus)", "due this month")
    assert coming_text(later, en, month)[1] == f"due in {add_months(month, 1):%Y-%m}"
    assert coming_text(loan, en, month) == ("Car: installment 3", "3 of 24")
    assert coming_text(rent, en, month) == ("Landlord", "late; monthly, about")
    assert coming_text(waiting, en, month) == ("Landlord", "not entered yet; monthly, about")
    assert coming_text(card, tr, month) == ("Kart taksitleri (Bonus)", "bu ay ödenecek")
    assert coming_text(loan, tr, month) == ("Car: 3. taksit", "3 / 24")
    assert coming_text(rent, tr, month) == ("Landlord", "gecikti; aylık, yaklaşık")
    assert coming_text(waiting, tr, month) == ("Landlord", "henüz girilmedi; aylık, yaklaşık")


# --------------------------------------------------------------------------- transactions


def test_add_edit_and_delete_a_transaction(web, ledger):
    answer = post(web, "/transactions/new", {
        "kind": "expense", "amount": "125,50", "date": TODAY.isoformat(), "category": "Expenses:Food:Groceries",
        "account": "Assets:Cash:Wallet", "description": "Bakery", "payee": "Corner bakery",
    })
    assert answer.status_code == 303
    number = int(answer.headers["location"].rsplit("/", 1)[1])
    page = web.get(f"/transactions/{number}").text
    assert f"Transaction #{number} added." in page and "Corner bakery" in page and "125.50" in page

    answer = post(web, f"/transactions/{number}", {
        "date": TODAY.isoformat(), "description": "Bakery and coffee", "payee": "Corner bakery", "note": "with a friend",
        "amount": "140", "category": "Expenses:Food:Groceries", "account": "Assets:Bank:Checking",
    })
    assert answer.status_code == 303
    page = web.get(f"/transactions/{number}").text
    assert "Saved." in page and "Bakery and coffee" in page and "140.00" in page and "with a friend" in page
    with opened(ledger) as s:
        tx = s.get(Transaction, number)
        assert {p.account.path: p.amount for p in tx.postings} == {"Expenses:Food:Groceries": D(140), "Assets:Bank:Checking": D(-140)}
    post(web, f"/transactions/{number}", {
        "date": TODAY.isoformat(), "description": "Bakery and coffee", "payee": "Corner bakery", "note": "with a friend",
        "amount": "140.00", "category": "Expenses:Food:Groceries", "account": "Assets:Bank:Checking",
    })
    assert "Nothing changed." in web.get(f"/transactions/{number}").text

    answer = post(web, f"/transactions/{number}", {"date": "not a date", "description": "x", "amount": "1"})
    assert answer.status_code == 400 and "Cannot read the date" in answer.text and 'value="not a date"' in answer.text

    answer = post(web, f"/transactions/{number}/delete")
    assert answer.status_code == 303 and answer.headers["location"] == "/transactions"
    assert "A backup was made first" in web.get("/transactions").text
    assert web.get(f"/transactions/{number}").status_code == 404
    assert list(config.backup_dir().glob("*.sqlite"))
    history = web.get("/history").text
    assert history.count(">Edited<") == 1 and ">Deleted<" in history
    with opened(ledger) as s:
        assert {c.action for c in s.scalars(select(Change))} == {"edit", "delete"}


def test_new_transactions_of_every_kind(web, ledger):
    with opened(ledger) as s:
        create_account(s, "Assets:FX:Dollars", kind="fx", commodity="USD")
    answer = post(web, "/transactions/new", {
        "kind": "income", "amount": "2.500,00", "category": "", "new_category": "Bonus", "account": "Assets:Bank:Checking",
    })
    assert answer.status_code == 303
    with opened(ledger) as s:
        assert find_account(s, "Income:Bonus") is not None
    answer = post(web, "/transactions/new", {
        "kind": "expense", "amount": "9000", "category": "Expenses:Food:Groceries", "account": "Liabilities:Credit Card:Bonus",
        "description": "Fridge", "installments": "3", "first_due": add_months(month_start(TODAY), 1).strftime("%Y-%m"),
    })
    assert answer.status_code == 303
    page = web.get(answer.headers["location"]).text
    assert "Installment plan" in page and "1/3" in page and "3,000.00" in page
    assert post(web, "/transactions/new", {
        "kind": "transfer", "amount": "1000", "from": "Assets:Bank:Checking", "to": "Liabilities:Credit Card:Bonus",
    }).status_code == 303
    answer = post(web, "/transactions/new", {
        "kind": "exchange", "from": "Assets:Bank:Checking", "paid": "4100", "to": "Assets:FX:Dollars", "received": "100",
        "description": "Dollars",
    })
    assert answer.status_code == 303
    page = web.get(answer.headers["location"]).text
    assert "only its date, description, payee and note can change" in page
    with opened(ledger) as s:
        assert account_balance(s, find_account(s, "Dollars"), TODAY) == {"USD": D(100)}

    answer = post(web, "/transactions/new", {"kind": "expense", "amount": "", "description": "Lost", "account": "Assets:Cash:Wallet"})
    assert answer.status_code == 400 and "The amount is missing." in answer.text and 'value="Lost"' in answer.text
    answer = post(web, "/transactions/new", {"kind": "expense", "amount": "-5", "category": "Expenses:Food:Groceries", "account": "Assets:Cash:Wallet"})
    assert answer.status_code == 400 and "must be more than zero" in answer.text


def legs(path: Path, number: int) -> list[tuple[str, D, str]]:
    with opened(path) as s:
        return sorted((p.account.path, p.amount, p.commodity_code) for p in s.get(Transaction, number).postings)


def test_a_note_on_an_old_transaction_changes_nothing_else(web, ledger):
    """The form had no option for an account that is closed: the browser showed the first of the list, and saving a note
    moved the transaction there."""
    from financeproject.ledger.accounts import close_account
    from financeproject.ledger.transactions import record_transfer

    with opened(ledger) as s:
        for path, kind in (("Assets:Bank:Old Bank", "checking"), ("Assets:Gold:Grams", "gold"), ("Assets:Gold:Box", "gold")):
            create_account(s, path, kind=kind, commodity="XAU_G" if kind == "gold" else None)
        opening_balance(s, "Old Bank", D(700), LAST_MONTH)
        opening_balance(s, "Grams", D(50), LAST_MONTH)
        numbers = [
            record_expense(s, D(700), "Groceries", "Old Bank", LAST_MONTH + timedelta(days=3), "The last of it").id,
            record_transfer(s, D("12.3456"), "Grams", "Box", LAST_MONTH + timedelta(days=5), "Into the box").id,
        ]
        close_account(s, "Old Bank", LAST_MONTH + timedelta(days=6))
    for number in numbers:
        before = legs(ledger, number)
        form = FormReader(web.get(f"/transactions/{number}").text).forms[f"/transactions/{number}"]
        assert post(web, f"/transactions/{number}", {**form, "note": "looked at again"}).status_code == 303
        assert legs(ledger, number) == before
        with opened(ledger) as s:
            assert s.get(Transaction, number).note == "looked at again"
    page = web.get(f"/transactions/{numbers[0]}").text
    assert '<option value="Assets:Bank:Old Bank" selected>Bank:Old Bank</option>' in page
    assert 'value="12.3456"' in web.get(f"/transactions/{numbers[1]}").text  # it was rounded to 12.35
    # the list filtered by it keeps saying so
    filters = web.get("/transactions", params={"account": "Assets:Bank:Old Bank"}).text
    assert '<option value="Assets:Bank:Old Bank" selected>' in filters and filters.count(" selected>") == 1


def test_saving_a_transaction_as_it_is_changes_nothing(demo_web):
    """Every kind of transaction of the demo, in both number formats."""
    path = demo_web.app.state.ledger.path
    with opened(path) as s:
        shapes: dict[tuple, int] = {}
        for tx in s.scalars(select(Transaction).order_by(Transaction.id)):
            key = tuple(sorted((p.account.path, p.amount > 0) for p in tx.postings))
            shapes[key] = tx.id  # the last one of each
        numbers = sorted(shapes.values())
        assert len(numbers) > 25 and s.scalar(select(func.count()).select_from(Change)) == 0
    for style, some in (("1,234.56", numbers), ("1.234,56", numbers[::3])):
        post(demo_web, "/settings/display", {"language": "en", "theme": "auto", "number_format": style})
        for number in some:
            form = FormReader(demo_web.get(f"/transactions/{number}").text).forms[f"/transactions/{number}"]
            assert post(demo_web, f"/transactions/{number}", form).status_code == 303, number
    assert count(path, Change) == 0


def test_amounts_like_ten_thousand_follow_the_number_format(web, ledger):
    post(web, "/settings/display", {"language": "en", "theme": "auto", "number_format": "1.234,56"})
    answer = post(web, "/transactions/new", {
        "kind": "expense", "amount": "10.000", "category": "Expenses:Food:Groceries", "account": "Assets:Bank:Checking",
        "description": "Ten thousand",
    })
    assert answer.status_code == 303
    with opened(ledger) as s:
        tx = s.get(Transaction, transaction_id(ledger, "Ten thousand"))
        assert max(p.amount for p in tx.postings) == D(10000)
    assert "10.000,00" in web.get(answer.headers["location"]).text
    # written the other way round it is ten, or a slip of a thousand times: asked, not guessed
    answer = post(web, "/transactions/new", {
        "kind": "expense", "amount": "20,000", "category": "Expenses:Food:Groceries", "account": "Assets:Bank:Checking",
    })
    assert answer.status_code == 400 and "can mean 20 or 20000: write one of them" in answer.text
    # a rate has no thousands: 3.495 is three and a half per cent, not 3,495
    assert percent_value("3.495", "rate") == percent_value("3,495", "rate") == D("0.03495")
    assert percent_value("-2", "inflation", negative=True) == D("-0.02")
    for text, message in ((" ", "The rate is missing"), ("-2", "The rate cannot be negative"), ("a lot", "Cannot read the rate 'a lot'")):
        with pytest.raises(FinanceError, match=message):
            percent_value(text, "rate")
    page = web.get("/reports/forecast", params={"inflation": "32.555"}).text
    assert 'value="32.555"' in page and "between -50 % and 1,000 %" not in page


def test_search_and_filters(web):
    page = web.get("/transactions", params={"q": "market"}).text
    assert "Market" in page and "KIOSK 99" not in page
    assert "KIOSK 99" in web.get("/transactions", params={"uncategorized": "1"}).text
    assert "1,250.40" in web.get("/transactions", params={"q": "1250,40"}).text
    page = web.get("/transactions", params={"account": "Expenses:Food:Groceries"}).text
    assert "Market" in page and "Salary" not in page.split('id="tx-results"')[1]
    partial = web.get("/transactions", params={"q": "kiosk"}, headers={"HX-Request": "true", "HX-Target": "tx-results"}).text
    assert "<html" not in partial and "KIOSK 99" in partial
    assert "No transactions found" in web.get("/transactions", params={"q": "nothing like this"}).text
    assert web.get("/transactions", params={"start": "not a date"}).status_code == 400


# --------------------------------------------------------------------------- importing


def preview(web, path: Path, **options):
    data = {"learn": "1", **options}
    return post(web, "/import/preview", data, files={"file": (path.name, path.read_bytes(), "application/octet-stream")})


def test_import_a_statement_then_undo_it(web, ledger, fixtures):
    with opened(ledger) as s:
        create_account(s, "Assets:Bank:Ziraat Checking", kind="checking")
    before = count(ledger, Transaction)
    answer = preview(web, fixtures / "ziraat_statement.xlsx", account="Assets:Bank:Ziraat Checking", opening="1")
    assert answer.status_code == 200, answer.text[:500]
    page = answer.text
    assert "Import 16 transactions" in page and "Ziraat Bankası" in page and "matches" in page
    fields = hidden_fields(page, "/import/confirm")
    upload = imports_view.uploads_dir() / fields["upload_id"]
    saved = next(upload.iterdir())
    assert saved.name == "ziraat_statement.xlsx"
    if os.name == "posix":
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600 and stat.S_IMODE(upload.stat().st_mode) == 0o700
    assert count(ledger, Transaction) == before  # a preview writes nothing

    page = post(web, "/import/confirm", fields).text
    assert "16 transactions added." in page and "the ledger&#39;s is the same" in page
    assert "--reference 12345678-0001" in page  # no loan with this number yet
    assert not upload.exists()  # the uploaded copy is gone
    assert count(ledger, Transaction) == before + 17  # and the opening balance
    with opened(ledger) as s:
        batch = s.scalars(select(ImportBatch)).one()
        assert (batch.file_name, batch.added) == ("ziraat_statement.xlsx", 17)  # with the opening balance

    imports = web.get("/imports").text
    assert "ziraat_statement.xlsx" in imports and f'action="/imports/{batch.id}/undo"' in imports
    assert f"Added by import #{batch.id}" in web.get("/transactions", params={"import": batch.id}).text

    again = preview(web, fixtures / "ziraat_statement.html", account="Assets:Bank:Ziraat Checking").text
    assert "Everything in this file is already in the ledger." in again

    answer = post(web, f"/imports/{batch.id}/undo")
    assert answer.status_code == 303
    assert "17 transactions deleted" in web.get("/imports").text
    assert count(ledger, Transaction) == before  # the opening balance it added is gone too
    assert "undone" in web.get("/imports").text


def test_categories_can_be_changed_in_the_preview(web, ledger, tmp_path):
    path = tmp_path / "card.csv"
    path.write_text("date;description;amount\n2026-09-01;BAKERY 12;-45,00\n2026-09-02;BOOKSHOP;-80\n", encoding="utf-8")
    page = preview(web, path, account="Liabilities:Credit Card:Bonus", learn="0").text
    assert "Import 2 transactions" in page and "no category" in page
    fields = hidden_fields(page, "/import/confirm")
    fields["cat_2"] = "Expenses:Food:Groceries"  # line 1 is the header
    page = post(web, "/import/confirm", fields).text
    assert "2 transactions added." in page
    with opened(ledger) as s:
        tx = s.get(Transaction, transaction_id(ledger, "BAKERY 12"))
        assert {p.account.path for p in tx.postings} == {"Expenses:Food:Groceries", "Liabilities:Credit Card:Bonus"}
        other = s.get(Transaction, transaction_id(ledger, "BOOKSHOP"))
        assert "Expenses:Uncategorized" in {p.account.path for p in other.postings}


def test_a_line_of_the_preview_can_be_a_transfer(web, ledger, tmp_path):
    day = LAST_MONTH + timedelta(days=6)
    bank, card = tmp_path / "bank.csv", tmp_path / "card.csv"
    bank.write_text(f"date;description;amount\n{day};TO THE SAFE;-900\n{day};CARD PAYMENT;-450\n", encoding="utf-8")
    page = preview(web, bank, account="Assets:Bank:Checking", learn="0").text
    select_ = page[page.index('name="cat_2"') : page.index('name="cat_3"')]
    assert '<optgroup label="Accounts (a transfer)"><option value="Assets:Cash:Wallet" >' in select_
    assert 'value="Assets:Bank:Checking"' not in select_
    page = post(web, "/import/confirm", {**hidden_fields(page, "/import/confirm"), "cat_2": "Assets:Cash:Wallet"}).text
    assert "2 transactions added." in page
    assert legs(ledger, transaction_id(ledger, "TO THE SAFE")) == [("Assets:Bank:Checking", D(-900), "TRY"), ("Assets:Cash:Wallet", D(900), "TRY")]
    # the card's list says what the line without a category was
    card.write_text(f"date;description;amount;counter_account\n{day};THANK YOU;450;Assets:Bank:Checking\n", encoding="utf-8")
    page = preview(web, card, account="Liabilities:Credit Card:Bonus").text
    assert "1 line is the other side of a transaction without a category" in page and "Complete the transfers" in page
    page = post(web, "/import/confirm", hidden_fields(page, "/import/confirm")).text
    assert "Transactions without a category that became transfers" in page and "Nothing new" in page
    assert legs(ledger, transaction_id(ledger, "CARD PAYMENT"))[1] == ("Liabilities:Credit Card:Bonus", D(450), "TRY")
    assert "Everything in this file is already in the ledger." in preview(web, card, account="Liabilities:Credit Card:Bonus").text


def test_a_card_list_with_installments(web, ledger, fixtures):
    with opened(ledger) as s:
        create_account(s, "Liabilities:Credit Card:Sample Card", kind="credit_card")
    page = preview(web, fixtures / "ziraat_card.pdf", account="Liabilities:Credit Card:Sample Card",
                   payments_from="Assets:Bank:Checking").text
    assert "3 installments" in page and "card payment" in page
    page = post(web, "/import/confirm", hidden_fields(page, "/import/confirm")).text
    assert "transactions added." in page and "Installment purchases booked in full with their plans" in page


def test_import_mistakes(web, fixtures):
    answer = post(web, "/import/preview", {"account": "Assets:Bank:Checking"})
    assert answer.status_code == 400 and "Choose a file." in answer.text
    answer = preview(web, fixtures / "ziraat_statement.xlsx")
    assert answer.status_code == 400 and "Choose the account the statement belongs to." in answer.text
    assert not any(imports_view.uploads_dir().iterdir())  # nothing is kept
    answer = post(web, "/import/confirm", {"upload_id": "0123456789abcdef"})
    assert answer.status_code == 400 and "upload it again" in answer.text
    assert post(web, "/import/confirm", {"upload_id": "../x"}).status_code == 400

    page = preview(web, fixtures / "ziraat_statement.xlsx", account="Assets:Bank:Checking").text
    fields = hidden_fields(page, "/import/cancel")
    assert post(web, "/import/cancel", fields).headers["location"] == "/import"
    assert not (imports_view.uploads_dir() / fields["upload_id"]).exists()


def test_old_uploads_are_removed():
    folder = imports_view.uploads_dir() / "0123456789abcdef"
    folder.mkdir()
    (folder / "statement.xlsx").write_bytes(b"x")
    assert imports_view.clean_uploads(time.time()) == 0
    assert imports_view.clean_uploads(time.time() + 2 * 24 * 3600) == 1 and not folder.exists()


def test_uploaded_file_names_are_kept_plain():
    assert imports_view.safe_name("../../etc/passwd") == "passwd"
    assert imports_view.safe_name("C:\\Users\\me\\Ekstre Ağustos.pdf") == "Ekstre Ağustos.pdf"
    assert imports_view.safe_name("..") == imports_view.safe_name("") == "statement"
    assert imports_view.safe_name("a;b|c.csv") == "a_b_c.csv"
    long = imports_view.safe_name("x" * 300 + ".xlsx")
    assert len(long) <= 120 and long.endswith(".xlsx")


# --------------------------------------------------------------------------- statements an assistant read


def statement_line(day: int, description: str, amount: str, balance: str | None = None, **more) -> StatementLine:
    return StatementLine(LAST_MONTH + timedelta(days=day - 1), description, D(amount), D(balance) if balance else None, **more)


def add_draft(ledger: Path, lines, account="Assets:Bank:Checking", **more) -> int:
    with opened(ledger) as s:
        return drafts.save(drafts.prepare(s, drafts.Sent(account, lines, "bank.pdf", **more), ledger, reader="helper 1")).id


def test_a_draft_is_reviewed_and_imported(web, ledger, fixtures):
    assert "Read by your assistant" not in web.get("/import").text and "your assistant read" not in web.get("/").text
    number = add_draft(ledger, [
        statement_line(3, "BOOKSHOP 7", "-120.00", "59880.00", category="Groceries"),
        statement_line(5, "BAKERY", "-45.50", "59834.50"),
    ], opening=D(60000))
    assert "1 statement your assistant read is waiting for you." in web.get("/").text
    page = web.get("/import").text
    assert f'href="/import/drafts/{number}">bank.pdf</a>' in page and "✓ checked" in page
    page = web.get(f"/import/drafts/{number}").text
    assert "The printed balances and totals agree with all 2 amounts." in page and "Read by an assistant (helper 1)" in page
    assert "balance 60,000.00 → 59,834.50" in page and "matches" in page and "The card is paid from" not in page
    assert '<span class="badge ">assistant</span>' in page and "This is a new account" not in page
    # the PDF is looked at and not kept; this one is another
    pdf = {"file": ("x.pdf", (fixtures / "ziraat_card.pdf").read_bytes(), "application/pdf")}
    assert post(web, f"/import/drafts/{number}/check", files=pdf).headers["location"] == f"/import/drafts/{number}"
    page = web.get(f"/import/drafts/{number}").text
    assert "A figure is not in the PDF&#39;s own text, line 1, 2" in page and page.count("check the amount") == 2
    assert not any(imports_view.uploads_dir().iterdir()) and "needs a look" in web.get("/import").text
    assert post(web, f"/import/drafts/{number}/check").status_code == 303 and "Choose a file." in web.get("/import").text
    assert post(web, f"/import/drafts/{number}/check", files={"file": ("x.pdf", b"nothing", "application/pdf")}).status_code == 303
    assert "Cannot read the text of x.pdf" in web.get("/import").text
    fields = hidden_fields(page, f'/import/drafts/{number}" id="confirm-import')
    assert (fields["was_1"], fields["was_2"], fields["learn"]) == ("Expenses:Food:Groceries", "Expenses:Uncategorized", "1")
    page = post(web, f"/import/drafts/{number}", fields).text
    assert "2 transactions added." in page and "Assistant draft" in page and "the ledger&#39;s is the same" in page
    assert legs(ledger, transaction_id(ledger, "BOOKSHOP 7"))[1] == ("Expenses:Food:Groceries", D(120), "TRY")
    assert drafts.waiting(ledger) == [] and "Assistant draft" in web.get("/imports").text
    answer = web.get(f"/import/drafts/{number}")
    assert answer.status_code == 404 and "it was imported or discarded" in answer.text


def test_a_statement_read_again_is_not_imported_unseen(web, ledger):
    first = add_draft(ledger, [statement_line(3, "BOOKSHOP 7", "-120.00")])
    fields = hidden_fields(web.get(f"/import/drafts/{first}").text, f'/import/drafts/{first}" id="confirm-import')
    with opened(ledger) as s:  # the page is open, and the assistant hands the statement in again
        sent = drafts.Sent("Assets:Bank:Checking", [statement_line(3, "BOOKSHOP 7", "-1200.00")], "bank.pdf")
        second = drafts.save(drafts.prepare(s, sent, ledger), replaces=first).id
    answer = post(web, f"/import/drafts/{first}", fields)
    assert answer.status_code == 404 and "your assistant has read the statement again" in answer.text
    assert [d.id for d in drafts.waiting(ledger)] == [second] and "BOOKSHOP 7" not in web.get("/transactions").text
    assert f'href="/import/drafts/{second}">bank.pdf</a>' in web.get("/import").text


def test_a_draft_that_does_not_add_up(web, ledger):
    with opened(ledger) as s:
        sent = drafts.Sent("Checking", [statement_line(3, "BOOKSHOP", "-120", "59880"), statement_line(5, "BAKERY", "-45", "59800")], "b.pdf")
        number = drafts.save(drafts.prepare(s, sent, ledger, mismatch=True)).id
    assert "does not add up" in web.get("/import").text
    page = web.get(f"/import/drafts/{number}").text
    assert "Line 2: from 59,880.00 the amounts lead to 59,835.00, but 59,800.00 is printed." in page and "off by 35.00" in page
    config.save_setting("display", "language", "tr")
    page = web.get(f"/import/drafts/{number}").text
    assert "Satır 2: 59,880.00 üzerinden tutarlar 59,835.00 ediyor" in page and "asistan okudu, " in page
    assert "tutmuyor" in web.get("/import").text and "Asistanınızın okuduğu 1 ekstre" in web.get("/").text
    config.save_setting("display", "language", "en")
    assert post(web, f"/import/drafts/{number}/discard").headers["location"] == "/import"
    page = web.get("/import").text
    assert "The draft of b.pdf was discarded." in page and "does not add up" not in page


def test_the_draft_of_a_card_and_a_new_account(web, ledger):
    with opened(ledger) as s:
        create_account(s, "Liabilities:Credit Card:New", kind="credit_card")
    lines = [
        statement_line(4, "FRIDGE 1/3", "-300", installment=1, installment_count=3),
        statement_line(9, "THANK YOU", "250", kind="payment"),
    ]
    number = add_draft(ledger, lines, "New", opening=D(250), closing=D(300))
    page = web.get(f"/import/drafts/{number}").text
    assert "debt 250.00 → 300.00" in page and "off by" in page and "This is a new account" in page
    query = {"opening": "1", "payments_from": "Assets:Bank:Checking", "learn": "0"}
    page = web.get(f"/import/drafts/{number}", params=query).text
    assert "matches" in page and "An opening balance of 250.00" in page and "card payment" in page and "3 installments" in page
    fields = hidden_fields(page, f'/import/drafts/{number}" id="confirm-import')
    assert {k: fields[k] for k in query} == query
    page = post(web, f"/import/drafts/{number}", fields).text
    assert "the debt on the card&#39;s statement" in page and "Opening balance on" in page
    # an account that is gone: the draft can only be discarded
    number = add_draft(ledger, [statement_line(4, "X", "-1")], "Wallet")
    with opened(ledger) as s:
        find_account(s, "Wallet").path = "Assets:Cash:Purse"
    page = web.get(f"/import/drafts/{number}").text
    assert "Nothing can be imported until these are fixed:" in page and "No account matches" in page
    assert f'action="/import/drafts/{number}/discard"' in page and 'form="confirm-import"' not in page


def test_how_each_row_was_categorized():
    _ = translator("en")
    row = lambda how, duplicate=False: SimpleNamespace(how=how, duplicate=duplicate)
    assert imports_view.how_label(row("uncategorized"), _) == ("no category", "warning")
    assert imports_view.how_label(row("rule #4"), _) == ("rule #4", "")
    assert imports_view.how_label(row("model 0.93"), _) == ("learned, 93%", "")
    assert imports_view.how_label(row("uncategorized; 3 installments"), _) == ("no category · 3 installments", "warning")
    assert imports_view.how_label(row("installment 2/6 of #12", True), _)[0] == "counted with its purchase"
    assert imports_view.how_label(row("transfer #31", True), _)[0] == "already in as #31"
    assert imports_view.how_label(row("rule #4", True), _)[0] == "already in"
    assert imports_view.how_label(row("loan Car #3"), _)[0] == "loan installment"
    assert imports_view.how_label(row("card payment"), _)[0] == "card payment"
    assert imports_view.how_label(row("suggested; 6 installments"), _) == ("assistant · 6 installments", "")
    assert imports_view.how_label(row("same day and amount as #8", True), _) == ("already in as #8", "accent")
    assert imports_view.how_label(row("chosen"), _)[0] == "chosen by you"
    config.save_setting("display", "language", "tr")
    assert imports_view.how_label(row("model 0.93"), translator("tr"))[0] == "öğrenilmiş, %93"


# --------------------------------------------------------------------------- categories


def test_numbers_of_months_are_whole_numbers(web, ledger):
    """Anything else showed Python's own message ("invalid literal for int()")."""
    said = "The number of installments must be a whole number, "
    purchase = {"kind": "expense", "amount": "900", "category": "Expenses:Food:Groceries", "account": "Liabilities:Credit Card:Bonus"}
    answer = post(web, "/transactions/new", {**purchase, "installments": "three"})
    assert answer.status_code == 400 and said in answer.text
    assert post(web, "/transactions/new", {**purchase, "installments": " 3 "}).status_code == 303
    offer = {"calc": "offer", "amount": "10000", "installment": "1000", "count": "12"}
    for changes, message in (
        ({"count": ""}, said + "1 or more"), ({"count": "0"}, said + "1 or more"), ({"count": "a year"}, said + "1 or more"),
        ({"first_in": "-1"}, "The number of months until the first installment must be a whole number, 0 or more"),
    ):
        page = web.get("/debts/calculators", params={**offer, **changes}).text
        assert message in page and "literal" not in page, changes


def test_a_suggestion_that_is_an_own_account_is_what_the_list_shows(web, ledger):
    """A rule can say that a line is a transfer. The list offers categories only, and showed the first of them chosen."""
    with opened(ledger) as s:
        create_account(s, "Assets:Bank:Savings", kind="time_deposit")
        add_rule(s, "KIOSK", "Assets:Bank:Savings")
    number = transaction_id(ledger, "KIOSK 99")
    page = web.get("/categorize").text
    assert "1 transaction without a category" in page and "<span class=\"badge accent\">rule</span>" in page
    forms = FormReader(page).forms
    assert forms[f"/categorize/{number}"]["account"] == "Assets:Bank:Savings" == forms["/categorize/rule"]["account"]
    assert post(web, f"/categorize/{number}", forms[f"/categorize/{number}"]).status_code == 303
    assert legs(ledger, number) == [("Assets:Bank:Savings", D(300), "TRY"), ("Assets:Cash:Wallet", D(-300), "TRY")]


def test_a_line_that_is_the_other_side_of_a_transfer(web, ledger):
    """Two lines of one movement become one; a movement that is in the ledger already is not booked again."""
    from financeproject.ledger.transactions import record_transfer

    with opened(ledger) as s:
        record_expense(s, D(700), "Expenses:Uncategorized", "Checking", LAST_MONTH + timedelta(days=6), "CARD PAYMENT")
        record_income(s, D(700), "Income:Uncategorized", "Bonus", LAST_MONTH + timedelta(days=5), "THANK YOU")
        record_expense(s, D(900), "Expenses:Uncategorized", "Checking", LAST_MONTH + timedelta(days=9), "TO THE WALLET")
    bank, card, other = (transaction_id(ledger, text) for text in ("CARD PAYMENT", "THANK YOU", "TO THE WALLET"))
    headers = {"HX-Request": "true", "X-CSRF-Token": CSRF}
    page = web.get("/categorize").text
    row = page[page.index(f'id="line-{bank}"') :]
    row = row[: row.index("</select>")]
    assert '<optgroup label="Accounts (a transfer)">' in row
    assert 'value="Liabilities:Credit Card:Bonus"' in row and 'value="Assets:Bank:Checking"' not in row  # not to itself
    answer = web.post(f"/categorize/{bank}", data={"account": "Liabilities:Credit Card:Bonus"}, headers=headers)
    assert "joined with its line from the other account" in answer.text
    assert f'<tr id="line-{card}" hx-swap-oob="delete"></tr>' in answer.text  # its line leaves the page
    assert legs(ledger, bank) == [("Assets:Bank:Checking", D(-700), "TRY"), ("Liabilities:Credit Card:Bonus", D(700), "TRY")]
    with opened(ledger) as s:
        assert s.get(Transaction, card) is None
        booked = record_transfer(s, D(900), "Checking", "Wallet", LAST_MONTH + timedelta(days=9)).id
        # both entered by hand are two movements; the line of a statement is the one entered by hand
        s.add(ImportBatch(file_name="x", source="test", account=find_account(s, "Checking"), added=1, links=[ImportLink(transaction_id=other)]))
    assert f'<a href="/transactions/{booked}">#{booked}</a>' in web.get("/categorize").text
    answer = web.post(f"/categorize/{other}", data={"account": "Assets:Cash:Wallet"}, headers=headers)
    assert answer.status_code == 400 and answer.text.startswith(f"Transaction #{booked} already holds the transfer of #{other}")
    assert "<html" not in answer.text  # app.js puts the sentence under the button
    assert "That did not work" in post(web, f"/categorize/{other}", {"account": "Assets:Cash:Wallet"}).text  # without scripts, a page
    answer = post(web, "/categorize/rule", {"pattern": "to the wallet", "account": "Assets:Cash:Wallet"})
    assert answer.status_code == 303
    assert "1 line was left: the ledger already has its transfer, from the other account." in web.get("/categorize").text


def test_categorize_one_at_a_time_and_with_a_rule(web, ledger):
    with opened(ledger) as s:
        for day, text in [(5, "KIOSK 17"), (6, "BOOKSHOP 3"), (7, "BOOKSHOP 4")]:
            record_expense(s, D(10), "Expenses:Uncategorized", "Wallet", LAST_MONTH + timedelta(days=day), text)
        create_account(s, "Expenses:Books")
    page = web.get("/categorize").text
    assert "4 transactions without a category." in page and "KIOSK 99" in page
    number = transaction_id(ledger, "KIOSK 99")
    answer = web.post(f"/categorize/{number}", data={"account": "Expenses:Food:Groceries"},
                      headers={"HX-Request": "true", "X-CSRF-Token": CSRF})
    assert answer.status_code == 200 and '<tr class="done">' in answer.text and "Food:Groceries" in answer.text
    answer = post(web, "/categorize/rule", {"pattern": "bookshop", "account": "Expenses:Books"})
    assert answer.status_code == 303
    page = web.get("/categorize").text
    assert "Rule #1 added; 2 transactions categorized by the rules." in page
    assert "1 transaction without a category." in page
    number = transaction_id(ledger, "KIOSK 17")
    assert post(web, f"/categorize/{number}", {"account": "Expenses:Food:Groceries"}).headers["location"] == "/categorize"
    assert "Every transaction has a category." in web.get("/categorize").text
    assert post(web, "/categorize/rule", {"pattern": "", "account": "Expenses:Books"}).status_code == 400
    assert post(web, "/categorize/accept").status_code == 303
    assert "0 transactions categorized." in web.get("/categorize").text
    with opened(ledger) as s:
        assert {c.action for c in s.scalars(select(Change))} == {"recategorize"}


def test_a_refund_goes_back_to_its_expense_category(web, ledger):
    with opened(ledger) as s:
        create_account(s, "Expenses:Clothing")
        refund = record_income(s, D(250), "Income:Uncategorized", "Bonus", LAST_MONTH + timedelta(days=9), "REFUND SHOE SHOP")
        number = refund.id
    page = web.get("/categorize").text
    row = page[page.index(f'action="/categorize/{number}"') :]
    row = row[: row.index("</select>")]
    assert row.index('label="Income"') < row.index('label="Expenses"')  # income first for money in
    assert 'value="Expenses:Clothing"' in row  # but the expense categories are there too
    assert post(web, f"/categorize/{number}", {"account": "Expenses:Clothing"}).status_code == 303
    with opened(ledger) as s:
        legs = {p.account.path: p.amount for p in s.get(Transaction, number).postings}
        assert legs == {"Expenses:Clothing": D(-250), "Liabilities:Credit Card:Bonus": D(250)}


# --------------------------------------------------------------------------- accounts


def test_add_and_close_accounts(web, ledger):
    answer = post(web, "/accounts", {"kind": "time_deposit", "name": "Savings", "institution": "Bank B",
                                     "opening": "15.000,00", "opening_date": TODAY.isoformat()})
    assert answer.status_code == 303
    page = web.get("/accounts").text
    assert "Account added: Assets:Bank:Savings" in page and "15,000.00" in page and "Time deposit" in page
    assert post(web, "/accounts", {"kind": "expense", "name": "Food:Coffee"}).status_code == 303
    answer = post(web, "/accounts", {"kind": "checking", "name": ""})
    assert answer.status_code == 400 and "The name is missing." in answer.text
    answer = post(web, "/accounts", {"kind": "checking", "name": "Savings2", "opening": "abc"})
    assert answer.status_code == 400 and "Cannot read the opening balance" in answer.text

    with opened(ledger) as s:
        savings = find_account(s, "Savings").id
        empty = create_account(s, "Assets:Cash:Old Wallet", kind="cash").id
    answer = post(web, f"/accounts/{savings}/close", {"date": TODAY.isoformat()})
    assert answer.status_code == 400  # it still holds money
    answer = post(web, f"/accounts/{empty}/close", {"date": TODAY.isoformat()})
    assert answer.status_code == 303
    page = web.get(f"/accounts/{empty}").text
    assert "Closed: Assets:Cash:Old Wallet" in page and "Close the account" not in page


# --------------------------------------------------------------------------- settings


def test_language_theme_and_number_format(web):
    answer = post(web, "/settings/display", {"language": "tr", "theme": "dark", "number_format": "1.234,56"})
    assert answer.status_code == 303
    page = web.get("/").text
    assert '<html lang="tr" data-theme="dark" data-number-format="1.234,56">' in page
    assert translator("tr")("Net worth") in page and "58.950" in page
    post(web, "/settings/display", {"language": "xx", "theme": "neon", "number_format": "1 234,56"})
    assert (config.language(), config.theme(), config.number_format()) == ("tr", "dark", "1.234,56")
    post(web, "/settings/display", {"language": "en", "theme": "auto", "number_format": "1,234.56"})
    assert '<html lang="en" data-theme="auto"' in web.get("/").text


def test_backups(web):
    assert post(web, "/settings/backup").status_code == 303
    page = web.get("/settings").text
    name = re.search(r'href="/settings/backups/([^"]+)"', page).group(1)
    assert "Backup made: " in page
    download = web.get(f"/settings/backups/{name}")
    assert download.status_code == 200 and download.content.startswith(b"SQLite format 3")
    assert web.get("/settings/backups/nothing.sqlite").status_code == 404
    assert web.get("/settings/backups/..%2Fledger.sqlite").status_code == 404


def test_the_evds_key_is_kept_but_not_shown(web):
    post(web, "/settings/evds", {"key": "secret-key-123"})
    assert config.evds_api_key() == "secret-key-123"
    page = web.get("/settings").text
    assert "EVDS key saved." in page and "secret-key-123" not in page and "Remove the key" in page
    post(web, "/settings/evds", {"key": ""})
    assert config.evds_api_key() is None


def test_switching_to_the_demo_and_back(web, ledger):
    demo = config.demo_db_path()
    assert post(web, "/settings/ledger", {"which": "demo"}).status_code == 400  # not built yet
    create_ledger(demo)
    assert post(web, "/settings/ledger", {"which": "demo"}).status_code == 303
    page = web.get("/").text
    assert 'class="badge demo"' in page and "You are looking at the demo household now." in page
    post(web, "/settings/ledger", {"which": "own"})
    assert 'class="badge demo"' not in web.get("/").text


def test_updating_prices_in_the_background(web, monkeypatch):
    import financeproject.prices.http as http_module
    import financeproject.prices.update as update_module

    def update_all(session, client, start, end, *, api_key=None, today=None, progress=None, **kwargs):
        progress("TCMB exchange rates")
        return SimpleNamespace(added=3, updated=1, messages=["TCMB: 3 days"], warnings=[])

    monkeypatch.setattr(update_module, "update_all", update_all)
    monkeypatch.setattr(http_module, "make_client", lambda *a, **k: contextlib.nullcontext(object()))
    assert post(web, "/settings/prices").status_code == 303
    job = wait_for_job(web)
    assert job.status == "done" and "3 new, 1 updated records." in job.result
    state = web.get("/jobs/current")
    assert "hx-trigger" not in state.text and "TCMB: 3 days" in state.text
    assert "hx-refresh" not in state.headers  # only the page that was waiting reloads
    assert web.get("/jobs/current", headers={"HX-Request": "true"}).headers["hx-refresh"] == "true"


def test_building_the_demo_from_the_interface():
    web = make_client(config.default_db_path())
    assert "Build it with real prices" in web.get("/welcome").text
    assert post(web, "/settings/demo", {"prices": "offline"}).status_code == 303
    job = wait_for_job(web, 120)
    assert job.status == "done", job.error
    assert config.demo_db_path().exists()
    page = web.get("/").text
    assert 'class="badge demo"' in page and "Net worth" in page


def test_tasks_run_one_at_a_time_and_report_failures():
    jobs = Jobs()
    gate = threading.Event()
    first = jobs.start("first", lambda progress: gate.wait(5) and "ok")
    with pytest.raises(FinanceError, match="Another task is running: first"):
        jobs.start("second", lambda progress: "never")
    gate.set()
    deadline = time.monotonic() + 5
    while first.running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert first.status == "done" and first.result == "ok"

    def broken(progress):
        progress("step 1")
        raise ValueError("no network")

    failed = jobs.start("third", broken)
    while failed.running and time.monotonic() < deadline + 5:
        time.sleep(0.01)
    assert (failed.status, failed.error, failed.last) == ("failed", "no network", "step 1")


def test_the_shortcut_from_settings(web, monkeypatch):
    made = [Path("/somewhere/financeproject.desktop")]
    monkeypatch.setattr(shortcut, "create_shortcut", lambda db=None, platform=None: made)
    assert post(web, "/settings/shortcut").status_code == 303
    assert "Shortcut created: " in web.get("/settings").text


def test_settings_tell_how_to_connect_an_assistant(web, monkeypatch, tmp_path):
    from financeproject.assistant import connect

    monkeypatch.setattr(connect, "installed", lambda: True)
    page = unescape(web.get("/settings").text)
    # the ledger of the interface is the default one, which needs no path
    assert connect.claude_code() in page and connect.settings() in page and "--db" not in page
    assert "First install the package" not in page and "demo household, which is in use now" not in page
    # another ledger has one; the demo is named as such; the package may be missing
    own = web.app.state.ledger.path
    monkeypatch.setattr(config, "default_db_path", lambda: tmp_path / "other.sqlite")
    monkeypatch.setattr(web.app.state, "demo_path", own)
    monkeypatch.setattr(connect, "installed", lambda: False)
    page = unescape(web.get("/settings").text)
    assert connect.claude_code(own.resolve()) in page and "--db" in page and connect.install_command() in page
    assert "demo household, which is in use now" in page


def test_stopping_the_interface(web):
    web.app.state.server = SimpleNamespace(should_exit=False)
    answer = post(web, "/quit")
    assert answer.status_code == 200 and "The interface has stopped" in answer.text
    assert web.app.state.server.should_exit


# --------------------------------------------------------------------------- shortcut and server


def test_desktop_shortcut_on_linux(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(shortcut, "_desktop_dir", lambda home: desktop)
    cmd = shortcut.command(tmp_path / "my ledger.sqlite", python="/usr/bin/python3")
    made = shortcut.create_linux(cmd, home=tmp_path)
    assert made == [tmp_path / "share" / "applications" / "financeproject.desktop", desktop / "financeproject.desktop"]
    entry = made[0].read_text(encoding="utf-8")
    assert f'Exec=/usr/bin/python3 -m financeproject --db "{tmp_path / "my ledger.sqlite"}" ui' in entry
    assert "Terminal=false" in entry and Path(entry.split("Icon=")[1].splitlines()[0]).is_file()
    assert stat.S_IMODE(made[0].stat().st_mode) == 0o755
    assert shortcut.command(None, python="py") == ["py", "-m", "financeproject", "ui"]


def test_shortcut_arguments_are_quoted():
    assert shortcut._exec_arg("/usr/bin/python3") == "/usr/bin/python3"
    assert shortcut._exec_arg('/a b/"c"$d') == '"/a b/\\"c\\"\\$d"'
    entry = shortcut.desktop_entry(["/x/python", "-m", "financeproject", "--db", "/y/100%.sqlite", "ui"], Path("/i.svg"))
    assert "Exec=/x/python -m financeproject --db /y/100%%.sqlite ui" in entry


def test_the_desktop_folder(tmp_path, monkeypatch):
    def no_tool(*args, **kwargs):
        raise OSError("xdg-user-dir not found")

    monkeypatch.setattr(shortcut.subprocess, "run", no_tool)
    assert shortcut._desktop_dir(tmp_path) is None  # no Desktop folder
    (tmp_path / "Desktop").mkdir()
    assert shortcut._desktop_dir(tmp_path) == tmp_path / "Desktop"
    monkeypatch.setattr(shortcut.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=f"{tmp_path}\n"))
    assert shortcut._desktop_dir(tmp_path) is None  # some systems answer the home folder itself


def test_the_server_state_file():
    running = server.Running(8765, "tok", os.getpid(), "/x.sqlite")
    server.write_state(running)
    assert server.read_state() == running and running.login_url == "http://127.0.0.1:8765/login?token=tok"
    if os.name == "posix":
        assert stat.S_IMODE(server.state_file().stat().st_mode) == 0o600
    server.clear_state(pid=os.getpid() + 1)  # another server's
    assert server.read_state() == running
    server.clear_state(pid=os.getpid())
    assert server.read_state() is None
    server.state_file().write_text("not json", encoding="utf-8")
    assert server.read_state() is None


def test_a_port_in_use_is_not_offered():
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        if os.name == "posix":
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as servers do
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert server.free_port(port) != port
    assert server.free_port(port) == port


def test_stop_asks_the_server_to_quit_and_waits(monkeypatch):
    running = server.Running(8765, "tok", 1, "/x.sqlite")
    server.write_state(running)
    answers = iter([True, True, True, False])
    monkeypatch.setattr(server, "alive", lambda r, timeout=1.0: next(answers))
    sent = []
    monkeypatch.setattr(server.httpx, "post", lambda url, **kw: sent.append((url, kw["headers"], kw["cookies"])))
    assert server.stop() is True
    url, headers, cookies = sent[0]
    assert url == "http://127.0.0.1:8765/quit" and headers["X-CSRF-Token"] == security.csrf_for("tok")
    assert headers["Origin"] == "http://127.0.0.1:8765" and cookies == {"fp_session_8765": "tok"}
    assert next(answers, "used up") == "used up"  # it waited until the server stopped answering


def test_serve_starts_the_server_once(monkeypatch, ledger):
    import uvicorn

    seen = {}

    class FakeServer:
        def __init__(self, config):
            seen["config"] = config
            self.started, self.should_exit = True, False

        def run(self):
            seen["state"] = server.read_state()

    opened_urls = []
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(server, "free_port", lambda preferred: 54321)
    monkeypatch.setattr(server.webbrowser, "open", opened_urls.append)
    lines: list[str] = []
    server.serve(ledger, open_browser=False, echo=lines.append)
    assert (seen["config"].host, seen["config"].port) == ("127.0.0.1", 54321)
    assert seen["state"].port == 54321 and seen["state"].ledger == str(ledger)
    assert server.read_state() is None  # cleared when the server stopped
    assert "http://127.0.0.1:54321" in lines[0] and "/login?token=" in lines[1] and not opened_urls

    already = server.Running(1234, "tok", 1, str(ledger))
    server.write_state(already)
    monkeypatch.setattr(server, "alive", lambda running, timeout=1.0: True)
    seen.clear()
    server.serve(ledger, open_browser=True, echo=lines.append)
    assert "already running" in lines[-1] and opened_urls == [already.login_url] and not seen


def test_ui_command(monkeypatch, tmp_path):
    runner = CliRunner()
    monkeypatch.setattr(server, "alive", lambda running, timeout=1.0: False)
    result = runner.invoke(cli_app, ["-d", str(tmp_path / "l.sqlite"), "ui", "--stop"])
    assert result.exit_code == 0 and "The interface was not running." in result.output
    made = []
    monkeypatch.setattr(shortcut, "create_shortcut", lambda db=None, platform=None: made.append(db) or [tmp_path / "x.desktop"])
    result = runner.invoke(cli_app, ["-d", str(tmp_path / "l.sqlite"), "ui", "--shortcut"])
    assert result.exit_code == 0 and "Shortcut:" in result.output and made == [tmp_path / "l.sqlite"]
    started = []
    monkeypatch.setattr(server, "serve", lambda db, **kwargs: started.append((db, kwargs["port"], kwargs["open_browser"])))
    result = runner.invoke(cli_app, ["-d", str(tmp_path / "l.sqlite"), "ui", "--no-browser", "--port", "9000"])
    assert result.exit_code == 0 and started == [(tmp_path / "l.sqlite", 9000, False)]


# --------------------------------------------------------------------------- 04b: reports, debts, investments, rules


@pytest.fixture(scope="session")
def demo_file(tmp_path_factory) -> Path:
    """The made-up demo household with made-up prices, built once; tests use copies of it."""
    from financeproject.demo import create_demo_ledger

    path = tmp_path_factory.mktemp("demo") / "demo.sqlite"
    create_demo_ledger(path, add_months(month_start(TODAY), -12), TODAY, synthetic=True)
    return path


@pytest.fixture
def demo_web(demo_file) -> TestClient:
    import shutil

    path = config.data_dir() / "demo-copy.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(demo_file, path)
    return make_client(path)


REPORT_PAGES = [
    "/reports/summary", "/reports/summary?kind=month", "/reports/summary?kind=month&date=" + TODAY.isoformat(),
    "/reports/balance-sheet", "/reports/income", "/reports/income?real=1&depth=1&months=3", "/reports/cash-flow",
    "/reports/cash-flow?real=1", "/reports/sankey", "/reports/change", "/reports/change?unit=usd", "/reports/change?unit=real",
    "/reports/ratios", "/reports/inflation", "/reports/recurring", "/reports/recurring?all=1", "/reports/forecast",
    "/reports/forecast?days=30&buffer=100000", "/reports/forecast?days=366&inflation=45&date=" + (TODAY - timedelta(days=40)).isoformat(),
    "/reports/forecast/backtest", "/reports/forecast/backtest?days=30&step=30", "/reports/anomalies",
    "/reports/anomalies?days=365&sensitivity=high", "/debts", "/debts/loans/new", "/debts/installments",
    "/debts/payoff", "/debts/calculators", "/investments", "/investments/risk?window=60", "/investments/concentration",
    "/investments/frontier", "/investments/frontier?frequency=daily&covariance=sample&risk_free=40",
    "/investments/backtest", "/investments/backtest?window=20&step=2", "/rules",
    "/investments/frontier?unit=usd&cap=60&expected=bayes_stein", "/investments/frontier?unit=gold&expected=black_litterman",
    "/investments/backtest?window=20&step=2&cap=60&cost=0.5&expected=bayes_stein",
]


@pytest.mark.parametrize("language", ["en", "tr"])
def test_every_report_page_renders(demo_web, language):
    config.save_setting("display", "language", language)
    assert demo_web.get("/reports", follow_redirects=False).headers["location"] == "/reports/summary"
    loan = demo_web.get("/debts").text
    loans = sorted(set(re.findall(r'href="/debts/loans/(\d+)"', loan)))
    assert loans, "the demo has a loan"
    for page in [*REPORT_PAGES, *(f"/debts/loans/{n}" for n in loans)]:
        answer = demo_web.get(page)
        assert answer.status_code == 200, (page, answer.text[:300])
        assert f'<html lang="{language}"' in answer.text, page
    if language == "tr":
        assert "Acil durum fonu" in demo_web.get("/reports/ratios").text


def test_reports_on_a_small_ledger(web):
    page = web.get("/reports/balance-sheet").text
    assert "58,950" in page and "Bank:Checking" in page and "Credit Card:Bonus" in page and "1,250.40" in page
    assert "Liquid net assets" in page
    page = web.get("/reports/income", params={"start": LAST_MONTH.strftime("%Y-%m"), "end": LAST_MONTH.strftime("%Y-%m")}).text
    chart = json.loads(re.search(r'<script type="application/json" id="income-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert chart["categories"] == [LAST_MONTH.strftime("%Y-%m")]
    assert [s["values"] for s in chart["series"]] == [[40000.0], [1550.4]]
    assert "Food" in page and "40,000" in page and "+38,450" in page  # net saving
    page = web.get("/reports/sankey", params={"month": LAST_MONTH.strftime("%Y-%m")}).text
    data = json.loads(re.search(r'<script type="application/json" id="sankey-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert [n["label"] for n in data["left"]] == ["Salary"] and data["budget"]["value"] == 40000.0
    assert {n["label"]: n["role"] for n in data["right"]}["Saved"] == "savings"
    page = web.get("/reports/change", params={"month": LAST_MONTH.strftime("%Y-%m")}).text
    assert "+40,000" in page and "Net saving" in page
    assert web.get("/reports/income", params={"start": "2026-09", "end": "2026-03"}).status_code == 400
    assert web.get("/reports/change", params={"unit": "euro"}).status_code == 400
    assert web.get("/reports/income", params={"start": "not a month"}).status_code == 400


def test_add_pay_and_delete_a_loan(web, ledger):
    first_due = add_months(month_start(TODAY), 1) + timedelta(days=14)
    answer = post(web, "/debts/loans/new", {
        "name": "Car loan", "new_account": "Liabilities:Loans:Car", "kind": "vehicle_loan", "principal": "120000",
        "count": "24", "first_due": first_due.isoformat(), "terms": "rate", "rate": "2.99", "method": "annuity",
        "start": "new", "paid_into": "Assets:Bank:Checking", "reference": "99-1",
        "disbursed": (TODAY - timedelta(days=20)).isoformat(),  # else it is a month before the first installment: after today in the first half of a month
    })
    assert answer.status_code == 303, answer.text[:500]
    page = web.get(answer.headers["location"]).text
    assert "Loan added: Car loan" in page and "Payment plan" in page and "Annual cost rate" in page and ">24<" in page
    number = int(answer.headers["location"].rsplit("/", 1)[1])
    with opened(ledger) as s:
        assert account_balance(s, find_account(s, "Liabilities:Loans:Car"), TODAY) == {"TRY": D(-120000)}
    answer = post(web, f"/debts/loans/{number}/pay", {"from": "Assets:Bank:Checking", "date": TODAY.isoformat()})
    assert answer.status_code == 303
    page = web.get(f"/debts/loans/{number}").text
    assert "Payment #" in page and "interest and taxes" in page and "paid" in page
    assert "Car loan" in web.get("/debts").text
    answer = post(web, f"/debts/loans/{number}/delete")
    assert answer.headers["location"] == "/debts" and list(config.backup_dir().glob("*.sqlite"))
    assert "The terms of Car loan were deleted" in web.get("/debts").text
    page = web.get("/debts").text
    assert "Car loan" not in page and "Loans:Car" in page  # the terms are gone, the account and its debt stay
    with opened(ledger) as s:
        assert find_account(s, "Liabilities:Loans:Car") is not None


def test_a_loan_from_its_installment_and_form_mistakes(web):
    first_due = add_months(month_start(TODAY), 1)
    base = {"name": "Old loan", "principal": "100000", "count": "24", "first_due": first_due.isoformat(), "start": "ledger"}
    answer = post(web, "/debts/loans/new", {**base, "terms": "rate", "rate": "3"})
    assert answer.status_code == 400 and "Choose the loan&#39;s account" in answer.text and 'value="Old loan"' in answer.text
    answer = post(web, "/debts/loans/new", {**base, "new_account": "Loans:Old", "terms": "rate", "rate": "3"})
    assert answer.status_code == 400 and "full path" in answer.text
    answer = post(web, "/debts/loans/new", {**base, "new_account": "Liabilities:Loans:Old", "terms": "installment",
                                            "installment": "6924.20", "method": "equal-principal"})
    assert answer.status_code == 400 and "equal installments only" in answer.text
    answer = post(web, "/debts/loans/new", {**base, "new_account": "Liabilities:Loans:Old", "terms": "installment", "installment": "6924.20"})
    assert answer.status_code == 303
    page = web.get(answer.headers["location"]).text
    assert "3.490%" in page and "4.537%" in page  # the rate worked out from the installment, without and with the taxes


def test_ratios_say_which_months_they_cover(web):
    page = web.get("/reports/ratios").text  # the ledger of the tests has one month of income and expenses
    first, last = LAST_MONTH, month_start(TODAY) - timedelta(days=1)
    assert f"Income and expenses {first} – {last} (1 month); balances on {TODAY}." in page
    assert "The ledger has no more whole months." in page
    assert "The ledger has no more" not in web.get("/reports/ratios", params={"months": "1"}).text
    young = web.get("/reports/ratios", params={"date": (LAST_MONTH + timedelta(days=5)).isoformat()}).text
    assert "(0.2 months)" in young and "<td>Monthly expenses (incl. principal)</td><td class=\"num\">—</td>" in young


def test_paying_off_and_the_calculators(web, ledger):
    post(web, "/debts/loans/new", {
        "name": "Car loan", "new_account": "Liabilities:Loans:Car", "kind": "vehicle_loan", "principal": "50000",
        "count": "12", "first_due": (add_months(month_start(TODAY), 1)).isoformat(), "terms": "rate", "rate": "3",
        "start": "new", "paid_into": "Assets:Bank:Checking",
    })
    page = web.get("/debts/payoff").text
    assert "Give a monthly budget" in page and 'name="rate:Liabilities:Credit Card:Bonus"' in page
    page = web.get("/debts/payoff", params={"budget": "9000", "rate:Liabilities:Credit Card:Bonus": "4.25",
                                            "min:Liabilities:Credit Card:Bonus": "500"}).text
    assert "Avalanche: highest rate first" in page and "Snowball: smallest debt first" in page and "months" in page
    answer = web.get("/debts/payoff", params={"budget": "100"})
    assert answer.status_code == 400 and "does not cover the least payments" in answer.text
    # İş Bankası's worked example of the annual cost rate: 13.75 %
    page = web.get("/debts/calculators", params={"calc": "offer", "amount": "10000", "count": "12", "mode": "installment",
                                                 "installment": "888.49", "last": "888.47", "fees": "50", "first_in": "1"}).text
    assert "13.75%" in page
    page = web.get("/debts/calculators", params={"calc": "cash", "cash": "34000", "installment": "6000", "count": "6",
                                                 "first_in": "1", "rate": "2.5"}).text
    assert "The installments are cheaper" in page and "33,048.75" in page
    assert web.get("/debts/calculators", params={"calc": "offer", "amount": "1000", "count": "0"}).status_code == 400


def test_card_installments_page(web, ledger):
    from financeproject.ledger.installments import record_installment_purchase

    with opened(ledger) as s:
        record_installment_purchase(s, D(9000), "Groceries", "Bonus", LAST_MONTH + timedelta(days=3), "Fridge", 3)
    page = web.get("/debts/installments").text
    assert "Fridge" in page and "3,000.00" in page and "Due in the coming months" in page


def test_rules_from_the_interface(web, ledger):
    assert "No rules yet" in web.get("/rules").text
    answer = post(web, "/rules", {"pattern": "kiosk", "account": "Expenses:Food:Groceries", "priority": "5"})
    assert answer.status_code == 303
    page = web.get("/rules").text
    assert "Rule #1: &#39;kiosk&#39; → Expenses:Food:Groceries" in page and "<code>kiosk</code>" in page
    assert post(web, "/rules/apply").headers["location"] == "/rules"
    assert "1 transaction categorized by the rules." in web.get("/rules").text
    with opened(ledger) as s:
        tx = s.get(Transaction, transaction_id(ledger, "KIOSK 99"))
        assert "Expenses:Food:Groceries" in {p.account.path for p in tx.postings}
    assert post(web, "/rules", {"pattern": "(unclosed", "account": "Expenses:Food:Groceries", "regex": "1"}).status_code == 400
    assert post(web, "/rules", {"pattern": "x", "account": "Expenses:Food:Groceries", "priority": "high"}).status_code == 400
    assert post(web, "/rules/1/delete").status_code == 303
    assert "Rule #1 deleted." in web.get("/rules").text and "No rules yet" in web.get("/rules").text
    assert 'href="/rules"' in web.get("/categorize").text  # the review links to the rules


def test_investments_with_and_without_investment_accounts(web, demo_web):
    page = web.get("/investments").text
    assert "No investment accounts" in page
    page = demo_web.get("/investments").text
    assert "Time-weighted" in page and "Money-weighted a year" in page and "Real TRY" in page
    page = demo_web.get("/investments", params={"account": ["Assets:Investments"]}).text
    assert "Investments:Demo Fund" in page and "Gold:Gram Gold" not in page.split("<tbody>", 1)[1]
    page = demo_web.get("/investments/risk").text
    assert "Volatility a year" in page and "Expected shortfall" in page
    page = demo_web.get("/investments/concentration", params={"threshold": "10"}).text
    assert "Herfindahl–Hirschman" in page and "in one" in page and "Deposit insurance" in page


def test_correlation_matrix_and_inflation_source():
    from financeproject.reports.debt import Inflation
    from financeproject.web.views.debts import inflation_source
    from financeproject.web.views.investments import correlation_matrix

    rows = correlation_matrix({("A", "B"): 0.5, ("A", "C"): None, ("B", "C"): -0.25})
    assert [name for name, _ in rows] == ["A", "B", "C"]
    assert rows[0][1] == [1.0, 0.5, None] and rows[2][1] == [None, -0.25, 1.0]
    tr = translator("tr")
    cpi = Inflation(0.297, "CPI, 12 months to 2026-09", date(2026, 9, 1))
    assert inflation_source(cpi, tr) == "TÜFE, 2026-09 itibarıyla son 12 ay"
    assert inflation_source(cpi, translator("en")) == "CPI, 12 months to 2026-09"
    assert inflation_source("given", tr) == inflation_source(Inflation(0.2, "given"), tr) == "girilen"


def test_concentration_flags_in_turkish():
    from financeproject.reports.investments import InsuredDeposit, Share
    from financeproject.web.views.investments import concentration_flags

    config.save_setting("display", "language", "tr")
    report = SimpleNamespace(
        by_holding=[Share("DEMO.FUND", D(70), 0.7)], by_institution=[Share("Bank A", D(70), 0.7)], by_currency=[],
        currencies=frozenset(), threshold=0.5, deposits=[InsuredDeposit("shared", "Bank A", D(1500000), D(1200000))],
    )
    flags = concentration_flags(report, translator("tr"))
    assert flags[0] == "Tek bir varlıkta %70: DEMO.FUND" and flags[1].startswith("Tek bir kurumda %70")
    assert "300.000,00" not in flags[2] and "300,000.00" in flags[2]  # the number format, not the language


# --------------------------------------------------------------------------- translation and bundled files

CALL = re.compile(
    r"""_(\.n)?\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')(?:\s*,\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'))?"""
)


def _literal(text: str) -> str:
    return text.replace("\\'", "'").replace('\\"', '"')


def interface_texts() -> tuple[set[str], set[str]]:
    """Every English text of the interface (the ``_()`` calls, and the labels translated through a
    variable), and of those the singular forms of ``_.n()``, which always get ``{n}``."""
    texts: set[str] = set()
    singular: set[str] = set()
    files = [*(WEB / "templates").glob("*.html"), *(WEB / "views").glob("*.py"), WEB / "app.py"]
    for path in files:
        for m in CALL.finditer(path.read_text(encoding="utf-8")):
            plural, *strings = m.groups()
            first = _literal(strings[0] if strings[0] is not None else strings[1])
            texts.add(first)
            if plural:
                singular.add(first)
                texts.add(_literal(strings[2] if strings[2] is not None else strings[3]))
    texts |= {kind.label for kind in KINDS.values()}
    texts |= {group for group, _ in kind_groups()} | {label for _, kinds in kind_groups() for _, label in kinds}
    texts |= {title for _, title in SECTIONS} | {label for _, label in UNITS} | set(ACTION_LABELS.values())
    texts |= {period.name for period in PERIODS}
    from financeproject.reports.context import SOURCE_LABELS
    from financeproject.web.views import (
        budgets,
        debts,
        devices,
        goals,
        investments,
        pairing,
        reports,
        rules,
        summary,
    )

    for module in (reports, summary, debts, investments, rules, devices, pairing, budgets, goals, drafts_view):
        texts |= set(module.TEXTS)
    texts |= set(SOURCE_LABELS.values())
    return texts, singular


def test_the_turkish_translation_is_complete():
    pairs = json.loads((WEB / "locales" / "tr.json").read_text(encoding="utf-8"), object_pairs_hook=list)
    keys = [k for k, _ in pairs]
    assert len(keys) == len(set(keys)), "a text is in the file twice"
    tr = dict(pairs)
    texts, singular = interface_texts()
    assert sorted(texts - tr.keys()) == [], "texts without a translation"
    assert sorted(tr.keys() - texts) == [], "translations of texts no page uses"
    fields = re.compile(r"\{(\w*)\}")
    for english, turkish in tr.items():
        assert turkish.strip() and turkish == turkish.strip(), english
        en, tr_ = set(fields.findall(english)), set(fields.findall(turkish))
        if english in singular:  # "Accept the suggestion …" may say the count in Turkish
            assert en <= tr_ <= en | {"n"}, english
        else:
            assert en == tr_, english
    assert set(LANGUAGES) == {"en", "tr"}


def test_your_inflation_page(demo_web):
    page = demo_web.get("/reports/inflation").text
    assert "Your inflation" in page and "By group, 12 months to" in page and "Your basket: the group of each category" in page
    chart = json.loads(re.search(r'<script type="application/json" id="inflation-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert len(chart["months"]) >= 24 and [s["name"] for s in chart["series"]] == ["Your inflation", "CPI"]
    assert all(-0.5 < v < 1.5 for s in chart["series"] for v in s["values"]) and chart["before"] in chart["months"]
    paths = re.findall(r'<input type="hidden" name="path" value="([^"]+)">', page)
    assert "Expenses:Rent" in paths and "Expenses:Interest and Fees" in paths
    assert "From its name: 04 Housing, water, electricity, gas and other fuels" in page
    groups = ["none" if path == "Expenses:Rent" else "" for path in paths]
    answer = post(demo_web, "/reports/inflation/groups", {"path": paths, "group": groups, "month": "2026-06"})
    assert answer.status_code == 303 and answer.headers["location"] == "/reports/inflation?month=2026-06"
    page = demo_web.get("/reports/inflation").text
    assert "1 category changed." in page and '<option value="none" selected>' in page
    assert post(demo_web, "/reports/inflation/groups", {"path": paths, "group": groups}).status_code == 303
    assert "Nothing changed." in demo_web.get("/reports/inflation").text
    config.save_setting("display", "language", "tr")
    page = demo_web.get("/reports/inflation").text
    assert "Enflasyonunuz" in page and "Konut, su, elektrik, gaz ve diğer yakıtlar" in page


def test_the_summary_page(demo_web):
    page = demo_web.get("/reports/summary").text
    monday = TODAY - timedelta(days=TODAY.weekday() + 7)
    assert f"{monday} – {monday + timedelta(days=6)}" in page and "Everyday spending, against an average week" in page
    assert "What made the difference" in page and "The next 7 days" in page
    assert re.search(r"(more|less) than in \d+ of the last 5[0-2]<", page)  # the demo is a year long, more or less
    assert '<a href="/reports/summary" aria-current="page">Summary</a>' in page
    assert f'href="/reports/summary?kind=week&date={monday - timedelta(days=7)}"' in page
    # the figures shown add up: the categories to the whole difference
    rows = re.search(r"What made the difference.*?<tbody>(.*?)</tbody>\s*<tfoot>(.*?)</tfoot>", page, re.DOTALL)
    numbers = [[int(n.replace(",", "").replace("−", "-").replace("+", "")) for n in re.findall(r'<td class="num[^"]*">([^<]+)', r)]
               for r in (*re.findall(r"<tr>.*?</tr>", rows.group(1), re.DOTALL), rows.group(2))]
    assert len(numbers) >= 6 and all(abs(sum(r[k] for r in numbers[:-1]) - numbers[-1][k]) <= len(numbers) for k in range(3))
    month = demo_web.get("/reports/summary", params={"kind": "month", "date": LAST_MONTH.isoformat()}).text
    assert f"{LAST_MONTH:%Y-%m}</strong>" in month and "The next 30 days" in month and "Landlord" in month
    assert "Sample Card: card bill" in month and "Regular payments" in month and "How this is made" in month
    now = demo_web.get("/reports/summary", params={"date": TODAY.isoformat()}).text
    assert "The week is not over" in now or TODAY.weekday() == 6
    assert 'aria-label="The one after"' not in now  # the next week has not begun
    answer = demo_web.get("/reports/summary", params={"date": (TODAY + timedelta(days=14)).isoformat()})
    assert answer.status_code == 400 and "has not begun yet" in answer.text
    assert demo_web.get("/reports/summary", params={"date": "soon"}).status_code == 400
    assert demo_web.get("/reports/summary", params={"kind": "decade"}).status_code == 200
    assert '<a class="btn ghost" href="/reports/summary">Last week in short</a>' in demo_web.get("/").text


def test_the_summary_of_a_young_ledger(web, ledger):
    month = web.get("/reports/summary", params={"kind": "month"}).text
    assert "A comparison needs at least 3 earlier months" in month and "nothing to compare yet" in month
    assert "1 transaction needs a category." in month and "Salary" in month
    before = web.get("/reports/summary", params={"kind": "month", "date": add_months(LAST_MONTH, -5).isoformat()})
    assert before.status_code == 200 and "The ledger begins on" in before.text
    empty = config.data_dir() / "empty.sqlite"
    create_ledger(empty)
    page = make_client(empty).get("/reports/summary")
    assert page.status_code == 200 and "No transactions yet." in page.text


def test_the_budgets_page(demo_web):
    page = demo_web.get("/budgets").text
    assert "Budgeted" in page and "Food:Restaurants" in page and "Suggestions from your spending" in page
    assert "Set a budget" in page and '<a href="/budgets" aria-current="page">' in page and "No budgets yet" not in page
    form = re.search(r'<form method="post" action="/budgets">\s*<input type="hidden" name="csrf_token".*?</form>', page, re.DOTALL)
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form.group(0)))
    fields.pop("csrf_token")
    assert fields["follows"] == "prices" and fields["category"].startswith("Expenses:")
    answer = post(demo_web, "/budgets", fields)
    assert answer.status_code == 303 and answer.headers["location"].startswith("/budgets")
    page = demo_web.get("/budgets").text
    assert f"Budget set: {fields['category'].removeprefix('Expenses:')}" in page
    answer = post(demo_web, "/budgets", {"category": "Expenses:Food:Groceries", "amount": "1,000", "follows": "prices", "carry": "1"})
    assert answer.status_code == 303
    page = demo_web.get("/budgets").text
    assert "Food:Groceries" in page and "All budgets and their changes" in page and "carries over" in page
    answer = post(demo_web, "/budgets", {"category": "Expenses:Food:Groceries", "amount": "-5"})
    assert answer.status_code == 400 and "A budget cannot be negative." in answer.text
    answer = post(demo_web, "/budgets", {"category": "Assets:Bank:Checking TRY", "amount": "5"})
    assert answer.status_code == 400 and "is not an expense category." in answer.text
    assert demo_web.get("/budgets", params={"month": (TODAY - timedelta(days=60)).strftime("%Y-%m")}).status_code == 200
    answer = demo_web.get("/budgets", params={"month": "soon"})
    assert answer.status_code == 400 and "Cannot read the month" in answer.text
    assert post(demo_web, "/budgets/remove", {"category": "Expenses:Food:Groceries"}).status_code == 303
    assert "Budget removed: Food:Groceries." in demo_web.get("/budgets").text
    assert post(demo_web, "/budgets/remove", {"category": "Expenses:Food:Groceries"}).status_code == 303
    assert "has no budget" in demo_web.get("/budgets").text
    config.save_setting("display", "language", "tr")
    assert "Bütçeler" in demo_web.get("/budgets").text


def test_the_goals_page(demo_web):
    page = demo_web.get("/goals").text
    assert "Summer holiday" in page and "New car" in page and "Savings now" in page and "Half the futures by" in page
    assert '<a href="/goals" aria-current="page">' in page and "No goals yet" not in page
    due = add_months(month_start(TODAY), 30).strftime("%Y-%m")
    answer = post(demo_web, "/goals", {"name": "Boat", "amount": "500,000", "due": due, "counts": "worth", "note": "small"})
    assert answer.status_code == 303 and answer.headers["location"] == "/goals"
    page = demo_web.get("/goals").text
    assert f"Goal added: Boat, 500,000 by {due}." in page and "counts the net worth" in page and "small" in page
    assert post(demo_web, "/goals", {"name": "boat", "amount": "1", "due": due}).status_code == 303
    assert "Goal changed: boat, 1 by" in demo_web.get("/goals").text
    answer = post(demo_web, "/goals", {"name": "Boat", "amount": "0", "due": due})
    assert answer.status_code == 400 and "The amount must be more than zero." in answer.text
    answer = post(demo_web, "/goals", {"name": "Boat", "amount": "5", "due": "2020-01"})
    assert answer.status_code == 400 and "2020-01 has passed" in answer.text and 'value="Boat"' in answer.text
    assert post(demo_web, "/goals/remove", {"name": "boat"}).status_code == 303
    assert "Goal removed: boat." in demo_web.get("/goals").text
    assert post(demo_web, "/goals/remove", {"name": "boat"}).status_code == 303
    assert "No goal is named" in demo_web.get("/goals").text
    config.save_setting("display", "language", "tr")
    assert "Hedefler" in demo_web.get("/goals").text


def test_the_forecast_pages(demo_web):
    page = demo_web.get("/reports/forecast").text
    assert "Cash forecast" in page and "Lowest on the way" in page and "Chance of going under zero" in page
    assert "Payments and receipts expected" in page and "How this is made" in page and "/reports/forecast/backtest" in page
    chart = json.loads(re.search(r'<script type="application/json" id="forecast-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert len(chart["dates"]) == 91 and chart["dates"][0] in NOW and len(chart["median"]) == 91
    wide, middle, narrow = chart["bands"]
    assert [b["share"] for b in chart["bands"]] == ["95%", "80%", "50%"]
    for k in range(91):
        assert wide["low"][k] <= middle["low"][k] <= narrow["low"][k] <= chart["median"][k] <= narrow["high"][k] <= middle["high"][k] <= wide["high"][k]
    assert wide["low"][0] == wide["high"][0] == chart["median"][0]  # it starts from what the cash is
    assert wide["high"][-1] - wide["low"][-1] > wide["high"][5] - wide["low"][5] > 0 and chart["threshold"] == {"value": 0.0, "label": "Zero"}
    assert chart["extent"] == [min(wide["low"]), max(wide["high"])] and chart["summary"].startswith("Cash from ")
    # the options stay folded until used; asking for them opens them
    assert "<summary>More options</summary>" in page and "<summary>More details</summary>" in page and "<details class=\"more\" open>" not in page
    page = demo_web.get("/reports/forecast", params={"days": "30", "buffer": "100000", "inflation": "40"}).text
    assert "Chance of going under 100,000" in page and "under zero:" in page and "as given" in page and "<details class=\"more\" open>" in page
    chart = json.loads(re.search(r'<script type="application/json" id="forecast-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert len(chart["dates"]) == 31 and chart["threshold"]["value"] == 100000.0 and "40.0%" in page
    earlier = (TODAY - timedelta(days=60)).isoformat()
    page = demo_web.get("/reports/forecast", params={"date": earlier, "days": "20"}).text
    assert f"Cash on {earlier}" in page and "<summary>More options (1)</summary>" in page
    # a mistake is explained on the page, not a failure; the form stays
    for params, text in (
        ({"buffer": "lots"}, "Cannot read the amount to keep"),
        ({"buffer": "-5"}, "cannot be negative"),
        ({"inflation": "-90"}, "between -50 % and 1,000 %"),
        ({"inflation": "x"}, "Cannot read the inflation"),
        ({"date": "2020-01-01"}, "no transactions up to 2020-01-01"),
        ({"date": "soon"}, "Cannot read the date"),
    ):
        answer = demo_web.get("/reports/forecast", params=params)
        assert answer.status_code == 200 and text in answer.text and 'name="days"' in answer.text and 'data-chart="fan"' not in answer.text, params
    assert 'name="days" value="366"' in demo_web.get("/reports/forecast", params={"days": "999"}).text
    page = demo_web.get("/reports/forecast/backtest", params={"days": "45", "step": "21"}).text
    assert "How often the real balance was inside the range" in page and "How far off it was" in page and "forecasts, 21 days apart" in page
    assert page.count("<td>all days</td>") == 2 and "<td>30</td>" in page and "<td>45</td>" not in page.split("How far off")[0].split("<tbody>")[1].split("all days")[0]
    answer = demo_web.get("/reports/forecast/backtest", params={"days": "300"})
    assert answer.status_code == 200 and "too short for a backtest of 300 days" in answer.text and "How far off it was" not in answer.text
    config.save_setting("display", "language", "tr")
    page = demo_web.get("/reports/forecast", params={"buffer": "50000"}).text
    assert "Nakit tahmini" in page and "Yoldaki en düşük" in page and "50,000 altına düşme olasılığı" in page and "Beklenen ödemeler ve tahsilatlar" in page
    assert "%80 aralığı" in page and "Cash forecast" not in page and ">Tahmin<" in page
    page = demo_web.get("/reports/forecast/backtest").text
    assert "Gerçek bakiyenin aralığın içinde kalma sıklığı" in page and "tüm günler" in page and "Takvimsiz" in page


def scenario_chart(page: str, name: str) -> dict:
    return json.loads(re.search(rf'<script type="application/json" id="{name}">(.*?)</script>', page, re.DOTALL).group(1))


def test_the_scenario_pages(demo_web):
    page = demo_web.get("/reports/scenarios").text
    assert ">Scenarios<" in page and ">What if<" in page and "/reports/scenarios/stress" in page and "/reports/scenarios/sensitivity" in page
    assert f"Net worth on {month_end(add_months(month_start(TODAY), 24)).isoformat()}" in page and "Lowest cash on the way" in page
    chart = scenario_chart(page, "worth-data")
    assert chart["monthly"] is True and len(chart["dates"]) == 25 and chart["dates"][0] == month_end(TODAY).isoformat()
    wide, middle, narrow = chart["bands"]
    assert [b["share"] for b in chart["bands"]] == ["90%", "80%", "50%"] and "other" not in chart
    for k in range(25):
        assert wide["low"][k] <= middle["low"][k] <= narrow["low"][k] <= chart["median"][k] <= narrow["high"][k] <= middle["high"][k] <= wide["high"][k]
    assert wide["high"][-1] - wide["low"][-1] > wide["high"][1] - wide["low"][1] > 0 and chart["threshold"]["label"] == "Today"
    assert scenario_chart(page, "cash-data")["threshold"] == {"value": 0.0, "label": "Zero"}
    # the what-if options stay folded until used
    assert "<summary>What if</summary>" in page and "<summary>More options</summary>" in page and '<details class="more" open>' not in page
    assert "Interest on cash" in page and "However the rate moves, it stays within the real rates of the past" in page
    page = demo_web.get("/reports/scenarios", params={"months": "12", "stop": "3", "dollar": "30", "buffer": "100000"}).text
    assert "<summary>What if (2)</summary>" in page and "<strong>What if:</strong> the income (all of it) stops for 3 months from " in page
    assert "the dollar and the euro cost 30% more in " in page and "Without the what-if" in page and "Chance of going under 100,000" in page
    chart = scenario_chart(page, "worth-data")
    assert len(chart["dates"]) == 13 and chart["median"][-1] < chart["other"]["values"][-1]  # three months without income cost
    assert scenario_chart(page, "cash-data")["threshold"] == {"value": 100000.0, "label": "Amount to keep"}
    page = demo_web.get("/reports/scenarios", params={"months": "6", "pay": "100000", "pay_keep": "keep", "loan": "50000", "loan_count": "12", "loan_rate": "3"}).text
    assert "for something that keeps its value" in page and "12 installments at 3.00% a month" in page and "<summary>More options (1)</summary>" in page
    # a mistake is explained on the page, not a failure; the form stays
    for params, text in (
        ({"dollar": "lots"}, "Cannot read the jump of the dollar"),
        ({"loan": "1000"}, "The number of installments must be a whole number"),
        ({"raise_by": "20"}, "Choose the amount that is raised"),
        ({"raise_by": "20", "raise_of": "NOBODY"}, "No amount &#39;NOBODY&#39; that stays the same"),
        ({"stop": "2", "stop_from": "2099-01"}, "2099-01 is not in the scenario&#39;s months"),
        ({"inflation": "2000"}, "between -50 % and 1,000 %"),
        ({"date": "2020-01-01"}, "no transactions up to 2020-01-01"),
    ):
        answer = demo_web.get("/reports/scenarios", params=params)
        assert answer.status_code == 200 and text in answer.text and 'name="months"' in answer.text and 'data-chart="fan"' not in answer.text, params
    assert 'name="months" value="60"' in demo_web.get("/reports/scenarios", params={"months": "999", "draws": "100"}).text


def test_the_pages_of_past_crises_and_of_what_matters_most(demo_web):
    page = demo_web.get("/reports/scenarios/stress").text
    assert ">Past crises<" in page and "As expected" in page and "September 2008: the global financial crisis" in page
    assert "June 2023: the turn of policy" in page and "Every start of the past" in page and page.count("<tr>") >= 1 + 8
    chart = scenario_chart(page, "every-data")
    assert chart["monthly"] is True and chart["bands"] == [] and len(chart["dates"]) > 200 and chart["dates"][0] == "2006-02-01"  # the first month with twelve changes before it
    page = demo_web.get("/reports/scenarios/sensitivity", params={"months": "6"}).text
    assert ">What matters most<" in page and "Its share" in page and "Sobol indices" in page
    for label in ("Inflation", "The dollar and the euro beyond prices", "Gold in dollars", "The policy rate", "Spending without a schedule"):
        assert label in page
    assert "points by the end" in page and "% points" not in page
    config.save_setting("display", "language", "tr")
    page = demo_web.get("/reports/scenarios", params={"months": "6", "draws": "100"}).text
    assert ">Senaryolar<" in page and ">Ya şöyle olursa<" in page and "Bugünün fiyatlarıyla net varlık" in page and "Scenarios" not in page
    page = demo_web.get("/reports/scenarios/stress", params={"months": "6"}).text
    assert "Eylül 2008: küresel finans krizi" in page and "Beklendiği gibi" in page


def test_the_forecast_page_of_a_small_ledger(web):
    page = web.get("/reports/forecast", params={"days": "30"}).text
    assert 'data-chart="fan"' in page and "Cash on " in page
    # what the forecast could not use is said above it, as warnings
    assert page.count('<div class="alert warning">') == 3 and "days before " in page and "Only 9 weeks of transactions: the ranges are rough." in page
    assert "Bonus: fewer than four payments, so its statement day could not be found" in page
    assert "60,200<span" in page  # 20,000 + 500 + 40,000 − 300: the cash held (the card's 1,250.40 is not paid yet)


def test_the_page_of_unusual_payments(ledger):
    with opened(ledger) as s:
        create_account(s, "Expenses:Home")
        for k in range(90):  # a shop every fourth day for a year, from 400 to 500
            on = TODAY - timedelta(days=365 - 4 * k)
            record_expense(s, D(400 + 10 * (7 * k % 11)), "Groceries", "Bonus", on, f"SHOP {k}", "Corner shop")
        dear = record_expense(s, D(4100), "Groceries", "Bonus", TODAY - timedelta(days=4), "SHOP 91", "Corner shop").id
        first = record_expense(s, D("349.90"), "Home", "Checking", TODAY - timedelta(days=3), "HOSTING", "Web host").id
        twin = record_expense(s, D("349.90"), "Home", "Checking", TODAY - timedelta(days=2), "HOSTING", "Web host").id
        new = record_expense(s, D(30000), "Home", "Checking", TODAY - timedelta(days=45), "ROOF", "Roof <repair>").id
    web = make_client(ledger)
    assert first < twin
    page = web.get("/").text
    assert "2 payments of the last 30 days stand out." in page and '<a href="/reports/anomalies">Look</a>' in page  # the roof is older
    page = web.get("/reports/anomalies").text
    rows = re.findall(r"<tr>\s*(<td.*?)</tr>", page, re.DOTALL)
    assert [re.search(r"/transactions/(\d+)", row).group(1) for row in rows] == [str(twin), str(dear), str(new)]
    assert f"The same amount was charged to this payee on {(TODAY - timedelta(days=3)).isoformat()} too." in rows[0]
    assert "Large for this payee" in rows[1] and re.search(r"× the usual payment here \(4\d\d\.\d\d\)", rows[1]) and "−4,100.00" in rows[1]
    assert "Roof &lt;repair&gt;" in rows[2] and "New payee, large" in rows[2] and "% of a month&#39;s spending" in rows[2]
    assert all('<span class="badge warning">' in row for row in rows) and "The ones without colour" not in page
    assert "3 payments stand out." in page and "could be compared with earlier ones." in page
    assert '<details class="more" open>' not in page and "How this is made" in page and "about 3 false alarms a year" in page
    assert f'href="/transactions/{twin}"' in page and web.get(f"/transactions/{twin}").status_code == 200
    # fewer days, another day, other sensitivities; the options open when they are used
    page = web.get("/reports/anomalies", params={"days": "30", "sensitivity": "high"}).text
    assert "Roof" not in page and "<summary>More options (1)</summary>" in page and '<option value="high" selected>' in page
    page = web.get("/reports/anomalies", params={"date": (TODAY - timedelta(days=10)).isoformat(), "days": "20"}).text
    assert "Nothing stands out in these days." in page and "stand out." not in page
    assert 'name="days" value="730"' in web.get("/reports/anomalies", params={"days": "9999"}).text
    for params, text in (({"sensitivity": "max"}, "The sensitivity is one of low, normal, high."), ({"date": "soon"}, "Cannot read the date")):
        answer = web.get("/reports/anomalies", params=params)
        assert answer.status_code == 200 and text in answer.text and "Nothing stands out" not in answer.text, params
    config.save_setting("display", "language", "tr")
    assert "Son 30 günde 2 ödeme dikkat çekiyor." in web.get("/").text
    page = web.get("/reports/anomalies").text
    assert "Olağandışı ödemeler" in page and "İki kez çekildi" in page and "Yeni karşı taraf, büyük tutar" in page and "Unusual" not in page


def test_unusual_payments_of_a_new_ledger(web):
    page = web.get("/reports/anomalies").text
    assert "The ledger goes back less than three months" in page and "Nothing stands out in these days." in page
    assert "stands out" not in web.get("/").text and "stand out" not in web.get("/").text


def test_plural_forms():
    _ = translator("en")
    assert isinstance(_, Translator)
    assert _.n("{n} line", "{n} lines", 1) == "1 line" and _.n("{n} line", "{n} lines", 3) == "3 lines"
    assert _.n("Import #{n}: {count} row", "Import #{n}: {count} rows", 2, n=7, count=2) == "Import #7: 2 rows"
    turkish = catalog("tr")
    assert turkish["{n} line"] == turkish["{n} lines"]  # Turkish uses one form after a number
    assert translator("tr").n("{n} line", "{n} lines", 4) == turkish["{n} lines"].format(n=4)
    assert translator("xx")("Overview") == "Overview"  # an unknown language stays English


def test_bundled_libraries_match_their_recorded_hashes():
    vendor = WEB / "static" / "vendor"
    recorded = dict(re.findall(r"\| `([\w.]+\.js)` \|.*\| `([0-9a-f]{64})` \|", (vendor / "VENDOR.md").read_text(encoding="utf-8")))
    assert set(recorded) == {"htmx.min.js", "echarts.min.js"}
    for name, digest in recorded.items():
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == digest, name
    for name in ("htmx.LICENSE", "echarts.LICENSE", "echarts.NOTICE"):
        assert (vendor / name).stat().st_size > 0


def test_stacked_series_say_how_they_stack():
    """By default the charts' library stacks a value only on values of its own sign: the ranges of the forecast, drawn as
    their low edge and the width on it, started from zero wherever the low edge was under it."""
    js = (WEB / "static" / "js" / "app.js").read_text(encoding="utf-8")
    stacked = re.findall(r"\bstack: [^,]+,([^\n]*)", js)
    assert stacked and all('stackStrategy: "all"' in rest for rest in stacked)


def test_portfolio_pages(demo_web):
    page = demo_web.get("/investments/frontier").text
    chart = json.loads(re.search(r'<script type="application/json" id="frontier-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert len(chart["frontier"]) > 10 and {a["name"] for a in chart["assets"]} == {"DEMO.FUND", "DEMO.SHARE", "USD", "XAU_G"}
    risks = [x for x, _ in chart["frontier"]]
    assert risks == sorted(risks) and chart["now"][0]["name"] == "What you hold now"
    assert "Equal weights (1/N)" in page and "Hierarchical risk parity" in page and "not advice" in page
    assert "the copy shipped with the program" in page  # the demo has no downloaded policy rate
    assert "Cash: 40.00% a year, as given." in demo_web.get("/investments/frontier", params={"risk_free": "40"}).text
    page = demo_web.get("/investments/backtest").text
    assert page.count('data-chart="ahead"') == 4 and "Against 1/N" in page and "Chosen from the" in page
    # too little history, one account only, a bad rate: an explanation, not a failure
    answer = demo_web.get("/investments/backtest", params={"window": "500"})
    assert answer.status_code == 200 and "window" in answer.text and 'data-chart="ahead"' not in answer.text
    answer = demo_web.get("/investments/frontier", params={"account": "Assets:Gold:Gram Gold"})
    assert answer.status_code == 200 and "at least two holdings" in answer.text
    assert demo_web.get("/investments/frontier", params={"risk_free": "x"}).status_code in (200, 400)
    assert "Cash over the same days" in demo_web.get("/investments").text
    # the more options stay folded away until used; the page does not show their parts when nothing was asked for
    frontier = demo_web.get("/investments/frontier").text
    assert "<summary>More options</summary>" in frontier and "<summary>More details</summary>" in frontier
    assert "Equal risk contribution" in frontier and "Where each portfolio&#39;s risk comes from" in frontier
    assert "Expected above cash" not in frontier and "not held" not in frontier and "Measured in" not in frontier.split("More options")[0]
    backtest = demo_web.get("/investments/backtest").text
    assert "<summary>More options</summary>" in backtest and 'name="cost"' in backtest and 'name="cost"' not in frontier
    assert "p (robust)" in backtest and "Costs a year" not in backtest and "Costs:" not in backtest


def add_extra_fund(path: Path) -> None:
    """A fund the demo household does not hold, with made-up prices on the days the demo's fund has them."""
    import random

    from financeproject.ledger.models import Commodity, Price
    from financeproject.prices.store import upsert_price

    with opened(path) as s:
        days = sorted(s.scalars(select(Price.date).where(Price.commodity_code == "DEMO.FUND", Price.quote_code == "TRY")))
        s.add(Commodity(code="DEMO.EXTRA", name="Made-up extra fund", kind="fund", decimals=4, price_source="manual"))
        s.flush()
        rng, price = random.Random(5), 3.0
        for d in days:
            price *= 1 + rng.gauss(0.0006, 0.009)
            upsert_price(s, "DEMO.EXTRA", "TRY", d, D(f"{price:.5f}"), "test")


def test_portfolio_pages_with_the_more_options(demo_web):
    add_extra_fund(config.data_dir() / "demo-copy.sqlite")
    # a fund that is not held is offered as a box to tick, and weighed with a weight of zero when ticked
    page = demo_web.get("/investments/frontier").text
    assert 'name="also" value="DEMO.EXTRA"' in page and "Made-up extra fund" in page
    page = demo_web.get(
        "/investments/frontier",
        params={"also": "DEMO.EXTRA", "unit": "usd", "cap": "60", "expected": "bayes_stein"},
    ).text
    chart = json.loads(re.search(r'<script type="application/json" id="frontier-data">(.*?)</script>', page, re.DOTALL).group(1))
    assert {a["name"] for a in chart["assets"]} == {"DEMO.FUND", "DEMO.SHARE", "XAU_G", "DEMO.EXTRA"}  # the dollar is cash in dollars
    for text in ("Measured in USD, above cash", "Counted as cash, because they barely move against it: USD", "Cash: USD itself, 0.00% a year",
                 "At most 60% in any one holding", "Shrunk towards a common value", "Expected above cash",
                 "not held", 'value="DEMO.EXTRA" checked', "More options (4)", "Equal risk contribution"):
        assert text in page, text
    assert re.search(r'<option value="usd" selected>', page) and re.search(r'<option value="bayes_stein" selected>', page)
    assert 'name="cap" value="60"' in page
    # with estimated means the best ratio can be missing for another reason, and the page says which
    page = demo_web.get("/investments/frontier", params={"expected": "bayes_stein"}).text
    assert "no holding is expected to earn more than cash" in page and "earned more than cash in the window" not in page
    # a cap that cannot hold everything, a unit without prices: explained, not failed
    answer = demo_web.get("/investments/frontier", params={"cap": "10"})
    assert answer.status_code == 200 and "cannot hold everything" in answer.text
    assert demo_web.get("/investments/frontier", params={"cap": "x"}).status_code in (200, 400)
    assert demo_web.get("/investments/frontier", params={"unit": "euro", "expected": "tea"}).status_code == 200  # the defaults
    assert demo_web.get("/investments/frontier", params={"also": "NOPE.X"}).status_code == 200
    # the same on the out-of-sample page, with costs
    page = demo_web.get(
        "/investments/backtest",
        params={"window": "20", "step": "4", "also": "DEMO.EXTRA", "cap": "50", "cost": "0.5", "expected": "black_litterman"},
    ).text
    for text in ("Costs: 0.50% of every amount", "Black-Litterman", "Costs a year", "p (robust)", "At most 50% in any one holding",
                 "More options (4)", 'name="cost" value="0.5"', "Equal risk contribution"):
        assert text in page, text
    assert page.count('data-chart="ahead"') == 4
    assert "Costs: 0" not in demo_web.get("/investments/backtest", params={"window": "20", "cost": "0"}).text
    assert demo_web.get("/investments/backtest", params={"window": "20", "cost": "100"}).status_code in (200, 400)
    # in Turkish
    config.save_setting("display", "language", "tr")
    page = demo_web.get(
        "/investments/frontier", params={"also": "DEMO.EXTRA", "unit": "usd", "cap": "60", "expected": "bayes_stein"}
    ).text
    for text in ("Daha fazla seçenek (4)", "Daha fazla ayrıntı", "Eşit risk katkısı", "elde değil", "USD cinsinden ve nakdin üstünde ölçülür",
                 "Her portföyün riski nereden geliyor", "Beklenen, nakdin üstünde"):
        assert text in page, text
    assert "More options" not in page and "Measured in" not in page
    page = demo_web.get("/investments/backtest", params={"window": "20", "step": "4", "cost": "0.5"}).text
    assert "p (dayanıklı)" in page and "Yıllık maliyet" in page and "Maliyet: bir yeniden dengelemede" in page


def test_price_update_takes_an_earlier_first_day(web):
    assert post(web, "/settings/prices", {"start": "1999-01-01"}).headers["location"] == "/settings#prices"
    assert "between 2005 and today" in web.get("/settings").text
    assert 'name="start"' in web.get("/settings").text
