# financeproject 05b

A personal finance program for a household in Türkiye. The goal covers the
personal balance sheet and net worth, transactions and cash flow, cash-flow
forecasting, investment and asset analytics, debt management, and a
mathematical analysis and scenario engine. Monarch and Firefly III served as
models. The models used come from academic work, and each one's source is
documented.

The project grows version by version. **00** laid the foundation: a
double-entry ledger, exchange rate, gold and CPI data, net worth in four units.
**01** brought the money in and explained it: bank statement import (Ziraat
Bankası), a categorizer that learns from the ledger, installment purchases,
the income statement, the cash flow statement, a Sankey diagram, recurring
payments, household financial ratios, and why net worth changed. **02** was
about debt: loans with their payment plans, payments split into principal,
interest and taxes, the annual cost rate of any credit offer, cash or
installments, plans for paying off several debts, and what debts weigh once
inflation is counted. **03** was about investments: fund prices from TEFAS and
share prices from Borsa İstanbul, time- and money-weighted returns in four
units, risk with a backtest of the value at risk, and concentration with the
deposit insurance check; it also reads credit card lists from PDF. **04a**
brought the program into the browser: `finance ui` opens an interface on this
computer, with the net worth chart, transactions to search, add, edit and
delete, imports that are previewed line by line and can be undone, a review
of the uncategorized transactions, accounts and settings, in English or
Turkish. **04b** brought the rest into the interface: the reports with their
charts, loans with their payment plans, card installments, plans for paying
debts off, two calculators for credit offers, the investments' returns, risk
and concentration, and the categorization rules. **04c** opens the interface
to the household's phones and a wall monitor on the home network: over an
encrypted connection (HTTPS), to the devices paired once with a code shown
on the computer and the household's password; a wall monitor shows a page of
its own, with a guest mode that hides every amount. **05** asks how else the
holdings could have been weighed: equal weights, least risk, the best return
for its risk and hierarchical risk parity next to what is held now, on the
efficient frontier, all measured above what lira cash earned at the central
bank's policy rate. It shows how much each answer depends on the sample
(shrinkage, ranges, resampling) and how each would have done if it had been
chosen from the past only, against simply holding equal weights. **05b** adds
the rest of that theory, folded away under "More" so that the pages stay
plain: the same analysis in dollars, grams of gold or real lira; funds and
shares you do not hold yet; a cap on every holding; less noisy expected returns
(Bayes-Stein, Black-Litterman); equal risk contribution and each holding's
share of the risk; trading costs in the out-of-sample test; and a test of the
Sharpe ratios that allows for autocorrelation and heavy tails. All of it
describes the past; none of it is advice. What changed in this version:
[UPDATE_LOG.md](UPDATE_LOG.md).
Methods and references: [docs/METHOD.md](docs/METHOD.md). Data sources:
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

- **The interface** (`finance ui`): a web application that runs on this
  computer, in English or Turkish, light or dark: the overview,
  transactions, imports, categories and rules, accounts, reports, debts and
  loans, investments, settings. Every change is kept in a history, every
  import can be undone, and a backup is made before either.
- **Phones and a wall monitor** (`finance ui --lan`): paired devices on the
  home network open the interface over HTTPS with a certificate of the
  computer's own; a wall monitor shows net worth, this month and the next two
  weeks, and hides every amount in guest mode.
- **Double-entry ledger** (SQLite). Every transaction balances to zero in every
  unit. Buying and selling currency, gold, funds and shares goes through
  trading accounts (Selinger). Amounts are stored as `Decimal`; floats are
  never used for money.
- **Net worth in four units:** Turkish lira (TRY, the headline unit), real TRY
  (deflated by the CPI), US dollars and grams of gold.
- **Bank statements:** Ziraat Bankası's account statements in Excel (.xlsx) or
  HTML, checked line by line against the bank's running balance and totals,
  and its credit card lists in PDF. Card purchases, transfers, fees, cash
  withdrawals, bills, loan installments and card installments are recognized;
  a transfer seen on both accounts' statements is booked once. CSV files with
  any column layout still work.
- **Categories:** rules first, then a naive Bayes model learned from the
  ledger's own categorized transactions. `finance categorize --evaluate`
  measures how often its confident guesses are right.
- **Installments** (taksit): a card purchase in installments is a debt from
  the day it is made; its schedule shows the installment load of the coming
  months. A card list's installment lines are matched with the plans.
- **Loans and debt decisions:** payment plans with KKDF and BSMV, payments
  split into principal, interest and taxes, the annual cost rate (yıllık
  maliyet oranı) of any offer, cash or installments, avalanche and snowball,
  every debt's real burden under inflation.
- **Investments:** daily fund prices (TEFAS) and share prices (Borsa
  İstanbul), splits and bonus issues; time-weighted and money-weighted
  returns of the portfolio and of each account, in TRY, real TRY, dollars and
  gold; volatility, the largest fall, value at risk and expected shortfall
  with Kupiec's and Christoffersen's backtests, correlations; shares by
  holding, bank and currency, and deposits against the TMSF insurance limit.
- **Portfolio theory, as description:** what lira cash earned at the TCMB
  policy rate, as the benchmark of every return; the holdings weighed in
  other ways (equal weights, least risk, the best return for its risk,
  hierarchical risk parity) on the efficient frontier, without short selling;
  a covariance with its correlations shrunk (Ledoit-Wolf), the range each
  mean can lie in, the range of each weight over resampled histories, and an
  out-of-sample test of every portfolio against equal weights. Behind "More"
  on the pages (and `--unit`, `--also`, `--max-weight`, `--expected-returns`,
  `--cost`, `--more` on the commands): the same in dollars, gold or real
  lira, funds and shares not held, a cap per holding, Bayes-Stein or
  Black-Litterman means, equal risk contribution and each holding's share of
  a portfolio's risk, trading costs, and a robust test of the Sharpe ratios.
- **Reports:** balance sheet, net worth over time, income statement, cash flow
  statement, Sankey diagram, change in net worth split into saving, exchange
  results and revaluation, household ratios against published benchmarks,
  recurring and upcoming payments, debts, returns, risk, concentration,
  portfolios and their out-of-sample test.
- **Data sources:** the daily exchange rate bulletin of the Central Bank of the
  Republic of Türkiye (TCMB), Frankfurter XAU/USD for gold, the Turkish CPI
  from EVDS3 (with a key) or the TCMB inflation table, the TCMB's policy rate,
  TEFAS for funds, Yahoo Finance for Borsa İstanbul shares, and copies of the
  CPI and the policy rate shipped with the package.
- **Tests:** 367 pytest tests, among them property tests on random ledgers
  (Hypothesis), a check of the CPI against TurkStat's real series, a bank's
  published example of the annual cost rate, the spreadsheet function XIRR's
  example, Kupiec's acceptance regions as tabulated by Jorion, made-up bank
  statements and a card list PDF in Ziraat Bankası's formats, every page of
  the interface with its security checks and its Turkish translation, the
  home network (pairing, what a phone and a monitor may open, the certificate
  chain and its name constraints, a real HTTPS server), and the portfolio
  mathematics: the optimizer against the conditions an optimum must meet, the
  shrunk covariance and hierarchical risk parity against figures worked with
  PyPortfolioOpt and scipy, the capped optimizer and equal risk contribution
  against figures worked with scipy, and the robust test of two Sharpe ratios
  against a slower written-out version.

![The interface: the overview of the demo household (made-up household, real exchange rates and gold prices)](docs/interface_overview.png)

![The interface: an import previewed line by line, with the categories still to choose](docs/interface_import.png)

![The interface: where the demo household's September income went, as a Sankey diagram](docs/interface_sankey.png)

![The interface: a loan with its terms, the payment form and the payment plan](docs/interface_loan.png)

![The interface: the demo household's holdings weighed in other ways, with the efficient frontier (made-up household, real exchange rates and gold prices)](docs/interface_frontier.png)

## Quick start

Requires Python 3.11 or newer. Create a virtual environment and install the
package with its development tools:

```sh
python -m venv .venv
# Activate it
#   Windows (PowerShell):  .venv\Scripts\Activate.ps1
#   macOS and Linux:       source .venv/bin/activate
pip install -e ".[dev]"     # sqlalchemy, pandas, numpy, httpx, typer, rich, platformdirs, python-calamine, pypdf,
                            # fastapi, uvicorn, jinja2, python-multipart, cryptography, segno,
                            # matplotlib, pytest, hypothesis
```

With the environment active:

```sh
finance ui                  # the interface; on the first start it offers to create your ledger
finance demo                # a separate demo ledger: made-up household, real prices
finance -d <path printed by demo> ui
finance init                # or create your ledger from the command line
pytest
```

`finance demo --synthetic` works offline with made-up prices. `python -m
financeproject` does the same as `finance`. On systems where `python` points
to Python 2 or is missing, use `python3`.

## The interface

`finance ui` starts the interface and opens it in the browser. It runs on this
computer, and the page loads nothing from the internet; phones and a wall
monitor on the home network can be let in too (see below).

```sh
finance ui                      # your ledger; the first time, the welcome page creates it or shows the demo
finance -d <demo path> ui       # the demo household
finance ui --no-browser         # prints the link instead of opening it (port 8765, or another free one)
finance ui --stop               # stops it; so do Settings → Stop the interface and Ctrl+C
finance ui --shortcut           # an icon on the desktop and in the application menu that opens it
finance ui --lan                # also open it to paired phones and a wall monitor on the home network
finance ui --password           # set the password a phone gives when it is paired
finance ui --forget-devices     # remove every paired phone and monitor
```

`finance ui` run again while the interface is running opens the browser at it
instead of starting another one.

| Page | What it does |
|---|---|
| Overview | Net worth in four units and its change since the end of last month; net worth month by month in TRY, real TRY, dollars or grams of gold, also as a table; this and last month's income, spending and savings rate; the payments of the next 30 days; the latest transactions; what needs attention (transactions without a category, a ledger that differs from the bank, missing or old prices) |
| Transactions | Search by text or amount while typing, filters by account, category and dates. One transaction shows its legs, its installment plan and its history, and can be edited (the date, description, payee and note; for a simple one also the amount, category and account) or deleted. New ones: an expense (also in installments), income, a transfer, buying or selling currency, gold or funds |
| Import | A statement, card list or CSV file is shown line by line before anything is written: what is new, what is in the ledger already, how each line got its category, the balance check. Categories can be changed right there. Every import is recorded and can be undone, all its transactions at once |
| Categorize | The transactions without a category, each with a suggestion from a rule or the learned model (with its probability): save them one by one, accept all confident ones, or make a rule from a line. The rules in the order they are tried: add, delete, apply them to the transactions without a category |
| Accounts | Balances by kind, in their own unit and in TRY; a new account or category with its balance today; closing an account |
| Reports | The balance sheet on any day, with liquidity and each owner's share; the income statement by category and month, with a chart of income and expenses, also in real TRY; the cash flow of the cash, checking and currency accounts; where the money went (a Sankey diagram of a month or a period, also as a table); why net worth changed (saving, exchange results, revaluation), in four units; household ratios against their benchmarks; recurring payments and what falls due in the next 60 days |
| Debts | Every debt with its monthly rate, annual cost rate, real rate and what is left to pay in today's money. A loan added from its papers (the rate or the installment; new, taken before the ledger, or already in the ledger), with its payment plan, its payments (also early repayments) and deleting its terms. Card installments by month and each card's balance split; paying several debts off (avalanche or snowball); the annual cost rate of a credit offer; cash or installments |
| Investments | Returns of the portfolio and of each account, time- and money-weighted, in TRY, real TRY, dollars and grams of gold, next to what lira cash earned at the policy rate; volatility, the largest fall, the value at risk with its backtest, correlations; shares by holding, bank and currency, and deposits against the TMSF insurance limit. **Portfolios:** what is held next to equal weights, least risk, the best return for its risk and hierarchical risk parity, on a chart of risk against return above cash with the efficient frontier; the range each holding's mean can lie in and the range of each weight over resampled histories. **Out of sample:** each portfolio chosen from the past only, against equal weights, as a table and one small chart each. Both pages fold the rest away: "More options" (unit, a cap per holding, other estimates of the means, holdings not held, trading costs) and "More details" (equal risk contribution, where each portfolio's risk comes from, the robust test). For every investment account or the ones chosen |
| History | What was edited, recategorized, deleted, imported or undone, newest first |
| Settings | Language (English or Turkish), theme (as the system, light, dark) and number format; updating prices in the background, also from an earlier day; your ledger or the demo household, and building the demo again; backups to make and download; the EVDS key; the desktop shortcut; stopping. **Phones and monitor:** the household's password, opening to the home network, pairing and removing devices, the certificate, guest mode |

A backup of the ledger is made before every import, undo and deletion (the
newest 20 are kept). The search, the category review and a background task's
progress update in place (HTMX); the charts are drawn by ECharts, each with
a table of the same numbers. Both are bundled with the package. Messages from
the program's core, such as an import's errors, stay in English.

### Phones and a wall monitor

The household's phones and a wall monitor (a tablet or a screen) on the home
network can open the interface too. The computer stays the place where the
interface runs: it must be on, with `finance ui` running.

1. **A password.** Settings → Phones and monitor → Password (or
   `finance ui --password`). A phone asks for it once, when it is paired.
2. **Open to the home network.** Settings → Phones and monitor → Open to the
   home network (or `finance ui --lan`). The interface then answers at
   `https://<this computer's address>:8766` as well; "Open whenever the
   interface starts" keeps it so, on this network only (on another network,
   a café's for example, it stays closed until it is opened by hand).
3. **Pair a device.** Pair a phone (or a wall monitor) shows a QR code. Scan
   it with the device's camera, give the password and a name: the device is
   paired, and stays so until it is removed under Paired devices. A code
   pairs one device within ten minutes.
4. **The browser's warning.** The connection is encrypted with a certificate
   of the computer's own, which phones do not know, so the browser warns at
   the first visit. Installing the certificate once stops the warning; the
   pairing page has the link and the steps (Android: Settings → search "CA
   certificate"; iPhone: install the downloaded profile, then General → About
   → Certificate Trust Settings). Compare its fingerprint with the one under
   Settings → Phones and monitor first.

A phone sees every page but this computer's own settings (the ledger,
backups, keys, the devices, stopping). On a phone the menu folds behind a
button and a round button adds a transaction; "Add to home screen" makes an
icon that opens the interface like an app. A **wall monitor** shows one page:
the time, net worth and its change, this month's income, spending and savings
rate, net worth over twelve months and the payments of the next two weeks; it
refreshes itself and keeps the screen on where the browser allows it. **Guest
mode** (a button on the monitor, or Settings) hides every amount and payee:
changes are shown as percentages, the payments by their kind. The monitor can
turn it on, but only a phone or the computer can turn it off.

**Firewall and address.** The computer must accept connections to port 8766
from the home network. Fedora's default zone allows it; on Ubuntu `ufw`, if it
is on, needs `sudo ufw allow from 192.168.0.0/16 to any port 8766 proto tcp`;
Windows and macOS ask the first time the interface opens to the network
(allow it on private networks only). A device stays paired at the address
it was paired at, so a fixed address for the computer in the router (a DHCP
reservation) keeps the phones' links working; if the address changes, open
the interface to the network again from Settings and pair the devices again.
A VPN on the computer may block the home network unless it allows local
connections.

![The overview on a phone, in the dark theme](docs/interface_phone_dark.png)

![The wall monitor of the demo household (made-up household, real exchange rates and gold prices)](docs/interface_monitor.png)

## Usage

Account names are paths separated by `:`. The first part is `Assets`,
`Liabilities`, `Equity`, `Income` or `Expenses`. Commands accept any unique
part of an account name instead of the full path: `Groceries` →
`Expenses:Food:Groceries`. Matching ignores case and Turkish letters, so
`Gida` finds `Gıda`. Every command explains itself with `--help`.

```sh
# Accounts (kinds: finance account kinds)
finance account add "Assets:Bank:Ziraat Checking" --kind checking --institution "Ziraat Bankası" --owner Me
finance account add "Assets:FX:USD Account" --kind fx --commodity USD
finance account add "Assets:Gold:Grams" --kind gold                 # unit: XAU_G (24 carat, grams)
finance account add "Liabilities:Credit Card:Family Card" --kind credit_card
finance account add "Expenses:Food:Groceries"
finance account add "Income:Salary"

# Opening balances (natural sign: a debt is entered as a positive amount owed)
finance opening "Ziraat Checking" 25000 --date 2026-10-01
finance opening "Family Card" 3500 --date 2026-10-01

# Daily transactions (amounts may be written 1,234.56 or 1.234,56)
finance income 65000 Salary --to "Ziraat Checking"
finance expense 450.75 Groceries --from "Family Card" --payee "Mahalle Marketi"
finance expense 36000 Electronics --from "Family Card" --installments 6   # 6 monthly installments from next month
finance transfer 3500 --from "Ziraat Checking" --to "Family Card"     # paying the card
finance exchange --from "Ziraat Checking" --paid 49126.70 --to "USD Account" --received 1000
finance txn add --description "Gift" -p "Expenses:Gifts=1500" -p "Ziraat Checking"

# Finding, changing, undoing
finance txn list --search market        # in the description, payee or note; a number finds amounts
finance txn edit 251 --amount 460.75 --note "with the receipt"
finance txn history 251                 # what it was before each change; without a number, all changes
finance imports list                    # the files imported, and how many of their transactions are left
finance imports undo 3                  # deletes what import 3 added (after a backup)

# Prices
finance price update                    # TCMB rates, gold, CPI, the policy rate, funds, shares; fills in missing days
finance price update --start 2023-11-01 # older prices too (the portfolio reports look back up to three years)
finance config show                     # where the files are
```

Numbers are shown as `1,234.56`. `finance config number-format "1.234,56"`
switches to the Turkish style (in the interface: Settings → Numbers).

### Importing bank statements

Download the account movements ("Hesap Hareketleri") from Ziraat Bankası as
Excel or HTML, then:

```sh
finance import Hesap_Hareketleri.xlsx --account "Ziraat Checking" --opening --dry-run   # preview
finance import Hesap_Hareketleri.xlsx --account "Ziraat Checking" --opening
```

```
Ziraat Bankası statement, 2026-09-01 – 2026-09-30, 16 lines; balance 12,500.00 → 35,086.32
…
Opening balance added: 12,500.00 on 2026-09-01 (the balance before the statement's first line)
16 transactions added, 1 loan installment split, 0 were already in, 13 uncategorized (…).
Balance check: the bank's balance on 2026-09-30 is 35,086.32; the ledger's is the same.
```

- The bank is recognized from the file. The lines are put in date order, and
  the bank's running balance must add up line by line; the debit and credit
  totals must match too. Otherwise nothing is imported.
- `--opening` is for a new account: it starts the account at the balance the
  statement had before its first line.
- After the import the ledger's balance is compared with the bank's closing
  balance. A difference means missing transactions or a missing opening
  balance.
- Lines carry the bank's receipt number, so the same statement downloaded as
  Excel and as HTML, or two overlapping statements, are imported once.
- The payee is read from the description: the shop of a card purchase, the
  other person of a mobile transfer, the company of a bill; the bank's fees
  and tax get the bank, cash withdrawals "ATM".
- A loan installment line names the loan's number. When a loan with that
  number is defined (`finance loan add … --reference`), the line is split into
  principal, interest and taxes; otherwise the import says which loan numbers
  it saw.
- Only the transactions are read. The account holder's name, address and IBAN
  at the top of the statement are skipped.

### Importing card lists

Internet banking shows a credit card's transactions ("Kart Hareketleri"); save
the page as PDF, then:

```sh
finance import Kart_Hareketleri.pdf --account "Family Card" --payments-from "Ziraat Checking" --dry-run
finance import Kart_Hareketleri.pdf --account "Family Card" --payments-from "Ziraat Checking"
```

```
Ziraat Bankası card list, 2026-07-01 – 2026-07-28, 11 lines
…
11 transactions added, 1 installment purchase booked in full with its plan, 0 were already in, 9 uncategorized (…).
  2 installments of purchases made before the ledger, booked one by one
```

- **Installments.** The first installment of a purchase books the whole
  purchase with its plan, as `expense --installments` does. Next month's list
  shows installment 2: the plan is found (same total, same count, bought
  within a week) and the line is skipped. Installments of purchases made before
  the ledger are booked one by one as they come.
- **Payments.** With `--payments-from` a payment of the card becomes a
  transfer from that account. If the bank account's statement shows the same
  payment and a rule sends it to the card, whichever is imported second finds
  the transfer already there (the same two accounts and amount, within three
  days) and skips it.
- The list has no balances or totals to check against. The payee is the shop
  without the place; bills paid by the card get the company. The account
  holder's name above the list is not read. Lines in other currencies than TL
  are refused for now.

### Importing CSV files

The standard layout has these headers, in any order. Example file:
[examples/transactions_standard.csv](examples/transactions_standard.csv).

```
date,description,amount,account,counter_account,commodity,payee,note
2026-10-01,MAHALLE MARKETİ,-450.00,Family Card,,,Mahalle Marketi,
2026-10-02,Salary,"65,000.00",Ziraat Checking,Income:Salary,,,
```

`amount` is the change of `account` from the holder's point of view: negative
is money out (a credit card purchase too), positive is money in. A bank's own
CSV export is read through a column mapping:

```sh
finance import statement.csv --account "Ziraat Checking" --skip 2 --date-format "%d.%m.%Y" \
    --columns "date=İşlem Tarihi,description=Açıklama,outflow=Borç,inflow=Alacak" --dry-run
```

The delimiter, the decimal separator and the encoding (UTF-8, Windows-1254,
ISO-8859-9) are detected; `--delimiter`, `--decimal` and `--encoding` set them.
If any row is invalid, nothing is written and all errors are listed.

### Categories

Every imported row gets its counter account from, in this order: the file
itself, the first matching rule, the learned model (when it is at least 80 %
sure), or `Expenses:Uncategorized` / `Income:Uncategorized`. Installment lines
of defined loans go to the loan.

```sh
finance rule add "mahalle market" Groceries        # "mahalle market" in the description → Expenses:Food:Groceries
finance rule add "kose\s+kahveci" Coffee --regex
finance categorize --dry-run                       # rules, then the model, on uncategorized transactions
finance categorize
finance categorize --evaluate                      # how well would the model have done so far?
finance txn recategorize 251 "Expenses:Gifts"      # fix one; the model learns from it
```

On the demo household, guessing each transaction from the earlier ones only,
the model was right 90.7 % of the time; the guesses that reached 80 %
probability, four in five, were right 98.8 % of the time.

### Loans and debts

A loan is a liability account plus its terms. Rates are as in the contract: the
monthly interest rate, without KKDF and BSMV (15 % of the interest each on
consumer and vehicle loans by default, 0 on others; `--kkdf` and `--bsmv`
change them).

```sh
# A new loan, paid out into the checking account; its statement lines are recognized by --reference
finance loan add "Car loan" "Liabilities:Loans:Car" --principal 300000 --rate 2.99 --count 36 \
    --first-due 2026-11-15 --paid-into "Ziraat Checking" --reference 12345678-0001
# A loan taken before the ledger: the installments due by --opening-on count as paid.
# --installment instead of --rate: the rate is worked out from the installment on your papers.
finance loan add "Old loan" "Liabilities:Loans:Old" --principal 100000 --installment 6924.20 --count 24 \
    --first-due 2026-05-13 --opening-on 2026-10-01
finance loan list                                   # owed, rates, annual cost rate, next installment, left to pay
finance loan schedule "Car loan" --csv plan.csv     # the payment plan, with what is paid
finance loan pay "Car loan" --from "Ziraat Checking"                      # the next installment, as planned
finance loan pay "Car loan" --from "Ziraat Checking" --amount 20000 --extra  # an early repayment

finance debt                                        # every debt, and the installments left in today's money
finance payoff --budget 15000 --rate "Family Card=3.5" --minimum "Family Card=3000"   # avalanche or snowball
finance apr --amount 10000 --count 12 --installment 888.49 --last 888.47 --fees 50
finance cash-or-installments --cash 34000 --installment 6000 --count 6 --rate 2.5
```

The annual cost rate of a credit offer, here the worked example of İş
Bankası's note on the yıllık maliyet oranı:

```
Credit 10,000.00; 12 installments of 888.49 (the last 888.47), the first in 1 month; fees 50.00
Paid back in all: 10,711.86 (cost 711.86)
Annual cost rate (yıllık maliyet oranı): 13.75 %
Cost a month: 1.079 %; a year 12.95 % simple (× 12), 13.75 % compounded
```

Cash or installments, when the money would earn 2.5 % a month meanwhile:

```
Cash 34,000.00 now, or 6 × 6,000.00 = 36,000.00, the first in 1 month.
The installments charge 1.66 % a month (21.81 % a year) over the cash price.
Money kept meanwhile: 2.50 % a month (34.49 % a year; given).
In today's money the installments cost 33,048.75: 951.25 less than cash → the installments are cheaper.
```

Without `--rate` the installments are discounted at the CPI's inflation of the
last twelve months: a comparison in real terms.

### Investments

A fund is the commodity `TEFAS.<fund code>`, a Borsa İstanbul share
`BIST.<ticker>`. Each is held in its own account, bought and sold with
`exchange`:

```sh
finance commodity add TEFAS.AFT "Ak Portföy Yeni Teknolojiler" --kind fund --price-source tefas
finance commodity add BIST.THYAO "Turkish Airlines" --kind stock --price-source yahoo --decimals 0
finance account add "Assets:Investments:AFT" --kind fund --commodity TEFAS.AFT --institution "My Broker"
finance account add "Assets:Investments:THYAO" --kind stock --commodity BIST.THYAO --institution "My Broker"
finance exchange --from "Ziraat Checking" --paid 25000 --to AFT --received 20230.51
finance price update                       # fund prices from TEFAS, share prices from Yahoo Finance
finance split THYAO 2 --date 2027-03-15    # a bonus issue of 100 %: one new share for every share held

finance returns                            # time- and money-weighted, in four units; --start, --end
finance returns --account "Assets:Investments"   # a portfolio of your choice: everything under a path
finance risk                               # volatility, largest fall, value at risk and its backtest, correlations
finance concentration                      # shares by holding, bank and currency; deposit insurance

finance frontier                           # the holdings weighed in other ways, the efficient frontier, how sure
finance frontier --frequency monthly --risk-free 40 --covariance sample
finance backtest                           # each portfolio chosen from the past only, against equal weights
finance backtest --window 26 --step 2      # chosen from the 26 weeks before, every 2 weeks

finance frontier --unit usd                # the same in dollars (gold: grams of gold; real: real TRY)
finance frontier --max-weight 40           # at most 40 % in any one holding
finance frontier --also TEFAS.AFT          # weigh a fund you do not hold (added with `commodity add`, priced)
finance frontier --expected-returns bayes-stein --more   # less noisy means; equal risk contribution and shares of risk
finance backtest --cost 0.5 --more         # 0.5 % of every amount traded; equal risk contribution and the robust test
```

- **The portfolio** is every fund, stock, gold and foreign currency account
  unless `--account` chooses others (a brokerage's cash account, a time
  deposit). Money that crosses its boundary is a cash flow: buying with money
  from the bank brings money in, selling into it or spending from a currency
  account takes money out. Interest, dividends (`Income:Dividends`,
  `Income:Investments`) and investment fees (`Expenses:Investments`) booked on
  the portfolio's accounts are part of the return.
- **Splits.** Yahoo gives past share prices adjusted for later splits; the
  program turns them back into each day's price, so they match the number of
  shares the ledger held that day. Record a split or bonus issue with `finance
  split`; `price update` reminds you of one the ledger does not have yet.
  Dividends are not fetched: book them as income when they are paid.
- **Cash.** `returns` also says what the lira earned at the TCMB policy rate
  over the same days, before tax: the benchmark that doing nothing would have
  met. `frontier` and `backtest` measure every return above it; `--risk-free`
  gives another rate (what your deposit pays, for example).
- **Portfolio theory** works on what the accounts hold today, with each
  holding's price history (whether or not it was held then), weekly by
  default, without short selling. It needs at least 20 returns of every
  holding; `finance price update --start` gets older prices. A money market
  fund counts as cash and is left out; so is a holding priced only now and
  then. The figures describe a sample of the past and come with their
  ranges; they are not advice. Methods: [docs/METHOD.md](docs/METHOD.md)
  §29–32.
- **The more options** leave every default as it was. `--unit` measures the
  returns in dollars, grams of gold or real lira, above cash that is then
  the unit itself (0 % a year unless `--risk-free` gives a rate), so the
  question becomes "did it beat dollars?" and the dollar itself counts as
  cash. `--also` weighs a commodity the ledger prices but no account
  holds, starting at a weight of zero. `--max-weight` caps least risk, the
  best ratio and the frontier (hierarchical risk parity and equal risk
  contribution follow their own rules, and the page says when one is over
  the cap). `--expected-returns` chooses the best ratio from Bayes-Stein or
  Black-Litterman means instead of the window's own. `--cost` charges a
  share of every amount traded at a rebalancing. `--more` adds equal risk
  contribution, where each portfolio's risk comes from, and a test of the
  Sharpe ratios that allows for autocorrelation and heavy tails.
- Fetching prices tells TEFAS and Yahoo which fund and share codes are asked
  for; nothing else is sent.

### Reports

```sh
finance balance-sheet                   # today's balance sheet; --date, --owner Dad
finance networth --frequency month      # net worth over time in four units; --csv
finance chart                           # networth.png in the output folder
finance income-statement --months 6     # income and expenses by category and month; --real, --depth, --csv
finance cash-flow --months 6            # where the money in the cash accounts came from and went
finance sankey --month 2026-09          # Sankey diagram (PNG)
finance change --month 2026-09          # why net worth changed; --unit real, usd or gold
finance ratios                          # household ratios against benchmarks
finance recurring                       # subscriptions, bills, rent, salary found in the ledger
finance upcoming --days 30              # payments expected next: recurring, card installments, loan installments
finance installments                    # installment purchases and their schedule
finance debt                            # debts: cost, real rate, what is left in today's money
finance returns                         # returns of the investments in four units
finance risk                            # risk of the investments
finance concentration                   # where the money is; deposits against the insurance limit
finance frontier                        # the holdings weighed in other ways; the efficient frontier
finance backtest                        # those portfolios out of sample, against equal weights
finance cpi                             # the CPI of the last 13 months
finance backup                          # a copy in the backups folder
```

### EVDS key (optional)

Everything works without a key. With a key the CPI comes as official index
levels and past exchange rates arrive in one request.

1. Sign up at https://evds3.tcmb.gov.tr.
2. Copy the API key from your profile page.
3. Save it: `finance config evds-key KEY`. It goes into `settings.toml` in your
   user configuration directory, readable only by you.

## Example output

A made-up household with real exchange rates and gold prices
(`finance demo`, 2026-10-17). Its fund and share are made up, and so are their
prices. The command line draws its figures as images:

![Demo household: net worth (made-up household, real exchange rates and gold prices)](docs/example_networth.png)

![Demo household: where September's income went](docs/example_sankey.png)

```
╭─ Net worth ─────────────────────────────────────────────────────────────────────────────────────────────────╮
│ TRY                      774,902.42                                                                         │
│ Real TRY                 774,902.42   in September 2026 prices; no CPI after that yet                       │
│ USD                       15,699.85   49.3573 TRY · 2026-10-16 · TCMB forex buying                          │
│ Grams of gold              117.50 g   6,595.00 TRY/g · 2026-10-16 · Frankfurter XAU/USD × TCMB forex buying │
╰─────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
```

From the end of October 2025 to 17 October 2026 this household's net worth
grew by 100 % in TRY, 59 % in real terms and 70 % in dollars; in grams of gold
by 64 %, and from November to January it fell from 74.7 g to 64.8 g, because
gold gained value faster than the household saved. `finance change` shows
where September's change came from:

```
Change in net worth · TRY
Net worth on 2026-08-31       699,432 TRY
Income                        +95,542 TRY
Expenses                      -55,478 TRY
Net saving                    +40,065 TRY
Revaluation                   -11,049 TRY
  XAU_G                       -11,656 TRY
  USD                          +2,048 TRY
  DEMO.SHARE                   -1,243 TRY
  DEMO.FUND                      -198 TRY
Net worth on 2026-09-30       728,447 TRY
```

The household saved 40,065 TRY in September, but the gold it held lost 11,656
TRY of value. Measured in grams of gold the same month looks better: the
lira, dollars, fund and share held gained 4.9 g against gold.

### Investments

The household saves in dollars and gold in turns every month, buys the fund
every month and the share every third month. `finance returns` (some columns left out):

```
Investments · 2025-10-01 – 2026-10-17 (382 days)
Unit                         Money in         End        Gain  Time-weighted   a year  Money-weighted a year
TRY                        395,017.00  442,923.07   47,906.08        22.39 %  21.30 %                16.82 %
real TRY (2026-09 prices)  467,219.43  442,923.07  -24,296.36        -4.38 %  -4.19 %                -6.83 %
USD                          9,086.15    8,973.81     -112.34         2.98 %   2.85 %                -1.66 %
gold (g)                       68.547      67.160      -1.386        -4.41 %  -4.22 %                -2.65 %

Account (TRY)                   Money in         End        Gain  Time-weighted  Money-weighted a year
Assets:FX:USD Account         117,316.54  134,570.70   17,254.16        18.85 %                18.64 %
Assets:Gold:Gram Gold         166,958.05  199,537.03   32,578.98        28.18 %                23.40 %
Assets:Investments:Demo Fund   59,589.85   63,490.06    3,900.21        21.25 %                13.53 %
Assets:Investments:Demo Share  51,152.56   45,325.28   -5,827.28        -6.29 %               -22.89 %
```

In lira the investments earned 22 % in the year, but less than inflation: in
real terms they lost 4 %, and they did a little worse than holding gold. The
two measures can differ a lot: the share lost 6 % time-weighted, but the money
put into it lost 23 % a year, because its January purchase came near its
high. `finance risk`:

```
Risk · 2025-10-01 – 2026-10-17 · 379 market days · value 442,923.07 TRY
Volatility a year: 8.9 %
Largest fall: 9.5 % from the peak of 2026-03-03 to 2026-06-26; not back yet (228 days)
One day at     VaR       TRY  Expected shortfall        TRY  Normal VaR  Normal shortfall
95 %        0.72 %  3,192.35              1.37 %   6,076.30      0.87 %            1.10 %
99 %        1.64 %  7,257.29              2.50 %  11,068.29      1.25 %            1.44 %
Backtest  Days  Exceptions  Expected  Kupiec p  Independence p  Both p  Verdict
95 %       129           5       6.5     0.543           0.163   0.314  fits
99 %       129           0       1.3     0.107               —       —  fits
Holding     Volatility a year  Largest fall  Correlation with the portfolio
DEMO.FUND               8.1 %         3.5 %                            0.11
DEMO.SHARE             25.3 %        32.3 %                            0.21
USD                     1.2 %         0.2 %                            0.11
XAU_G                  15.8 %        20.4 %                            0.97
```

On one day in twenty the portfolio may lose more than 0.72 % (3,192 TRY);
on those days it lost 1.37 % on average. The losses are fatter-tailed than a
normal distribution says (2.50 % against 1.44 % at 99 %). Tested day by day
against the 250 days before, the value at risk held. Gold, almost half of the
portfolio, moves it nearly alone (correlation 0.97). `finance concentration` finds 73 % of the
financial assets at one bank and 60 % in lira; the deposits there are within
the insured 1,200,000 TRY.

`finance frontier`, on a demo household built on 2026-11-11 (some lines and
columns left out):

```
Portfolios of the holdings · 2025-10-31 – 2026-11-11 · 54 weekly returns of 4 holdings
Cash: TRY at the TCMB policy rate, now 43.3 % a year compounded (rate of 2026-10-23)
Holding     Share now  A year, in the window  Above cash a year     90 % range  Volatility   Ratio
DEMO.FUND      14.9 %                 22.6 %            -16.5 %   -31 % … -2 %       9.1 %   -1.81
DEMO.SHARE      7.9 %                  7.2 %            -26.1 %   -73 % … 21 %      28.9 %   -0.90
USD            33.7 %                 19.0 %            -19.9 %  -21 % … -19 %       0.8 %  -26.45
XAU_G          43.5 %                 21.6 %            -14.6 %   -55 % … 26 %      24.7 %   -0.59
Cash returned 45.2 % a year in the window.
Portfolio                 DEMO.FUND  DEMO.SHARE   USD  XAU_G  Above cash a year  Volatility   Ratio
What you hold now              15 %         8 %  34 %   44 %            -17.6 %      10.7 %   -1.65
Equal weights (1/N)            25 %        25 %  25 %   25 %            -19.3 %       8.9 %   -2.16
Least risk                      2 %         0 %  97 %    1 %            -19.8 %       0.7 %  -27.58
Hierarchical risk parity        1 %         0 %  99 %    0 %            -19.8 %       0.7 %  -26.97
No best return for its risk: no holding earned more than cash in the window.
Weights over 200 resampled histories   DEMO.FUND  DEMO.SHARE          USD      XAU_G
Least risk                             1 % … 4 %   0 % … 1 %  95 % … 98 %  0 % … 1 %
```

In that year nothing the household held earned what lira cash did at the
policy rate (45 %), so there is no best ratio to report, and every ratio is
negative, which says little (a calmer loss gets a worse ratio). The dollar
rose so evenly that it is the least risky holding in lira, and "least risk"
is almost all dollars: a near-certain 20 % a year less than cash. A managed
exchange rate looks like that until it moves; volatility measures the window.
Gold's mean lies anywhere between 55 % under cash and 26 % over it: one year
cannot tell. On three years of real prices of eight holdings (funds, shares,
dollars, gold) the same command gave gold as the only holding above cash and
a "best return for its risk" of 100 % gold, with weights that ran from 0 % to
88 % or more for four of the holdings over the resampled histories: mostly
noise.

`finance backtest` chooses each portfolio from the 27 weeks before and holds
it for four (the ratios left out):

```
Out of sample · from 2026-05-08 to 2026-11-11 (27 periods). Cash returned 44.6 % a year.
Portfolio                 A year  Above cash  Volatility  Largest fall  Traded each time  Against 1/N     p
What you hold now          3.2 %     -33.0 %       8.2 %         3.9 %             1.8 %        2.8 %  0.38
Equal weights (1/N)       -2.2 %     -38.5 %       7.5 %         3.6 %             1.7 %                  —
Least risk                21.9 %     -16.9 %       0.5 %         0.0 %             0.3 %       12.0 %  0.00
Best return for its risk   4.2 %     -32.1 %       8.5 %         8.6 %            16.7 %        3.3 %  0.42
Hierarchical risk parity  22.2 %     -16.7 %       0.5 %         0.0 %             0.1 %       12.1 %  0.00
Best return for its risk: at 6 of the rebalancings nothing had beaten cash, and least risk was held instead.
```

Half a year is all the demo leaves to test on. The portfolio that chases the
best ratio trades a sixth of itself every month and ends near what the
household simply held; costs and taxes, which the test leaves out, would put
it behind.

### Debts

The household also pays a consumer loan taken before the ledger starts and
pays back money borrowed from a friend. `finance debt` (some columns left
out):

```
Debts · 2026-10-17 · inflation 29.7 % a year (CPI, 12 months to 2026-09)
Debt                                          Owed  Rate a month  Cost a year  Real a year  Left to pay  In today's money
Liabilities:Credit Card:Sample Card         22,605.88             —            —            —            —                 —
Consumer loan                               29,305.86       2.990 %      58.03 %      21.82 %    34,035.89         31,853.98
Liabilities:Personal:Borrowed from a Friend  5,000.00             —            —            —            —                 —
Liabilities:Credit Card:Sample Card: 12,708.16 of the 22,605.88 owed are installments billed in later months.
```

The loan's contractual rate of 2.99 % a month becomes 3.887 % with KKDF and
BSMV and 58 % a year compounded; after 29.7 % inflation it still costs 21.8 %
a year in real terms. With 9,000 a month for the two debts,
`finance payoff --budget 9000 --minimum "Friend=1250"`:

```
Budget 9,000.00 a month: least payments 6,112.27 + extra 2,887.73
Plan                           Debt-free in  Interest and taxes  Order (month paid off)
As now: least payments only        7 months            4,730.02  Borrowed from a Friend (4), Consumer loan (7)
Avalanche: highest rate first      5 months            3,024.10  Borrowed from a Friend (4), Consumer loan (5)
Snowball: smallest debt first      5 months            3,305.31  Borrowed from a Friend (2), Consumer loan (5)
Avalanche saves 281.21 in interest; snowball clears a first debt sooner, which helps some people keep going.
```

## Layout

| Module | Contents |
|---|---|
| `financeproject/core/` | Pure calculations, no database or network: amounts (`money`), dates, text folding, account kinds (`kinds`), the price book (`prices`), CPI (`inflation`), valuation (`valuation`), the split of a change in value (`decompose`), recurring series (`recurring`), loans and the annual cost rate (`loans`), returns (`returns`), risk (`risk`), cash at a rate that changes (`rates`), portfolio theory with its optimizer (`portfolio`), HTML tables (`htmltable`) |
| `financeproject/ledger/` | SQLAlchemy models, database and backups, accounts, transaction rules, splits and edits (`transactions`), the change history (`history`), installments, loans and their payments (`loans`), balance queries and the transaction search (`queries`) |
| `financeproject/prices/` | Clients for the TCMB XML, Frankfurter, EVDS3, the TCMB CPI table, the TCMB policy rate page (`tcmb_rates`), TEFAS and Yahoo Finance; storing and updating, also the splits a price source reports |
| `financeproject/ingest/` | Reading files (`tables`, `pdf`), bank statements (`statement`) and their templates (`banks/`: account statements, card lists), CSV, writing imports and undoing them (`importer`), rules, the learned categorizer (`learn`), the category review (`review`) |
| `financeproject/reports/` | Balance sheet, net worth series and chart, change in net worth (`change`), income statement (`income`), cash flow, Sankey, ratios, recurring payments, debts (`debt`), investments: returns, risk, concentration (`investments`), the holdings' portfolios and their out-of-sample test (`portfolio`), what needs attention (`alerts`) |
| `financeproject/web/` | The interface: the application (`app`), its security checks (`security`), the pages (`views/`, `templates/`), styles, scripts, icons and the bundled HTMX and ECharts (`static/`), the Turkish texts (`locales/`), the server (`server`), the home network (`lan`), paired devices and pairing codes (`devices`), the certificates (`tls`), background tasks (`jobs`), the desktop shortcut (`shortcut`) |
| `financeproject/cli.py` | Command line (`finance`) |
| `financeproject/demo.py` | The made-up demo household |
| `financeproject/data/` | Public data shipped with the package: the copies of the CPI and of the policy rate ([description](financeproject/data/README.md)) |
| `tests/` | pytest + Hypothesis; `fixtures/` holds saved real TCMB and Frankfurter answers, a shortened copy of the TCMB policy rate page, and made-up Ziraat Bankası statements and a card list; `test_web.py` runs the interface in the test process |
| `docs/` | Method, data sources, example figures, pictures of the interface |

## Data and privacy

The repository is public, so **personal data never goes into it**.

- **Location:** the ledger, backups and charts live outside the repository, in
  the user data directory of the operating system (`finance config show`
  prints it):

  | System | Folder |
  |---|---|
  | Windows | `%LOCALAPPDATA%\financeproject` |
  | macOS | `~/Library/Application Support/financeproject` |
  | Linux | `~/.local/share/financeproject` |

  `-d` or the `FINANCEPROJECT_DB` environment variable selects another file.
- **Bank statements and card lists** are read on your computer; nothing is
  sent anywhere. Only the transactions are taken: the name, address and IBAN
  in a statement's header and the name above a card list are not stored. The
  statements and the card list under `tests/fixtures` are made up, and so are
  all names, numbers and amounts in the examples.
- **Prices:** `finance price update` asks TCMB (exchange rates, the CPI, the
  policy rate), Frankfurter, TEFAS and Yahoo Finance. The last two learn which
  fund and share codes are asked for; no amounts or other data are sent. The
  portfolio reports are computed on this computer from the stored prices.
- **Loans:** their terms and numbers are kept in your ledger only.
- **.gitignore:** patterns such as `*.sqlite`, `backups/`, `output/` and
  `settings.toml` keep such files out as a second safety net.
- **Permissions:** the ledger, backups and the settings file are created
  readable only by the user (0600 on macOS and Linux).
- **Demo data:** `finance demo` and the interface's demo never write into the
  real ledger.
- **The interface** listens on 127.0.0.1, so other devices cannot reach it
  (unless it is opened to the home network, below).
  Opening it takes the link with the running interface's random key, which
  `finance ui` opens; the browser keeps the key in a cookie for this address
  only. Another web page cannot use the interface: requests must name this
  address (against DNS rebinding), changes must come from this address and
  carry a token derived from the key, and pages run no scripts but their own
  (Content Security Policy). HTMX and ECharts are bundled
  ([VENDOR.md](financeproject/web/static/vendor/VENDOR.md) lists their
  hashes), so the browser loads nothing from the internet, and the pages send
  no referrer to other sites. An uploaded file waits in the data directory's
  `uploads` folder (readable only by you) between the preview and the import
  and is deleted after either; `ui.json` there holds the running interface's
  port and key, and is removed when it stops.
- **The home network** (only when it is opened): a second server answers over
  HTTPS on this computer's private address, to clients with private addresses
  only, and checks the address they name. A device that is not paired sees
  the pairing page only. Pairing takes a one-time code, valid for ten minutes
  and five tries, and the household's password (kept as an scrypt hash); ten
  wrong tries in ten minutes stop pairing. A paired device keeps a random key
  in a cookie that is sent over HTTPS only, and only its hash is stored, in
  `devices.json` of the settings folder (readable only by you), with the
  device's name and when and from which address it was last seen. The
  certificates are in `tls/` there: the certificate authority can vouch only
  for private addresses and this computer's names (name constraints), so a
  phone that trusts it trusts nothing on the internet; the keys are readable
  only by you.
- **Encryption:** the ledger file itself is not encrypted yet. An encrypted
  disk (BitLocker, FileVault, LUKS) is recommended. Encrypting the file itself
  (SQLCipher) is among the next steps.

## Design principles

The "points to watch" from the first evaluation, and how the versions meet
them:

1. **The biggest risk is data entry.** Open banking in Türkiye (ÖHVPS) is open
   only to licensed providers, so statement import is taken seriously:
   - **00:** CSV with column mapping, duplicate checks, rules, all-or-nothing
     imports.
   - **01:** the Ziraat Bankası template; every statement checked against the
     bank's running balance and totals; the ledger compared with the bank's
     closing balance; a categorizer that learns from corrections, with its
     accuracy measured.
   - **02:** more kinds of statement lines recognized; loan installments on a
     statement are split into principal, interest and taxes without typing.
   - **03:** card lists from PDF; card installments matched with their plans;
     a transfer seen on two statements booked once; fund and share prices
     fetched instead of typed.
   - **04a:** every import is seen line by line in the browser before it is
     written, its categories can be chosen there, and it can be undone
     afterwards; a history keeps what every edit changed.
2. **The efficient frontier is fragile at household scale** (Michaud 1989;
   DeMiguel et al. 2009). 05 shows it that way: the correlations are shrunk
   (Ledoit-Wolf), every mean comes with the range it can lie in and every
   weight with its range over resampled histories, and every portfolio is
   tested out of sample against 1/N. The pages describe what the holdings
   did, name what the window cannot know, and do not say what to buy. 05b
   keeps its extras (other means, caps, costs, a robust test) out of the
   way, in folded parts, because they are details of a description, not
   something to act on.
3. **Say how current and how sure each number is.** Every value is shown with
   its price date and source. Prices older than 7 days and assets without a
   price are flagged; they are not guessed and not added to net worth. The
   interface's overview lists them under "needs attention". The
   learned categorizer only acts when it is sure enough, and reports its
   measured accuracy. The debt tools state their assumptions and show both
   repayment orders instead of choosing one. The value at risk comes with its
   own backtest, and the normal estimate is shown next to the historical one
   so that fat tails show.
4. **Inflation makes everything look "abnormal".** Real TRY is everywhere: the
   income statement and cash flow have `--real`, the change in net worth shows
   how much inflation took from the lira held, every loan has a real interest
   rate, and 03 gives every return in real TRY, dollars and gold as well.
5. **Privacy.** See "Data and privacy" above.

## Roadmap

| Version | Contents | Status |
|---|---|---|
| **00** | Ledger, accounts, manual entry, CSV import and rules, TCMB, gold and CPI, net worth in four units, liquidity | ✅ |
| **01** | Bank statement template (Ziraat Bankası), installment model, cash flow and income statement, Sankey, recurring payments, household financial ratios, decomposition of net worth changes, learning categorizer | ✅ |
| **02** | Debt module: loans and payment plans, payments split from statements, the annual cost rate, avalanche and snowball, cash or installments, real debt burden | ✅ |
| **03** | Investments: TEFAS and BIST prices, TWR and XIRR, real returns, volatility, maximum drawdown, VaR and CVaR with backtests, correlation, concentration; card lists from PDF | ✅ |
| **04a** | Web interface: overview with the net worth chart, transactions (search, add, edit, delete, history), imports with a preview and undo, category review, accounts, settings; English and Turkish; light and dark; desktop shortcut | ✅ |
| **04b** | The rest in the interface: reports with charts (balance sheet, income statement, cash flow, Sankey, change in net worth, ratios, recurring payments), loans and debts (payment plans, payments, card installments, paying off, calculators), investments (returns, risk, concentration), rules | ✅ |
| **04c** | Phones and a wall monitor on the home network: a password, HTTPS with a certificate of the computer's own, pairing with a QR code, the monitor's page and its guest mode; the interface on a phone (menu, add button, home-screen icon) | ✅ |
| **05** | Portfolio theory on the holdings, above cash at the TCMB policy rate: the efficient frontier, least risk (GMV), the best ratio (tangency), HRP and 1/N; Ledoit-Wolf shrinkage, ranges of means and of resampled weights, an out-of-sample test against 1/N | ✅ |
| **05b** | The rest of it, folded under "More": other units (dollars, gold, real lira), holdings not held, a cap per holding, Bayes-Stein and Black-Litterman means, equal risk contribution and shares of risk, trading costs, a robust test of the Sharpe ratios | ✅ this version |
| **06** | Cash-flow forecasting: known flows and statistical forecasts, prediction intervals, backtests | next |
| **07** | Anomaly detection | |
| **08** | Scenario engine: scenarios, sensitivity (Sobol), Monte Carlo, historical stress tests | |
| **09** | Personal inflation, goals, budgets | |
| **10** | AI: MCP server, weekly summary, reading PDF statements | ⏸ deferred for now (card lists in PDF came in 03) |

## Idea pool: what to take from similar apps

All of these ideas are meant to join the program over time. Any that turn out
not to fit will be changed or reworked. Status: ✅ done, ◐ partly, ☐ planned,
⏸ deferred.

| Source | Idea | Version | Status |
|---|---|---|---|
| Monarch Money | Sankey cash-flow diagram | 01 / 04b | ✅ `finance sankey`, and in the interface |
| | Bill and subscription calendar | 01 / 02 | ◐ recurring payments, card and loan installments are listed ahead (`upcoming`); no reminders |
| | Shared household use | 00 | ◐ account owners and per-person balance sheets; no separate logins |
| | "Why did this month change?" | 01 / 10 | ◐ the numbers are there (`finance change`); an AI-written explanation in 10 |
| | Weekly summary | 10 | ⏸ |
| | Forecasts | 06 | ☐ |
| Firefly III | Double-entry ledger | 00 | ✅ |
| | Liabilities with interest (loans, debts, mortgages) | 02 | ✅ `finance loan`: terms, payment plans, payments split into principal, interest and taxes |
| | Rule engine | 00 / 01 / 04b | ◐ description or regex → account, also in the interface; amount and payee conditions later |
| | Expected bills | 01 | ◐ found from the ledger, not entered by hand |
| | Savings goals ("piggy banks") | 09 | ☐ |
| | REST API | later | ☐ the interface works on the library directly |
| | Separate import tool | 00 / 01 / 03 | ◐ CSV with column mapping, the Ziraat Bankası account statements and card lists; more banks as samples arrive |
| Actual Budget | Envelope budgeting | 09 | ☐ |
| | Scheduled transactions | 06 | ☐ recurring payments are detected and loan installments are planned; booking them ahead is open |
| | Custom reports | later | ☐ |
| Sure (Maybe) | Modern net worth interface | 04a / 04b | ✅ the overview (net worth in four units, month by month, what needs attention) and the reports, debts and investments as pages |
| | Access for AI agents | 10 | ⏸ |
| Ghostfolio | X-ray: concentration rules (institution, currency, single asset; TMSF deposit insurance limit) | 03 | ✅ `finance concentration` |
| | Hiding the numbers (Zen mode) | 04c | ✅ the wall monitor's guest mode |
| Wealthfolio | TWR and MWR side by side | 03 | ✅ `finance returns` |
| | Splitting a period's change into its sources (income, gains, fees, taxes, FX) | 01 | ✅ `finance change`, in four units |
| | API keys in the operating system keyring | later | ☐ for now a settings file readable only by the user |
| Portfolio Performance | TTWROR, IRR, maximum drawdown and its duration; a reference to check results against | 03 | ✅ its daily TTWROR rule; `returns`, `risk` |
| Beancount, smart_importer | Categorization that learns from past corrections | 01 | ✅ naive Bayes, evaluated in date order |
| hledger | `roi`: TWR and IRR side by side | 03 | ✅ `finance returns` |
| | Forecasts from recurring transactions | 06 | ☐ the recurring series of 01 are ready for it |
| | Balance sheet, cash flow, income statement | 00 / 01 | ✅ |
| Paisa | Bill calendar | 01 | ◐ `finance upcoming` |
| | Goals | 09 | ☐ |
| | Spreadsheet on ledger data | later | ☐ |
| ezBookkeeping | Light enough for a Raspberry Pi | 04c | ⏸ |
| | Receipt scanning (OCR), MCP | 10 | ⏸ |
| Rotki | Encrypted ledger (SQLCipher) | later | ☐ for now disk encryption and owner-only files |
| | Keeping non-sensitive price data apart | later | ☐ |
| ProjectionLab | Monte Carlo and historical backtests | 08 | ☐ |
| | Inspecting single runs, probability of reaching a goal | 08 / 09 | ☐ |

## Not done in this version

### From the 05 plan

05b did most of it: holdings not held, a cap per holding, other units,
Bayes-Stein and Black-Litterman means, costs in the test and the robust
test (see the next part). What is left:

- **Dividends** are not in share prices (from 03), so a share's return is
  understated by its dividend yield.
- **The policy rate is a stand-in** for what cash earns: it is before tax,
  and deposits have paid more and less. A rate of your own can be given.
- **Not tried on a real ledger of years.** The reports ran on the demo
  household and on a made-up ledger holding three real funds, three real
  shares, dollars and gold with three years of real prices.

### Not done in 05b

- **Only one cap, for every holding.** No limit per kind ("at most 30 % in
  shares"), no minimum weights, no caps on hierarchical risk parity or equal
  risk contribution.
- **Black-Litterman has no views of your own.** Its prior is what you hold
  now and its views are the window's means; saying "I expect gold to earn
  more" is not possible.
- **Costs are one percentage** of what is traded; no spreads, no tax on
  gains. The resampled portfolios are still shown as ranges of weights, not
  as a portfolio to hold.
- **Holdings not held need prices in the ledger:** add the fund or share with
  `finance commodity add` and get its prices with `finance price update`.
  There is no search of funds and no index data; a currency the TCMB tables
  carry is only downloaded when some account uses it.
- **Cash in another unit earns nothing** unless you give a rate with
  `--risk-free`: the interest of a dollar deposit or a gold lease is not
  downloaded. (Lira cash valued in the unit was tried first; it made every
  unit give the portfolios of the lira view, METHOD §32.1.)

### Found while building 05

- **The usual shrinkage target was wrong here.** Shrinking the covariance
  towards equal variances made the dollar look almost three times as risky as
  it was on real prices, because a household's holdings differ a hundredfold
  in variance. The target is now equal correlations, which keeps every
  variance (METHOD §30).
- **A ratio below zero says little,** and with cash at 40 % a year whole
  years pass with every holding under it. The pages say so.
- **Gold is quoted every day,** weekends and local holidays included; a
  market day is now a day on which most holdings are quoted.
- **A holding priced now and then** would have passed for cash, calm as it
  looks; it is left out and named instead.
- **Splits from before a share was held** are kept from the price source, so
  its price history can be followed through them; a real two-for-one split
  was met in the trial.
- **A test depended on the day of the month** (a loan paid out "a month
  before its first installment" lay in the future during the first half of a
  month). It is fixed.
- **In the interface:** the names on the chart of risk and return are placed
  by the page's own code, because points often share a place (least risk and
  risk parity, the best ratio and a single holding); a minus sign now comes
  before the per cent sign in Turkish charts (−%5).
- Carried over from 04c: real phones were not tried (Firefox at a phone's
  width was); the interface cannot be reached from outside the home network,
  on purpose; display settings are shared by all devices; no notifications;
  the computer must be on; a loan's terms and a rule are added and deleted,
  not edited; one household password. From 04b: the interface's Sankey groups
  categories under 2% of the budget as "Other"; Firefox shows month fields as
  text (write `2026-09`); messages from the program's core and the names in a
  ledger are not translated. From 04a: the learned model can suggest an
  income category for a refund; while a background task writes, a change may
  be refused with "the ledger is busy"; transactions with more than two legs
  change only their date, description, payee and note. From 03: dividends are
  booked by hand; TEFAS's new API is undocumented and Yahoo's is unofficial;
  card lists have no balances to check. From 01 and 02: other banks need one
  sample export each; EVDS has not been tried with a real key; bills and
  scheduled transactions; the gold price is the international parity.

## Next steps (proposal for the next version)

1. **What using the interface shows,** on the computer and on the phones:
   pages, words or steps that are missing, slow or unclear in daily use.
2. **06, cash-flow forecasting:** the known flows (salary, bills, loan and
   card installments) and statistical forecasts of the rest, with prediction
   intervals and a backtest of the forecasts.
3. **Bills and scheduled transactions:** confirm a detected recurring payment
   as a bill, get warned when it is late or its amount changes (on the phone
   too).
4. **More in portfolio theory, only if it proves useful:** limits per kind,
   views of your own in Black-Litterman, tax on gains in the costs.
