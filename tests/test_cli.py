"""The command line interface, end to end on temporary ledgers (no network)."""

import csv
from importlib import resources

import httpx
import pytest
from typer.testing import CliRunner

from financeproject import config
from financeproject.cli import app
from financeproject.prices import http as http_module

runner = CliRunner(env={"COLUMNS": "200"})  # wide enough that tables do not wrap


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "ledger.sqlite")


def run(db, *args):
    return runner.invoke(app, ["-d", db, *args])


def ok(db, *args):
    result = run(db, *args)
    assert result.exit_code == 0, result.output
    return result.output


def test_full_flow(db, tmp_path):
    assert "created" in ok(db, "init")
    assert "already existed" in ok(db, "init")
    ok(db, "account", "add", "Assets:Bank:Checking", "--kind", "checking", "--owner", "Me", "--institution", "Bank A")
    ok(db, "account", "add", "Assets:FX:USD Account", "--kind", "fx", "--commodity", "USD")
    ok(db, "account", "add", "Liabilities:Credit Card:Bonus", "--kind", "credit_card")
    ok(db, "account", "add", "Expenses:Food:Groceries")
    ok(db, "account", "add", "Income:Salary")
    ok(db, "opening", "Checking", "100,000.00", "--date", "2026-10-01")
    ok(db, "opening", "Bonus", "2500", "--date", "2026-10-01")
    ok(db, "income", "65000", "Salary", "--to", "Checking", "--date", "2026-10-02")
    ok(db, "expense", "450.5", "groceries", "--from", "bonus", "--date", "2026-10-03")
    ok(db, "transfer", "2950.50", "--from", "Checking", "--to", "Bonus", "--date", "2026-10-04")
    out = ok(db, "exchange", "--from", "Checking", "--paid", "49126.70", "--to", "USD Account", "--received", "1000", "--date", "2026-10-08")
    assert "Rate: 1 USD = 49.126700 TRY" in out
    ok(db, "txn", "add", "--description", "By hand", "-p", "Groceries=10", "-p", "Checking", "--date", "2026-10-08")
    ok(db, "price", "add", "USD", "49.1267", "--date", "2026-10-08")
    ok(db, "price", "add", "XAU_G", "130", "--date", "2026-10-08", "--quote", "USD")

    out = ok(db, "balance-sheet", "--date", "2026-10-08")
    assert "Net worth" in out and "Real TRY" in out and "USD" in out and "Grams of gold" in out
    # 100,000 + 65,000 − 2,950.50 − 49,126.70 − 10 = 112,912.80 TRY plus 1,000 USD × 49.1267
    assert "162,039.50" in out

    assert "ok" in ok(db, "status")
    # Account paths are printed as they are: ":Bank:" must not become an emoji
    assert "Assets:Bank:Checking" in ok(db, "account", "list", "--date", "2026-10-08")
    assert "Assets:Bank:Checking" in ok(db, "account", "add", "--help")
    assert "By hand" in ok(db, "txn", "list")
    assert "September 2026" in ok(db, "cpi", "--last", "3")
    ok(db, "networth", "--start", "2026-10-01", "--end", "2026-10-08", "--frequency", "day", "--csv", str(tmp_path / "n.csv"))
    assert (tmp_path / "n.csv").exists()
    ok(db, "chart", "--end", "2026-10-08", "--file", str(tmp_path / "c.png"))
    assert (tmp_path / "c.png").exists()
    assert "Backup" in ok(db, "backup", "--target", str(tmp_path / "backups"))


def test_an_amount_with_thousands_is_not_a_thousandth_of_itself(db):
    """"1,250", as the program itself writes it, was recorded as 1.25."""
    ok(db, "init")
    ok(db, "account", "add", "Assets:Bank:Checking", "--kind", "checking")
    ok(db, "account", "add", "Expenses:Rent")
    assert "1,250.00" in ok(db, "expense", "1,250", "Rent", "--from", "Checking", "--date", "2026-10-01")
    assert "3,400.00" in ok(db, "txn", "add", "--description", "By hand", "-p", "Rent=3,400", "-p", "Checking", "--date", "2026-10-02")
    refused = run(db, "expense", "10.000", "Rent", "--from", "Checking", "--date", "2026-10-03")
    assert refused.exit_code == 1 and "'10.000' can mean 10 or 10000: write one of them" in refused.output
    ok(db, "config", "number-format", "1.234,56")
    assert "10.000,00" in ok(db, "expense", "10.000", "Rent", "--from", "Checking", "--date", "2026-10-03")
    # a rate has no thousands: 3.495 % a month, whatever the format
    assert "installments at 3.495 % a month" in ok(db, "apr", "--amount", "100.000", "--count", "24", "--rate", "3.495")


def test_number_format_setting(db):
    ok(db, "init")
    ok(db, "account", "add", "Assets:Bank:Checking", "--kind", "checking")
    ok(db, "opening", "Checking", "1234567.5", "--date", "2026-10-01")
    assert "1,234,567.50" in ok(db, "account", "list", "--date", "2026-10-01")
    assert "1.234.567,89" in ok(db, "config", "number-format", "1.234,56")
    assert "1.234.567,50" in ok(db, "account", "list", "--date", "2026-10-01")
    assert "1.234,56" in ok(db, "config", "show")
    result = run(db, "config", "number-format", "1 234,56")
    assert result.exit_code == 1


def test_errors_are_short_messages(db):
    result = run(db, "balance-sheet")
    assert result.exit_code == 1 and "finance init" in result.output
    ok(db, "init")
    result = run(db, "expense", "10", "Nothing", "--from", "Checking")
    assert result.exit_code == 1 and "No account matches" in result.output
    result = run(db, "account", "add", "Bank:X")
    assert result.exit_code == 1 and "start with one of" in result.output
    result = run(db, "txn", "add", "--description", "x", "-p", "Expenses:Uncategorized=5", "-p", "Income:Uncategorized=4")
    assert result.exit_code == 1 and "does not balance" in result.output
    result = run(db, "networth", "--frequency", "year")
    assert result.exit_code == 1 and "--frequency" in result.output


def test_import_preview_and_rules(db, tmp_path):
    ok(db, "init")
    ok(db, "account", "add", "Liabilities:Credit Card:Bonus", "--kind", "credit_card")
    ok(db, "account", "add", "Expenses:Food:Groceries")
    path = tmp_path / "s.csv"
    path.write_text("date;description;amount\n2026-10-01;MİGROS;-450,00\n2026-10-02;BİM;-80\n", encoding="utf-8")
    out = ok(db, "import", str(path), "--account", "Bonus", "--dry-run")
    assert "Dry run" in out and "2 new" in out
    out = ok(db, "import", str(path), "--account", "Bonus")
    assert "2 transactions added" in out and "2 uncategorized" in out
    out = ok(db, "import", str(path), "--account", "Bonus")
    assert "0 transactions added" in out and "2 were already in" in out
    ok(db, "rule", "add", "migros", "Groceries")
    assert "migros" in ok(db, "rule", "list")
    assert "1 transactions categorized" in ok(db, "rule", "apply")


def test_price_update_with_mocked_sources(db, monkeypatch):
    text = resources.files("financeproject.data").joinpath("cpi_tcmb_monthly.csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(text.splitlines()))
    page = "<table>" + "".join(
        f"<tr><td>{r['month'][5:]}-{r['month'][:4]}</td><td>{r['annual_change_pct']}</td><td>{r['monthly_change_pct']}</td></tr>"
        for r in rows
    ) + "</table>"
    real_make_client = http_module.make_client
    monkeypatch.setattr(
        http_module, "make_client", lambda: real_make_client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page)))
    )
    ok(db, "init")
    out = ok(db, "price", "update", "--only", "cpi")
    assert "TCMB table" in out


def test_demo_goes_to_a_separate_ledger(tmp_path, monkeypatch):
    out = runner.invoke(app, ["demo", "--synthetic", "--start", "2026-01-01", "--end", "2026-03-31"])
    assert out.exit_code == 0, out.output
    assert config.demo_db_path().exists()
    assert not config.default_db_path().exists()  # the real ledger was not created
    again = runner.invoke(app, ["demo", "--synthetic"])
    assert again.exit_code == 1 and "--overwrite" in again.output
    real = runner.invoke(app, ["-d", str(config.default_db_path()), "demo", "--synthetic"])
    assert real.exit_code == 1 and "real ledger" in real.output


def test_settings_key_file_is_private(tmp_path):
    result = runner.invoke(app, ["config", "evds-key", "abc123"])
    assert result.exit_code == 0, result.output
    path = config.settings_path()
    assert path.stat().st_mode & 0o777 == 0o600
    assert config.evds_api_key() == "abc123"


def test_a_settings_file_is_never_left_half_written(tmp_path, monkeypatch):
    kept = tmp_path / "kept elsewhere.toml"
    kept.write_text('[display]\nlanguage = "tr"\n', encoding="utf-8")
    config.config_dir().mkdir(parents=True)
    config.settings_path().symlink_to(kept)
    config.save_setting("display", "theme", "dark")
    assert config.settings_path().is_symlink() and config.language() == "tr" and config.theme() == "dark"

    def full(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(config.os, "replace", full)
    with pytest.raises(OSError, match="No space"):
        config.save_setting("display", "language", "en")
    assert config.language() == "tr" and config.theme() == "dark"
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == [kept.name]  # nor its leftovers


def test_bank_text_with_brackets_is_not_markup(db, tmp_path):
    ok(db, "init")
    ok(db, "account", "add", "Assets:Bank:Checking", "--kind", "checking")
    ok(db, "expense", "5", "Expenses:Uncategorized", "--from", "Checking", "--description", "[POS] MIGROS [/x] [bold]")
    assert "[POS] MIGROS [/x] [bold]" in ok(db, "txn", "list")


def test_broken_settings_file_is_a_clear_error(db):
    path = config.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[evds\napi_key = ", encoding="utf-8")
    result = run(db, "config", "show")
    assert result.exit_code == 1 and "Cannot read the settings file" in result.output


def test_statement_import(db, fixtures, tmp_path):
    ok(db, "init")
    ok(db, "account", "add", "Assets:Bank:Ziraat Checking", "--kind", "checking")
    xlsx, html = str(fixtures / "ziraat_statement.xlsx"), str(fixtures / "ziraat_statement.html")
    result = run(db, "import", xlsx)
    assert result.exit_code == 1 and "--account" in result.output
    out = ok(db, "import", xlsx, "--account", "Ziraat", "--opening", "--dry-run")
    assert "Ziraat Bankası statement" in out and "Dry run" in out and "would be the same" in out
    out = ok(db, "import", xlsx, "--account", "Ziraat", "--opening")
    assert "16 transactions added" in out and "the ledger's is the same" in out and "12,500.00" in out
    assert "Loan 12345678-0001:" in out and "--reference 12345678-0001" in out  # no loan with this number yet
    out = ok(db, "import", html, "--account", "Ziraat")
    assert "0 transactions added" in out and "16 were already in" in out
    csv_path = tmp_path / "s.csv"
    csv_path.write_text("date,description,amount\n2026-10-01,X,-1\n", encoding="utf-8")
    result = run(db, "import", str(csv_path), "--account", "Ziraat", "--opening")
    assert result.exit_code == 1 and "--opening" in result.output


@pytest.fixture
def demo_db(db):
    out = runner.invoke(app, ["-d", db, "demo", "--synthetic", "--start", "2025-10-01", "--end", "2026-09-30"])
    assert out.exit_code == 0, out.output
    return db


def test_reports(demo_db, tmp_path):
    db = demo_db
    out = ok(db, "income-statement", "--start", "2026-07", "--end", "2026-09")
    assert "Total income" in out and "Net saving" in out and "Savings rate" in out
    ok(db, "income-statement", "--start", "2026-07", "--end", "2026-09", "--real", "--csv", str(tmp_path / "i.csv"))
    assert (tmp_path / "i.csv").exists()
    out = ok(db, "cash-flow", "--start", "2026-07", "--end", "2026-09")
    assert "Cash at the start" in out and "Card payments" in out and "Cash at the end" in out
    ok(db, "sankey", "--month", "2026-09", "--file", str(tmp_path / "s.png"))
    assert (tmp_path / "s.png").exists()
    out = ok(db, "ratios", "--date", "2026-09-30")
    assert "Emergency fund" in out and "Greninger" in out
    for unit in ("try", "real", "usd", "gold"):
        out = ok(db, "change", "--month", "2026-09", "--unit", unit)
        assert "Net saving" in out and "Revaluation" in out
    assert "VIDEO STREAMING" in ok(db, "recurring", "--date", "2026-09-30")
    assert "Card installments" in ok(db, "upcoming", "--date", "2026-09-30")
    out = ok(db, "installments", "--date", "2026-09-30")
    assert "APPLIANCE STORE" in out and "Still to come" in out
    out = ok(db, "returns", "--end", "2026-09-30")
    assert "Assets:Investments:Demo Share" in out and "real TRY (" in out and "Money-weighted" in out
    out = ok(db, "risk", "--end", "2026-09-30")
    assert "Volatility a year" in out and "DEMO.SHARE" in out and "Backtest" in out
    out = ok(db, "concentration", "--date", "2026-09-30")
    assert "Sample Broker" in out and "Deposit insurance" in out


def test_the_forecast_commands(demo_db):
    db = demo_db
    when = ("--date", "2026-08-15", "--days", "60", "--draws", "300")
    out = ok(db, "forecast", *when, "--buffer", "100000", "--payments")
    assert "Cash forecast · 2026-08-15 – 2026-10-14" in out and "Cash at the end" in out and "80 % range" in out
    assert "Lowest the cash gets on the way" in out and "Chance of the cash going under zero at some point" in out
    assert "going under 100,000 at some point" in out and "Card payments" in out and "Net change" in out
    assert "SAMPLE EMPLOYER LTD" in out and "installment" in out and "Sample Card" in out and "Payments and receipts expected" in out
    assert "the statement closes on day 31" in out and "paid on day 15" in out
    assert "Payments and receipts expected" not in ok(db, "forecast", *when)
    # the same seed gives the same forecast, another gives another
    assert ok(db, "forecast", *when, "--seed", "3") == ok(db, "forecast", *when, "--seed", "3")
    assert ok(db, "forecast", *when, "--seed", "3") != ok(db, "forecast", *when, "--seed", "4")
    # a price rise of one's own
    assert "40.0 % a year (as given)" in ok(db, "forecast", *when, "--inflation", "40")
    assert "12.5 % a year (as given)" in ok(db, "forecast", *when, "--inflation", "12,5")
    for args, text in (
        (("--days", "0"), "between 1 and 366"),
        (("--days", "400"), "between 1 and 366"),
        (("--draws", "5"), "number of draws is between 100 and 10,000"),
        (("--inflation", "-80"), "between -50 % and 1,000 %"),
        (("--inflation", "lots"), "Invalid amount"),
        (("--date", "2025-10-05"), "at least 8 weeks"),
    ):
        result = run(db, "forecast", *args)
        assert result.exit_code == 1 and text in result.output, (args, result.output)
    out = ok(db, "forecast-backtest", "--days", "30", "--step", "28", "--draws", "200")
    assert "Forecast backtest · " in out and "How often the real balance was inside the range" in out and "all days" in out
    assert "No calendar" in out and "Balance stays" in out and "50 %" in out and "95 %" in out
    result = run(db, "forecast-backtest", "--days", "300")
    assert result.exit_code == 1 and "too short for a backtest of 300 days" in result.output


def test_the_scenario_commands(demo_db):
    db = demo_db
    when = ("--date", "2026-09-30", "--months", "12")
    out = ok(db, "scenario", *when, "--draws", "200")
    assert "Scenario · 2026-09-30 – 2027-09-30 · 200 futures" in out and "Net worth at the end: " in out
    assert "Lowest the cash gets on the way" in out and "In USD" in out and "Gold g" in out and "What if" not in out
    assert ok(db, "scenario", *when, "--draws", "200", "--seed", "3") == ok(db, "scenario", *when, "--draws", "200", "--seed", "3")
    out = ok(db, "scenario", *when, "--draws", "200", "--no-income", "3@2026-11", "--dollar", "20", "--buffer", "50,000")
    assert "What if: the dollar and the euro cost 20 % more in the first month; the income stops for 3 months from 2026-11." in out
    assert "Without" in out and "without the what-if" in out and "going under 50,000 at some point" in out
    out = ok(db, "scenario", *when, "--draws", "200", "--loan", "100000:12:3.2@2026-11-02", "--buy", "50000@2027-01-01",
             "--raise", "INTERNET PROVIDER:20@2027-01", "--rate", "30@2027-01", "--inflation", "25", "--pay", "20000@2027-02-01")
    out = " ".join(out.split())  # long lines wrap
    assert "a loan of 100,000 in 12 installments at 3.20 % a month on 2026-11-02" in out
    assert "50,000 (today's prices) paid for something that keeps its value on 2027-01-01" in out
    assert "20,000 (today's prices) spent on 2027-02-01" in out and "the policy rate is 30.0 % from 2027-01" in out
    assert "INTERNET PROVIDER is raised by 20 % in 2027-01" in out and "prices rise 25.0 % a year" in out
    for args, text in (
        (("--months", "0"), "between 1 and 60 months"),
        (("--months", "61"), "between 1 and 60 months"),
        (("--draws", "50"), "between 100 and 5,000"),
        (("--raise", "50@2027-01"), "Give a raise as NAME:PER CENT@MONTH"),
        (("--loan", "1000:12"), "Give a loan as AMOUNT:INSTALLMENTS:MONTHLY RATE"),
        (("--dollar", "10@2030-01"), "not in the scenario's months"),
        (("--raise", "NOBODY:10@2027-01"), "No amount 'NOBODY'"),
    ):
        result = run(db, "scenario", "--date", "2026-09-30", *args)
        assert result.exit_code == 1 and text in result.output, (args, result.output)
    out = ok(db, "stress", *when)
    assert "Stress test · 2026-09-30 – 2027-09-30" in out and "May 2018: the currency crisis" in out and "as expected" in out
    assert "Every past start from 2006-02 to " in out and "Against expected" in out
    out = ok(db, "stress", *when, "--no-income", "2")
    assert "What if, in every row: the income stops for 2 months." in out
    out = ok(db, "sensitivity", *when, "--samples", "256")
    assert "What matters most · 2026-09-30 – 2027-09-30 · 2,048 runs" in out and "Dollar and euro beyond prices" in out
    assert "Net worth on 2027-09-30" in out and "Lowest cash on the way" in out and "Spending without a schedule" in out
    result = run(db, "sensitivity", "--samples", "100")
    assert result.exit_code == 1 and "between 256 and 8,192" in result.output


def test_unusual_payments(demo_db):
    db = demo_db
    when = ("--date", "2026-09-30", "--days", "30")
    out = ok(db, "anomalies", *when)
    assert "Unusual payments, 2026-09-01 – 2026-09-30" in out and "Nothing stands out." in out and "false alarms" not in out
    for on in ("2026-09-27", "2026-09-28"):
        ok(db, "expense", "1450", "Groceries", "--from", "Sample Card", "--payee", "NEIGHBORHOOD MARKET", "--date", on)
    ok(db, "expense", "24500", "Home", "--from", "Sample Card", "--payee", "ROOF [REPAIR] CO", "--date", "2026-09-29")
    out = ok(db, "anomalies", *when)
    assert "New payee, large" in out and "ROOF [REPAIR] CO" in out and "-24,500.00 TRY" in out and "First payment to this payee: " in out
    assert "Charged twice" in out and "The same amount was charged to this payee on 2026-09-27 too." in out
    assert out.index("ROOF") < out.index("NEIGHBORHOOD")  # the newest first
    assert "payments looked at" in out and "about 3 false alarms a year are accepted" in out
    assert "about 1 false alarms" in ok(db, "anomalies", *when, "--sensitivity", "low")
    assert "less than three months" in ok(db, "anomalies", "--date", "2025-11-15")
    for args, text in ((("--sensitivity", "max"), "must be one of: low, normal, high"), (("--days", "0"), "at least one day")):
        result = run(db, "anomalies", *args)
        assert result.exit_code == 1 and text in result.output, (args, result.output)


def test_categorize_and_recategorize(demo_db):
    db = demo_db
    assert "prequential" in ok(db, "categorize", "--evaluate")
    assert "Dry run" in ok(db, "categorize", "--dry-run")
    assert "categorized" in ok(db, "categorize")
    ok(db, "account", "add", "Expenses:Gifts")
    ok(db, "expense", "300", "Expenses:Uncategorized", "--from", "Sample Card", "--date", "2026-09-29", "--payee", "FLORIST")
    out = ok(db, "txn", "list", "--last", "1")
    number = out.split("│")[1].strip()
    assert "Expenses:Gifts" in ok(db, "txn", "recategorize", number, "Gifts")


def test_installment_expense(db):
    ok(db, "init")
    ok(db, "account", "add", "Liabilities:Credit Card:Bonus", "--kind", "credit_card")
    ok(db, "account", "add", "Expenses:Electronics")
    out = ok(db, "expense", "9000", "Electronics", "--from", "Bonus", "--installments", "3", "--date", "2026-10-05")
    assert "in 3 installments from 2026-11" in out
    result = run(db, "expense", "10", "Electronics", "--from", "Bonus", "--first-due", "2026-11")
    assert result.exit_code == 1 and "--installments" in result.output
    out = ok(db, "installments", "--date", "2026-10-31")
    assert "3,000.00" in out and "0/3" in out
