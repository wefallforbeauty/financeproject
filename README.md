# financeproject 10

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
Sharpe ratios that allows for autocorrelation and heavy tails. **06** looks
ahead: `finance forecast` says how much the cash, checking and foreign
currency accounts will hold on each of the next 90 days, as a range and not a
line. What is known (loan installments, the salary, rent and bills found in
the ledger, the credit cards' statements and the installments billed with
them) falls on its day; the rest is drawn 2,000 times from the weeks that have
passed; and a backtest makes the forecast again from earlier dates, with only
what the ledger held then, to show how often the ranges held. **07** points
at the payments worth a second look: `finance anomalies` lists a subscription
that went up, a bill or a purchase far from what it usually is, an amount
charged twice, a large first payment to somebody new. Each payment is compared
only with the ones before it, and the list is kept short by a number of false
alarms a year that is put up with. **07b** is a second look at all of it before
the scenario engine comes: a transfer that two statements show is booked once
whichever comes first, an amount that can be read two ways is refused, a rent or
a salary keeps its amount until a raise is due, the ranges of the forecast hold
about as often as they say, and the list of unusual payments is about half as
long with nearly the same finds. **08** asks what could come: `finance
scenario` follows the household's cash and net worth month by month, two years
ahead or up to five, through a thousand futures of the markets, each drawn a
year at a time from what prices, the lira, gold and the policy rate did since
2005, and through the same futures with a what-if (the income stops, the dollar
jumps, a loan is taken); `finance stress` puts the household through eight past
crises, each as if it began now, and through every past start; `finance
sensitivity` says which of six uncertain assumptions the outcome depends on
most. All of it describes the past, or what the past suggests; none of it is
advice. **09** turns to the household's own prices and plans:
`finance inflation` weighs the prices of the CPI's thirteen groups by what the
household itself spends, as TurkStat weighs them by what all households spend,
and says how far its inflation is from the CPI's and which groups make the
difference; `finance budget` gives a category an amount a month that follows the
prices of its group, can carry over what is left and counts the payments still
expected this month; `finance goal` keeps amounts to have by a month, in today's
prices, and says what each needs a month and in how many of the futures of 08 it
is reached. **10** puts a week or a month in short, and lets an AI assistant ask
the rest: `finance week` and `finance month` set the spending next to that of an
average week or month in the same prices, with what made the difference, what is
missing or stands out and what comes next; `finance mcp` lets an assistant you
already have (Claude Code, Claude Desktop or another that speaks the Model
Context Protocol) answer questions from the ledger, for reading only; and a
statement of any bank that the assistant reads for you, from a PDF or a photo,
is checked against its own balances and totals and against the text of the PDF,
and waits as a draft until you import it. The program itself calls no AI
service, and everything else in it works without one. What changed in this
version: [UPDATE_LOG.md](UPDATE_LOG.md).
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
  a transfer seen on both accounts' statements is booked once, whichever comes
  first. CSV files with any column layout still work.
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
- **Cash-flow forecast:** the balance of the cash accounts on each of the next
  days (90 by default, up to 366), with 50, 80, 90 and 95 % ranges, the
  lowest point, and the chance of going under an amount you want to keep.
  Loan installments are known to the day. The salary, rent and bills found in
  the ledger (the recurring payments of 01) fall on their usual days, give or
  take the days they have varied by: an amount that stays the same keeps until
  a raise is due, a bill varies as it has, and one that follows the season is
  told from one that does not. A credit card is paid what was bought in its
  statement period, plus the installments billed with it, also those of
  purchases still to come: the statement day is found from the card's own
  payments. Everything else is drawn again, in blocks of consecutive weeks,
  from the past year. Prices rise as they did in the last twelve months, or at
  a rate you give. `finance forecast-backtest` makes the forecast again from
  earlier dates and counts how often the real balance was inside the ranges and
  how far off the middle was, next to a forecast that knows no calendar and next
  to "the balance stays". On 200 made-up households with habits of their own the
  80 % range held the balance in 78 to 83 % of the cases, up to 90 days ahead.
- **Unusual payments:** a fixed amount that changed (a subscription, the rent),
  a bill, a salary or a purchase far from what it usually is, the same amount
  charged twice, a large payment to somebody not paid before or only a few
  times. What is usual is learned from the ledger: for a recurring payment from
  its own series (for a bill with a season, from the same month a year before),
  for a purchase from the last ones at the same shop, in the same prices; it is
  no news when nearly as much was paid there in the past year. How far is far
  follows from a number of false alarms a year (about 3 for the recurring
  payments and 3 for the others; fewer or more if you like). What is too small
  to matter is left out, and a change is told once. The overview says when
  something in the last 30 days stands out.
- **Scenarios:** the household's cash and net worth at the end of every month,
  two years ahead (up to five), in today's prices and also in dollars and grams
  of gold, as ranges over a thousand futures. Each future draws the markets from
  their past a year at a time (prices, the dollar, the euro, gold and the policy
  rate since 2005, as far as they went beyond what was to be expected then)
  around a central path on which prices go on as in the last twelve months and
  the lira keeps its real value, and it draws the household's own flows as the
  forecast does, in its own prices. Deposits and cash earn the policy rate,
  which stays within the real rates of the past; dollars and gold follow their
  path; loans fall as their plans have it; funds and property keep their value
  in today's prices. What-ifs on top, next to the same futures without them: the
  income stops for some months or changes, spending changes, a rent or a salary
  is raised, a payment, a purchase that keeps its value, a new loan, another
  inflation, a jump of the dollar or of gold, another policy rate. **Past
  crises:** the household through eight of them (2006, 2008, 2013, 2016, 2018,
  2020, 2021, 2023), each as if it began next month, and through every past
  start of the same length. **What matters most:** the share of the outcome's
  ups and downs that each of six uncertain assumptions explains, alone and with
  the others (Sobol indices, from 8,192 runs).
- **Your inflation:** the prices of the CPI's thirteen groups of spending (food,
  housing, transport and the others), month by month since 2005, weighed by the
  household's own spending as TurkStat weighs them by everybody's: the
  household's inflation over twelve months next to the CPI's, month by month,
  each group's weight in the household's basket and in the CPI's, and what it
  adds to each. Every expense category gets a group, chosen or guessed from its
  name in English or Turkish; interest, taxes and donations are left out of the
  basket.
- **Budgets:** an amount a month for a category, or for a name above categories
  (all of Food), from a month on. It follows the prices of its group or stays
  fixed in lira, and can carry what is left, or overspent, into the next month.
  Spending counts toward the budget of its deepest category. In the current
  month the recurring payments still expected before its end count too, and a
  budget they would overrun is tight. Suggestions come from the last year's
  spending in today's prices, with carry-over for spending that comes in lumps.
- **Goals:** amounts to have by a month (a holiday, a car), in today's prices,
  met one after another in the order of their months out of the savings or the
  net worth: what is there for each now, what each needs a month to be there in
  time, in how many of the thousand futures of the scenarios it is reached, and
  by when in half of them.
- **A week or a month in short:** what came in and was spent; how that compares
  with the average of the weeks (up to 52) or months (up to 12) before it in the
  same prices, and in how many of them less was spent; the categories that made
  the difference, and who was paid; what was expected and is not in the ledger;
  what stands out; the budgets; and the days ahead, with the lowest the cash is
  likely to get. A past week reads the same whenever it is looked at.
- **An AI assistant of your own, if you want one** (`finance mcp`): eighteen
  tools that read the ledger, its reports, forecasts and scenarios, over the
  Model Context Protocol. The program does the arithmetic and the assistant the
  explaining. It cannot change the ledger, and nothing leaves the computer
  unless you connect an assistant and ask it something.
- **Statements of any bank, read by the assistant:** the lines must lead from
  one printed balance to the next and add up to the printed totals, and the
  PDF's own text is searched for every date and figure. What contradicts the
  statement is sent back to be read again; the rest waits as a draft
  (`finance draft`, or the Import page), with the places to look at marked,
  until you import it.
- **Reports:** a week or a month in short, balance sheet, net worth over time,
  income statement, cash flow statement, Sankey diagram, change in net worth
  split into saving, exchange results and revaluation, household ratios against
  published benchmarks, recurring and upcoming payments, debts, returns, risk,
  concentration, portfolios and their out-of-sample test, the cash forecast and
  its backtest, unusual payments, scenarios with what-ifs, past crises and what
  matters most, your inflation next to the CPI's.
- **Data sources:** the daily exchange rate bulletin of the Central Bank of the
  Republic of Türkiye (TCMB), Frankfurter XAU/USD for gold, the Turkish CPI from
  EVDS3 (with a key) or the TCMB inflation table, the TCMB's policy rate, the
  CPI's groups and their weights from the monthly prices workbook of the
  Ministry of Treasury and Finance, TEFAS for funds, Yahoo Finance for Borsa
  İstanbul shares, and copies of the CPI and its groups, the policy rate and the
  markets month by month since 2005 shipped with the package.
- **Tests:** 774 pytest tests, among them property tests on random ledgers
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
  against a slower written-out version; and the forecast: a card's statement
  day found from its payments (with noise and with installments), statements
  and payment days that follow each other for any day of the month
  (Hypothesis), the scores worked by hand, a plan that is the same when
  everything after its origin is deleted from the ledger, the forecast of the
  demo household against what then happened, and its ranges on made-up
  households with habits of their own; the two sides of a transfer in either
  order; and the unusual payments: Student's t against its tables, closed forms
  and draws, households with planted anomalies and households with none, and a
  ledger looked at month by month against a single look at the end; and the
  scenarios: Sobol indices against the known ones of the Ishigami function, the
  Sobol sequence's spread and its primitive polynomials, each holding moving its
  own way, the what-ifs against figures worked out apart, and the policy rate
  kept within the real rates of the past; and the CPI rebuilt from its thirteen
  groups to the published one, each group's part of a change across a December
  against figures worked out by hand, the ministry's workbook read from a sample
  and refused when its groups do not add up, budgets with carry-over and
  payments still to come worked out by hand, and goals over made-up futures
  whose chances are known; and the summary: differences that add up for any
  spending (Hypothesis), and a past week read in its own time and again months
  later; and the drafts: misreadings planted in made-up statements of four
  layouts, what is refused and what is pointed out; and the assistant's tools:
  their answers against the reports they come from, a ledger file that is the
  same byte for byte after every one of them, and the real command talked to as
  an assistant's program does.

![The interface: the overview of the demo household (made-up household, real exchange rates and gold prices)](docs/interface_overview.png)

![The interface: an import previewed line by line, with the categories still to choose](docs/interface_import.png)

![The interface: where the demo household's September income went, as a Sankey diagram](docs/interface_sankey.png)

![The interface: a loan with its terms, the payment form and the payment plan](docs/interface_loan.png)

![The interface: the demo household's holdings weighed in other ways, with the efficient frontier (made-up household, real exchange rates and gold prices)](docs/interface_frontier.png)

![The interface: the demo household's cash over the 90 days after its year, with the ranges of the forecast (made-up household and prices)](docs/interface_forecast.png)

![The interface: the payments of the demo household's year that stand out, and why (made-up household)](docs/interface_anomalies.png)

![The interface: the demo household's net worth over the two years after its year, with the ranges of a thousand futures and with a what-if (made-up household, real prices of the past)](docs/interface_scenarios.png)

![The interface: the demo household's inflation over twelve months next to the CPI's, and what each group adds (made-up household, real prices of the CPI's groups)](docs/interface_inflation.png)

![The interface: the demo household's budgets of a month, with what each has left (made-up household)](docs/interface_budgets.png)

![The interface: the demo household's goals, with what each needs a month and the chance of reaching it (made-up household, real prices of the past)](docs/interface_goals.png)

![The interface: a week of the demo household in short, against an average one (made-up household)](docs/interface_summary.png)

![The interface: a statement an assistant has read, with the two lines to compare with the PDF marked (made-up statement; their amounts were exchanged on purpose)](docs/interface_draft.png)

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
                            # matplotlib, mcp, pytest, hypothesis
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
| Overview | Net worth in four units and its change since the end of last month; a link to the last week in short; net worth month by month in TRY, real TRY, dollars or grams of gold, also as a table; this and last month's income, spending and savings rate; the payments of the next 30 days; the latest transactions; what needs attention (transactions without a category, payments that stand out, a ledger that differs from the bank, missing or old prices, a statement an assistant has read that waits for you) |
| Transactions | Search by text or amount while typing, filters by account, category and dates. One transaction shows its legs, its installment plan and its history, and can be edited (the date, description, payee and note; for a simple one also the amount, category and account) or deleted. New ones: an expense (also in installments), income, a transfer, buying or selling currency, gold or funds |
| Import | A statement, card list or CSV file is shown line by line before anything is written: what is new, what is in the ledger already, how each line got its category, the balance check. Categories, or the account at the other end of a transfer, can be chosen right there. Every import is recorded and can be undone, all its transactions at once. A statement an AI assistant has read for you waits here as a draft: it opens in the same preview, with what the checks found on top and the lines to compare with the statement marked; the PDF can be given to look its figures up |
| Categorize | The transactions without a category, each with a suggestion from a rule or the learned model (with its probability): save them one by one, accept all confident ones, or make a rule from a line. A transfer between your own accounts is chosen the same way, and joined with the other account's line when the ledger has it. The rules in the order they are tried: add, delete, apply them to the transactions without a category |
| Accounts | Balances by kind, in their own unit and in TRY; a new account or category with its balance today; closing an account |
| Reports | A week or a month in short, the first page: what was spent, against an average one, and what made the difference; what needs a look; the next days; the lists behind them folded under "More details". The balance sheet on any day, with liquidity and each owner's share; the income statement by category and month, with a chart of income and expenses, also in real TRY; the cash flow of the cash, checking and currency accounts; where the money went (a Sankey diagram of a month or a period, also as a table); why net worth changed (saving, exchange results, revaluation), in four units; household ratios against their benchmarks; recurring payments, what falls due in the next 60 days and what should have come but is not entered; the cash forecast: the balance to expect on each of the next days with its ranges, the lowest point, the chance of going under an amount you keep, the months, the payments expected, and a backtest of such forecasts; the payments that stand out, each with the reason and a link to it; scenarios: the cash and net worth at the end of every month for up to five years, with their ranges over a thousand futures and what-ifs folded under "What if" and "More options", next to the same futures without them, the past crises one by one and every past start, and what the outcome depends on most; your inflation: over twelve months next to the CPI's, month by month on a chart, each group's weight in your basket and in the CPI's, its change in prices and what it adds to each, and the group of each category to choose (folded) |
| Budgets | A month's budgets, with the months before and after: what each category has (with what it carried over), has spent and has left, the recurring payments still expected this month, and whether it is ok, tight or over; what was spent without a budget. Folded: setting a budget (following prices or fixed in lira, with carry-over or not, from a month on), suggestions from the last year's spending to take with one click, every budget with its changes, and how budgets work |
| Goals | The savings now, a steady amount a month that reaches every goal, and what the savings grow a month in the middle of the futures; each goal with its month and its amount in today's prices, what is there for it, what it needs a month, the chance of reaching it and the month by which half the futures do. Folded: adding or changing a goal, every goal as it was set, and how it is made |
| Debts | Every debt with its monthly rate, annual cost rate, real rate and what is left to pay in today's money. A loan added from its papers (the rate or the installment; new, taken before the ledger, or already in the ledger), with its payment plan, its payments (also early repayments) and deleting its terms. Card installments by month and each card's balance split; paying several debts off (avalanche or snowball); the annual cost rate of a credit offer; cash or installments |
| Investments | Returns of the portfolio and of each account, time- and money-weighted, in TRY, real TRY, dollars and grams of gold, next to what lira cash earned at the policy rate; volatility, the largest fall, the value at risk with its backtest, correlations; shares by holding, bank and currency, and deposits against the TMSF insurance limit. **Portfolios:** what is held next to equal weights, least risk, the best return for its risk and hierarchical risk parity, on a chart of risk against return above cash with the efficient frontier; the range each holding's mean can lie in and the range of each weight over resampled histories. **Out of sample:** each portfolio chosen from the past only, against equal weights, as a table and one small chart each. Both pages fold the rest away: "More options" (unit, a cap per holding, other estimates of the means, holdings not held, trading costs) and "More details" (equal risk contribution, where each portfolio's risk comes from, the robust test). For every investment account or the ones chosen |
| History | What was edited, recategorized, deleted, imported or undone, newest first |
| Settings | Language (English or Turkish), theme (as the system, light, dark) and number format; updating prices in the background, also from an earlier day; your ledger or the demo household, and building the demo again; backups to make and download; the EVDS key; the desktop shortcut; how to connect an AI assistant; stopping. **Phones and monitor:** the household's password, opening to the home network, pairing and removing devices, the certificate, guest mode |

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

# Daily transactions (amounts may be written 1,234.56 or 1.234,56; 10.000, which can be read two ways, is refused)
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
finance price update                    # TCMB rates, gold, the CPI and its groups, the policy rate, funds, shares; fills in missing days
finance price update --start 2023-11-01 # older prices too (the portfolio reports look back up to three years)
finance config show                     # where the files are
```

Numbers are shown as `1,234.56`. `finance config number-format "1.234,56"`
switches to the Turkish style (in the interface: Settings → Numbers); `1.250`
is then read as 1,250.

`price update` asks each source on its own: one that does not answer is named,
the others are updated, and the next update gets the rest.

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
- **Payments.** The bank account's statement shows a payment of the card too;
  the two lines become one transfer, whichever is imported first. What says that
  a line is a transfer is `--payments-from`, or a rule that points to the other
  account. The line imported second then finds the transfer in the ledger (the
  same amount between the same accounts, within three days) and adds nothing, or
  finds the first line there without a category and completes it. Without
  either, the line waits without a category until the account at its other end
  is chosen in the interface, or a rule added and `finance categorize` run; that
  joins it with the other line.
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

### Importing a statement an assistant has read

The files of other banks have no template yet. An AI assistant you use can read
such a statement, a PDF or a photo, and hand it in once it is connected
([below](#an-ai-assistant)): "Read statement.pdf for me, it belongs to my
savings account." It becomes a draft, and nothing of it is in the ledger until
you import it:

```sh
finance draft list                     # the drafts that wait for you
finance draft show 1                   # what the checks found, and the lines with the categories they would get
finance draft check 1 statement.pdf    # look its dates and figures up in the PDF, if the assistant did not name the file
finance draft import 1                 # into the ledger; --opening for a new account, --payments-from for a card
finance draft discard 1                # delete it
```

- **The figures must add up.** The amounts have to lead from one printed balance
  to the next, and to the printed totals. Lines that do not are refused, with
  the place, and the assistant reads that place again. If the statement is
  printed so, it says so, and you see how much is missing and where.
- **The PDF's own text is searched** for every date and figure. A line whose
  date or description stands next to another amount there is marked, and rows
  that are none of the lines are listed. A scan has no text; then only the
  balances and totals can tell.
- **What you looked at is what you import:** a statement the assistant hands in
  again is a new draft with a new number, and the one before is gone.
- **Categories:** your rules go first, then what the assistant suggests, then
  the learned model.
- **The same line is booked once:** one with the day and the amount of a
  transaction the account already has is that transaction, whoever read it.
- An installment printed with the day of its purchase goes to the month it is
  billed in. A receipt can be a draft of one line.

How well the checks find mistakes is measured with mistakes planted in made-up
statements (`python tests/reading_bench.py`, METHOD §40.5). Where a balance or a
total is printed, every wrong amount and sign was found, and two exchanged
amounts in at least 97 of 100 statements if the PDF has a text. Where none is
printed, a wrong sign is not. Look at the draft before you import it.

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
the model was right 90.8 % of the time; the guesses that reached 80 %
probability, four in five, were right 98.7 % of the time.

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
finance week                            # the last week in short, against an average one; finance week 2026-09-23 for another
finance month                           # the last month in short; finance month 2026-09
finance balance-sheet                   # today's balance sheet; --date, --owner Dad
finance networth --frequency month      # net worth over time in four units; --csv
finance chart                           # networth.png in the output folder
finance income-statement --months 6     # income and expenses by category and month; --real, --depth, --csv
finance cash-flow --months 6            # where the money in the cash accounts came from and went
finance sankey --month 2026-09          # Sankey diagram (PNG)
finance change --month 2026-09          # why net worth changed; --unit real, usd or gold
finance ratios                          # household ratios against benchmarks, over the last twelve whole months
finance recurring                       # subscriptions, bills, rent, salary found in the ledger
finance upcoming --days 30              # payments expected next: recurring, card installments, loan installments
finance forecast                        # the cash on each of the next 90 days, with ranges; --days, --date, --buffer, --inflation
finance forecast --payments             # also the payments and receipts it expects, and each card's statement day
finance forecast-backtest               # how often earlier forecasts held; --days 60, --step 14
finance anomalies                       # the payments of the last 60 days that stand out, and why; --days, --date
finance anomalies --sensitivity low     # a shorter list with fewer false alarms; high: a longer one that misses less
finance scenario                        # cash and net worth for 24 months over 1,000 futures; --months, --buffer, --draws
finance scenario --no-income 6@2027-01 --dollar 30@2027-01
                                        # what if; also --income, --spending, --raise, --pay, --buy, --loan, --inflation, --gold, --rate
finance stress                          # the past crises, each as if it began next month, and every past start
finance sensitivity                     # which assumption the outcome depends on most (Sobol indices)
finance inflation                       # your inflation over 12 months next to the CPI's, and what each group adds; --month
finance basket                          # the group of each expense category and its share of the spending
finance basket set Expenses:Kids 10     # choose a category's group (01 … 13, cpi, none); basket reset gives it back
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

### Budgets and goals

```sh
finance budget                                # this month's budgets: what each has, spent and has left; --month 2026-09
finance budget set Food 8500                  # from this month on, following the prices of food
finance budget set Rent 33000 --fixed --from 2027-01  # fixed in lira, from a later month on
finance budget set Clothing 3000 --carry      # what is left, or overspent, goes into the next month
finance budget list                           # every budget and its changes
finance budget remove Food                    # all of a category's budget
finance budget suggest                        # from the last 12 whole months, in today's prices; --months, --depth 3
finance goal                                  # what each goal has, needs a month, and its chance; --date, --draws
finance goal add "Summer holiday" 90000 --by 2027-07       # in today's prices; the same name changes it
finance goal add "A million" 1000000 --by 2029-12 --worth  # counts the net worth, not the savings
finance goal list                             # every goal as it was set
finance goal remove "Summer holiday"
```

A budget belongs to a category or to a name above categories, and spending
counts toward the deepest one that has a budget: with budgets on Food and on
Food:Restaurants, the restaurants count toward the second. A row from a later
month changes a budget from then on. A goal's amount is in today's prices and
grows with the CPI; the goals take their turn in the order of their months, so
the money of an earlier goal is not counted again for a later one.

### An AI assistant

The ledger can answer to an AI assistant you already have, over the Model
Context Protocol (MCP): how was my last week, why did I spend more in May, would
the money last if the salary stopped for half a year?

```sh
pip install -e ".[mcp]"        # the package it needs; ".[dev]" has it too
finance mcp --setup            # what to paste into Claude Code, Claude Desktop, Cursor or another program
```

Settings → AI assistant shows the same lines. The assistant's program starts
`finance mcp` by itself and ends it; nothing listens on the network. The
assistant gets eighteen tools that read (the overview, accounts, categories, a
search of the transactions, income and spending, net worth and what changed it,
a week or a month in short, payments to come, regular and unusual ones, the
forecast, scenarios, budgets, goals, your inflation, debts, investments), one to
hand in a statement as a draft and one to see the drafts that wait, and three
ready requests: my week, why did this month change, read a statement for me.

- **It only reads.** The ledger is opened for reading at every call; the one
  thing the assistant can hand in is a draft.
- **The figures are the program's.** Sums, averages, differences and simulations
  are worked out here and not by the language model.
- **What it reads goes to the company that runs it**: see
  [Data and privacy](#data-and-privacy) before you connect one. To try it with
  nobody's money, connect it to the demo household: `finance demo` first, then
  `finance -d <path printed by demo> mcp --setup`.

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

### Cash forecast

The demo household's year ends on 30 September 2026. `finance forecast --date
2026-09-30 --buffer 200000` looks 90 days ahead from there, with 200,000 as an
amount to keep:

```
Cash forecast · 2026-09-30 – 2026-12-29 · cash, checking and foreign currency accounts · TRY at the prices of 2026-09-30
Cash on 2026-09-30: 203,993. In 90 days: 222,628 (80 % range 213,657 – 230,761).
┏━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━┓
┃      In ┃ Date       ┃ Expected ┃        80 % range ┃        95 % range ┃
┡━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━┩
│  7 days │ 2026-10-07 │  252,054 │ 251,384 – 253,099 │ 251,186 – 253,535 │
│ 14 days │ 2026-10-14 │  232,631 │ 232,149 – 233,269 │ 231,936 – 233,581 │
│ 30 days │ 2026-10-30 │  198,860 │ 198,396 – 199,444 │ 198,188 – 199,732 │
│ 60 days │ 2026-11-29 │  216,184 │ 210,415 – 221,162 │ 207,995 – 222,962 │
│ 90 days │ 2026-12-29 │  222,628 │ 213,657 – 230,761 │ 208,412 – 234,674 │
└─────────┴────────────┴──────────┴───────────────────┴───────────────────┘
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━┓
┃                            ┃         ┃         ┃  Dec 26 ┃          ┃
┃                            ┃  Oct 26 ┃  Nov 26 ┃    1–29 ┃    Total ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━┩
│   Income received          │  91,116 │  93,245 │  95,349 │  279,709 │
│   Expenses paid            │ -35,912 │ -36,684 │ -37,552 │ -110,149 │
│   Investing (other assets) │ -29,796 │  -8,000 │ -19,079 │  -56,875 │
│   Card payments            │ -24,398 │ -25,414 │ -26,118 │  -75,931 │
│   Loans                    │  -6,112 │  -6,112 │  -6,112 │  -18,337 │
├────────────────────────────┼─────────┼─────────┼─────────┼──────────┤
│ Net change                 │  -5,103 │  17,034 │   6,487 │   18,418 │
│ Cash at the end            │ 198,860 │ 216,184 │ 222,628 │          │
│   80 % range, low          │ 198,396 │ 210,415 │ 213,657 │          │
│   80 % range, high         │ 199,444 │ 221,162 │ 230,761 │          │
└────────────────────────────┴─────────┴─────────┴─────────┴──────────┘
Lowest the cash gets on the way: about 198,859 (80 % range 198,396 – 199,444), most likely around 2026-10-25.
Chance of the cash going under zero at some point: none of the 2,000 futures.
Chance of the cash going under 200,000 at some point: 99.7 %.
Note: USD is held at today's rate.
2,000 futures. What is known falls on its day; the rest is drawn from the past 51 weeks. Prices rise 31.5 % a year (CPI,
12 months to 2026-08). On made-up households of many kinds the ranges held about as often as they say; try them on your
own past with 'finance forecast-backtest'. This describes what the past suggests; it is not advice.
```

The salary, the rent, the loan installment and the card's statement are known
to the day, so for the first month the range is about a thousand lira wide; by
90 days it is 17,000 wide, because what is bought with the card and in other
ways is drawn from the past 51 weeks, and how much a week costs on average is
not known exactly either. The cash goes under 200,000 on the way in nearly every
future (its lowest point, in the last week of October, is just under), and under
zero in none. `--payments` lists what it expects day by
day and what it found of each card: here the statement closes on the last day
of the month and is paid on the 15th, which 11 payments explain exactly.
`finance forecast-backtest` asks how far to trust it, by making the forecast
again at 14 earlier dates, 60 days each, with only what the ledger held then:

```
Forecast backtest · 14 forecasts, 14 days apart, from 2026-01-29 to 2026-07-30, each 60 days ahead · TRY at the prices
of each forecast's day

How often the real balance was inside the range  should be near the heading
┏━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━┳━━━━━━━┳━━━━━━━┳━━━━━━━┓
┃ Days ahead ┃ Compared ┃ 50 % ┃  80 % ┃  90 % ┃  95 % ┃
┡━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━╇━━━━━━━╇━━━━━━━╇━━━━━━━┩
│          7 │       14 │ 71 % │  93 % │ 100 % │ 100 % │
│         14 │       14 │ 57 % │  93 % │ 100 % │ 100 % │
│         30 │       14 │ 71 % │ 100 % │ 100 % │ 100 % │
│         60 │       14 │ 29 % │  64 % │  93 % │  93 % │
│   all days │      840 │ 61 % │  87 % │  96 % │  96 % │
└────────────┴──────────┴──────┴───────┴───────┴───────┘

How far off  TRY; lower is better
┏━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━┓
┃ Days ahead ┃ Forecast error ┃ No calendar ┃ Balance stays ┃ Forecast score ┃ No calendar score ┃
┡━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━┩
│          7 │          1,165 │      26,028 │        27,554 │          6,291 │           114,295 │
│         14 │          1,286 │      49,557 │        44,026 │          6,196 │           141,223 │
│         30 │          1,745 │       4,507 │         4,643 │         10,174 │            25,154 │
│         60 │          6,059 │      17,622 │        16,436 │         23,669 │           116,631 │
│   all days │          2,513 │      28,987 │        29,733 │         11,971 │           123,316 │
└────────────┴────────────────┴─────────────┴───────────────┴────────────────┴───────────────────┘
Error: the average distance of the median from the real balance. Score: the interval score of the four-in-five range
(Gneiting and Raftery 2007), which charges for width and for misses; lower is better. No calendar: the same ranges from
the net flow of any such number of days of the last 180, knowing no payment day. Each forecast used the ledger as it was
then, and nothing after. Intervals that hold less often than their heading are too narrow: take them as a floor on the
uncertainty.
```

Over all 840 days the real balance was inside the four ranges 61, 87, 96 and
96 % of the time (the headings say 50, 80, 90 and 95), and the middle of the
forecast was off by 2,513 on average, against 28,987 for a forecast that knows
no payment day and 29,733 for "the balance stays". A row of the table says less
than it seems: 14 forecasts 14 days apart overlap, and this is one household.
So `tests/forecast_bench.py` stands in 200 made-up households on six days each:
every one has habits of its own (when the salary rises, a rent or none, the
card, installments, bills with a season, savings, what nobody planned), all
of them follow the published prices for three years, and what came after is
known (METHOD §33.8):

| Days ahead | 50 % | 80 % | 90 % | 95 % |
|---|---|---|---|---|
| 7 | 54 % | 83 % | 90 % | 92 % |
| 14 | 53 % | 82 % | 89 % | 93 % |
| 30 | 53 % | 78 % | 87 % | 92 % |
| 60 | 55 % | 80 % | 87 % | 91 % |
| 90 | 51 % | 79 % | 88 % | 92 % |

The ranges hold about as often as they say, the widest ones a little less often:
what comes once a year has often not been seen yet. (In 07 the 80 % range held
in 74 % of the cases a week ahead and in 60 % at 90 days.) On a ledger of your
own `finance forecast-backtest` gives the table above it.

### Unusual payments

The same household, the whole year: `finance anomalies --date 2026-09-30
--days 365`

```
                                       Unusual payments, 2025-10-01 – 2026-09-30
┏━━━━━━━━━━━━┳━━━━━┳━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Date       ┃   # ┃ Payee           ┃         Amount ┃ Why                                                            ┃
┡━━━━━━━━━━━━╇━━━━━╇━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 2026-05-22 │ 191 │ APPLIANCE STORE │ -28,593.43 TRY │ New payee, large                                               │
│            │     │                 │                │ First payment to this payee: 51 % of a month's spending, 13.6× │
│            │     │                 │                │ the usual one-off payment (2,101.00).                          │
│ 2026-04-12 │ 168 │ GAS COMPANY     │    -600.76 TRY │ Far from its usual                                             │
│            │     │                 │                │ 16 % of what to expect from its earlier payments (3,864.73).   │
│ 2026-04-07 │ 165 │ VIDEO STREAMING │    -279.99 TRY │ Amount changed                                                 │
│            │     │                 │                │ It was 229.99 the last 6 times; now 279.99 (+22 %).            │
└────────────┴─────┴─────────────────┴────────────────┴────────────────────────────────────────────────────────────────┘
211 payments looked at, 82 of them compared with earlier ones; differences under 56 TRY are left out.
At this sensitivity about 3 false alarms a year are accepted for recurring payments, and as many for the others; amounts
that vary wildly give more.
```

The first is a warning and the other two are news. The subscription did go up.
The gas bill fell because the heating season ended: the ledger has only one
winter and cannot know that yet. With a second year the bill is compared with
the same month a year before, and its April no longer stands out.

How well this works can only be measured where the unusual payments are known,
so `tests/anomaly_bench.py` plants them in forty made-up households of three
years (110 purchases a month at forty shops; METHOD §34.10):

| | `low` | `normal` | `high` |
|---|---|---|---|
| **False alarms a year** in households with nothing unusual | 1.5 | 3.2 | 8.2 |
| … when the amounts vary more wildly than assumed | 6.2 | 8.8 | 14.2 |
| … when five shops see a big basket once a month | 2.6 | 4.0 | 8.5 |
| **Found:** a bill twice what it would have been | 67 % | 74 % | 88 % |
| … three times | 96 % | 98 % | 98 % |
| … a third | 83 % | 100 % | 100 % |
| a purchase three times what it would have been | 7 % | 12 % | 24 % |
| … five times | 28 % | 41 % | 61 % |
| … ten times | 75 % | 86 % | 96 % |
| a purchase charged twice | 80 % | 93 % | 98 % |

A bill that triples is found; a purchase that triples mostly is not, because
purchases at one shop differ by that much anyway. The second row is the one to
remember on a real ledger, where it has not been tried yet.

### Scenarios

The same household, two years from the end of its year: `finance scenario
--date 2026-09-30 --buffer 200000`

```
Scenario · 2026-09-30 – 2028-09-30 · 1,000 futures · cash and net worth in TRY at the prices of 2026-09-30
On 2026-09-30: cash 203,993, net worth 689,778.
┏━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━┓
┃ Month  ┃    Cash ┃        80 % range ┃ Net worth ┃            80 % range ┃ In USD ┃ Gold g ┃
┡━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━┩
│ Oct 26 │ 200,163 │ 194,613 – 205,989 │   723,547 │     707,289 – 739,622 │ 15,841 │    160 │
│ Dec 26 │ 226,389 │ 212,038 – 241,890 │   789,120 │     760,104 – 820,975 │ 17,235 │    172 │
│ Mar 27 │ 261,199 │ 229,984 – 291,159 │   889,924 │     839,034 – 942,797 │ 19,345 │    191 │
│ Jun 27 │ 295,787 │ 241,625 – 343,647 │   990,310 │   910,333 – 1,065,928 │ 21,341 │    208 │
│ Sep 27 │ 340,924 │ 268,922 – 407,021 │ 1,089,732 │   983,099 – 1,187,597 │ 23,238 │    224 │
│ Dec 27 │ 377,113 │ 287,655 – 462,793 │ 1,186,892 │ 1,060,761 – 1,311,348 │ 25,221 │    242 │
│ Mar 28 │ 426,722 │ 319,691 – 534,355 │ 1,284,399 │ 1,133,801 – 1,439,789 │ 27,198 │    257 │
│ Jun 28 │ 464,939 │ 337,234 – 592,026 │ 1,386,951 │ 1,212,212 – 1,570,250 │ 29,248 │    280 │
│ Sep 28 │ 511,767 │ 368,967 – 665,554 │ 1,486,959 │ 1,287,071 – 1,689,888 │ 31,196 │    295 │
└────────┴─────────┴───────────────────┴───────────┴───────────────────────┴────────┴────────┘
Net worth at the end: 1,486,959 (80 % range 1,287,071 – 1,689,888; 90 % 1,226,969 – 1,748,843).
If the markets went exactly as expected: 1,478,713. In dollars 31,196, in grams of gold 295 (medians).
Lowest the cash gets on the way: about 199,962 (80 % range 193,209 – 205,823). Chance of it going under 200,000 at some
point: 50.3 %.
Note: Funds, shares, pensions, property and vehicles keep their value in today's prices: their own ups and downs are not
modeled.
Note: Time deposits earn the policy rate here, before tax. If the ledger books their interest into a cash account, that
interest is in the flows as well and is counted twice.
Prices rise 31.5 % a year as expected, and as much more or less as they did in the past years drawn (259 months to
2026-08); the dollar and the euro keep their real value, gold its value in dollars, the policy rate (37.0 %) stays, but
for what those years did beyond what was expected then. 'finance stress' shows the past crises one by one, 'finance
sensitivity' what the outcome depends on most. This describes what the past suggests; it is not advice.
```

Every amount is in lira of 30 September 2026, so that a figure two years away
can be set next to one of today. In the middle of the thousand futures the net
worth more than doubles, from 689,778 to 1,486,959, most of it from what the
household saves; four futures in five end between 1,287,071 and 1,689,888. The
cash is known closely for the first months, when the salary, the rent, the
card's statements and the loan's installments are all on the calendar, and less
closely the further away, as what is bought without a schedule and the markets
are drawn. Its lowest point is in October, about 200,000, under it in half of
the futures. What if the income stopped for six months from January, and the
dollar cost 30 % more in the same month? `finance scenario --date 2026-09-30
--no-income 6@2027-01 --dollar 30@2027-01` (without the notes):

```
Scenario · 2026-09-30 – 2028-09-30 · 1,000 futures · cash and net worth in TRY at the prices of 2026-09-30
On 2026-09-30: cash 203,993, net worth 689,778.
What if: the dollar and the euro cost 30 % more in 2027-01; the income stops for 6 months from 2027-01.
┏━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━┓
┃ Month  ┃     Cash ┃          80 % range ┃ Net worth ┃          80 % range ┃   Without ┃ In USD ┃ Gold g ┃
┡━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━┩
│ Oct 26 │  200,163 │   194,613 – 205,989 │   723,547 │   707,289 – 739,622 │   723,547 │ 15,841 │    160 │
│ Dec 26 │  226,389 │   212,038 – 241,890 │   789,120 │   760,104 – 820,975 │   789,120 │ 17,235 │    172 │
│ Mar 27 │   23,072 │    -12,520 – 61,167 │   700,491 │   636,553 – 766,489 │   889,924 │ 11,597 │    116 │
│ Jun 27 │ -222,393 │ -285,207 – -163,072 │   520,851 │   420,706 – 612,881 │   990,310 │  8,543 │     84 │
│ Sep 27 │ -186,940 │ -268,858 – -106,952 │   616,629 │   487,255 – 720,699 │ 1,089,732 │ 10,011 │     97 │
│ Dec 27 │ -160,228 │  -258,031 – -58,001 │   704,118 │   565,269 – 834,096 │ 1,186,892 │ 11,433 │    110 │
│ Mar 28 │ -121,439 │    -236,177 – 3,035 │   790,467 │   640,287 – 956,269 │ 1,284,399 │ 12,887 │    122 │
│ Jun 28 │  -92,216 │   -229,436 – 56,695 │   880,058 │ 709,001 – 1,071,131 │ 1,386,951 │ 14,213 │    136 │
│ Sep 28 │  -52,527 │  -210,128 – 107,747 │   976,014 │ 776,146 – 1,196,761 │ 1,486,959 │ 15,652 │    149 │
└────────┴──────────┴─────────────────────┴───────────┴─────────────────────┴───────────┴────────┴────────┘
Net worth at the end: 976,014 (80 % range 776,146 – 1,196,761; 90 % 727,465 – 1,245,281); without the what-if 1,486,959.
If the markets went exactly as expected: 928,883. In dollars 15,652, in grams of gold 149 (medians).
Lowest the cash gets on the way: about -225,716 (80 % range -302,209 – -165,402). Chance of it going under zero at some
point: all of the 1,000 futures (without the what-if none of the 1,000 futures).
```

In the middle of the futures the two together leave the net worth about 510,000
lower at the end, in today's prices. On the expected path the six months without
income alone cost 634,188, the income that did not come and what it would have
earned, and the jump of the dollar alone adds 84,357, 30 % of what the dollars
and the gold are worth at the end. The cash goes under zero by the summer of
2027 in every future, and in more than half of them it is still under zero two
years on: the program does not sell the dollars or the gold to cover it (they
are still there), it lets the cash run into debt at the policy rate. "Without"
is the same thousand futures with no what-if. `finance stress --date
2026-09-30` puts the household through the past crises, each as if it began in
October 2026:

```
Stress test · 2026-09-30 – 2028-09-30 · net worth and cash in TRY at the prices of 2026-09-30
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━┓
┃ As if it were                              ┃ Dollar ┃ Prices ┃ Lowest cash ┃ Net worth at the end ┃ Against expected ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━┩
│ as expected                                │   66 % │   73 % │     200,084 │            1,478,713 │                  │
│ March 2020: the pandemic                   │  201 % │  150 % │     206,608 │            1,380,095 │          -98,619 │
│ July 2016: the coup attempt                │  155 % │   96 % │     205,871 │            1,459,462 │          -19,251 │
│ September 2021: the rate cuts              │  465 % │  262 % │     208,679 │            1,470,754 │           -7,959 │
│ May 2006: the sell-off of emerging markets │   96 % │   73 % │     224,912 │            1,471,682 │           -7,031 │
│ May 2013: the taper tantrum                │  159 % │   87 % │     206,648 │            1,534,939 │           56,226 │
│ September 2008: the global financial       │  144 % │   56 % │     206,127 │            1,561,516 │           82,803 │
│ crisis                                     │        │        │             │                      │                  │
│ May 2018: the currency crisis              │  143 % │   93 % │     210,442 │            1,685,095 │          206,382 │
│ June 2023: the turn of policy              │  121 % │  118 % │     222,234 │            1,873,895 │          395,182 │
└────────────────────────────────────────────┴────────┴────────┴─────────────┴──────────────────────┴──────────────────┘
Every past start from 2006-02 to 2024-09 (224 of them): net worth at the end from 1,080,882 (as if from 2020-12) to
1,944,337 (from 2023-04); 80 % of them 1,309,973 – 1,711,544, half below 1,495,653. Lowest cash on the way: 179,463 at
worst.
Note: Funds, shares, pensions, property and vehicles keep their value in today's prices: their own ups and downs are not
modeled.
Note: Time deposits earn the policy rate here, before tax. If the ledger books their interest into a cash account, that
interest is in the flows as well and is counted twice.
Dollar, prices: how much more they cost at the end than now. A crisis is added to what is expected now: one that came
when prices rose slowly is as much faster now as it was then. The past is no forecast; it shows what has happened. Not
advice.
```

A crisis is what it did beyond what was expected then, added to what is expected
now. The pandemic is the worst for this household, 98,619 under what is expected:
prices rose faster, and its lira in cash and in the deposit lost more than its
dollars and gold gained. In the rate cuts of 2021 the dollar ended up costing
465 % more and prices 262 % more, and the household ends near where it would
have: the dollars and the gold gained about 290,000 in today's prices, and the
lira lost about as much at a rate far under prices. The turn of policy in 2023 is
the best: gold rose more than prices, and the rate stayed above them. Over every
past start of two years the end lies between 1,080,882 and 1,944,337.
`finance sensitivity --date 2026-09-30` asks which of the uncertain assumptions
the outcome depends on most:

```
What matters most · 2026-09-30 – 2028-09-30 · 8,192 runs · TRY at the prices of 2026-09-30

Net worth on 2028-09-30  1,511,461 on average, give or take 185,480
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━┳━━━━━━━━━━━━━━━━━━┓
┃ Assumption                    ┃       Beyond expected, 90 % of the past ┃ Alone ┃  With the others ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━╇━━━━━━━━━━━━━━━━━━┩
│ Dollar and euro beyond prices │                    -21 % to 34 % a year │  31 % │ 33 % (31 %–36 %) │
│ Spending without a schedule   │                           -23 % to 31 % │  29 % │ 29 % (27 %–32 %) │
│ Gold in dollars               │                    -29 % to 47 % a year │  20 % │ 22 % (21 %–24 %) │
│ Inflation                     │                     -6 % to 35 % a year │   9 % │ 11 % (10 %–12 %) │
│ Policy rate                   │         -10 % to 36 % points by the end │   5 % │    7 % (6 %–7 %) │
│ Raises                        │ the smallest to the largest of the past │   0 % │    0 % (0 %–0 %) │
└───────────────────────────────┴─────────────────────────────────────────┴───────┴──────────────────┘

Lowest cash on the way  200,082 on average, give or take 4,024
It hardly depends on these assumptions: none of them moves it by much.
Note: Funds, shares, pensions, property and vehicles keep their value in today's prices: their own ups and downs are not
modeled.
Note: Time deposits earn the policy rate here, before tax. If the ledger books their interest into a cash account, that
interest is in the flows as well and is counted twice.
Alone: the share of the outcome's ups and downs that knowing this one assumption would take away. With the others: the
share it has a part in, alone or together with others (Sobol indices; Saltelli et al. 2010, Jansen 1999). The
assumptions are drawn independently of each other, which the past markets were not: in a crisis they go together, as
'finance stress' shows. Not advice.
```

Of the ups and downs of the net worth in two years a third comes from what the
dollar does beyond prices, nearly as much from what is spent without a schedule,
a fifth from gold, a tenth from inflation and a little from the policy rate. The
raises do not matter here, because the demo's rent and salary follow prices
every month. The shares alone add up to nearly one, so the assumptions hardly act
together. The lowest cash moves by a few thousand lira whatever they are, and the
command says so instead of giving shares of so little.

How far to trust the ranges of the markets: `tests/scenario_bench.py` stands on
every month since 2010, with only the history before it, and counts how often
what prices, the dollar and gold in lira did came inside the 80 % range of the
paths (METHOD §35.10):

| Months ahead | 6 | 12 | 24 | 36 | 60 |
|---|---|---|---|---|---|
| Prices | 65 % | 56 % | 56 % | 59 % | 51 % |
| The dollar | 87 % | 85 % | 72 % | 72 % | 68 % |
| Gold in lira | 88 % | 86 % | 81 % | 68 % | 31 % |

A year ahead the ranges of the dollar and gold hold about as often as they say.
Those of prices held as often until 2020; the inflation of 2021 to 2024 was new
to the history before it, and from those years on they held far less often. Five
years ahead all of them are too narrow, gold's most: it rose 11 % a year in
dollars, and the central path takes 2 %. Take the ranges as a floor on the
uncertainty, the more so the further away.

### Your inflation

`finance inflation --months 6` on the demo household of a year
(`finance demo --synthetic --start 2025-10-01 --end 2026-09-30`), with the
prices of the groups shipped with this version (to November 2026):

```text
Your inflation over the 12 months to November 2026: 33.9 %; the CPI's 30.1 % (+3.9 points)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━┓
┃ Group                      ┃ Your weight ┃ CPI's weight ┃ Prices ┃ Your part ┃ CPI's part ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━┩
│ 01 Food                    │      11.5 % │       24.4 % │ 31.5 % │       3.6 │        7.6 │
│ 02 Alcohol and tobacco     │       0.0 % │        2.8 % │ 25.7 % │       0.0 │        0.7 │
│ 03 Clothing                │       5.9 % │        7.9 % │ 13.5 % │       0.8 │        1.2 │
│ 04 Housing and utilities   │      55.0 % │       11.4 % │ 39.8 % │      21.9 │        4.6 │
│ 05 Furnishings             │       9.5 % │        7.9 % │ 22.3 % │       2.1 │        1.7 │
│ 06 Health                  │       3.3 % │        2.8 % │ 42.5 % │       1.4 │        1.2 │
│ 07 Transport               │       2.2 % │       16.6 % │ 35.0 % │       0.8 │        5.9 │
│ 08 Communication           │       7.6 % │        3.1 % │ 25.8 % │       1.9 │        0.8 │
│ 09 Recreation              │       0.6 % │        4.3 % │ 22.1 % │       0.1 │        0.9 │
│ 10 Education               │       0.0 % │        2.0 % │ 48.4 % │       0.0 │        1.0 │
│ 11 Restaurants and hotels  │       2.4 % │       11.1 % │ 27.8 % │       0.7 │        3.0 │
│ 12 Insurance and finance   │       0.0 % │        1.1 % │ 31.5 % │       0.0 │        0.4 │
│ 13 Personal care and other │       0.0 % │        4.5 % │ 20.8 % │       0.0 │        0.9 │
│ With the CPI               │       1.9 % │            — │ 30.1 % │       0.6 │          — │
├────────────────────────────┼─────────────┼──────────────┼────────┼───────────┼────────────┤
│ Total                      │     100.0 % │      100.0 % │        │      33.9 │       30.1 │
└────────────────────────────┴─────────────┴──────────────┴────────┴───────────┴────────────┘
┏━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━━━━┓
┃ Month            ┃  Yours ┃    CPI ┃ Gap, points ┃
┡━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━━━━┩
│ June 2026 *      │ 36.8 % │ 32.1 % │        +4.7 │
│ July 2026 *      │ 35.0 % │ 31.7 % │        +3.3 │
│ August 2026 *    │ 34.5 % │ 31.5 % │        +3.0 │
│ September 2026 * │ 33.9 % │ 29.7 % │        +4.2 │
│ October 2026     │ 33.9 % │ 29.8 % │        +4.2 │
│ November 2026    │ 33.9 % │ 30.1 % │        +3.9 │
└──────────────────┴────────┴────────┴─────────────┘
Note: Your weights are your spending of 2025-10 – 2026-09 (12 months): the ledger does not hold all of the year
before.
Note: Before 2025-10 the ledger has no spending: there your basket is priced back over the months before it.
Note: 3.3 % of the spending is left out of the basket: interest, taxes, money given away (the categories whose group
is 'Not in the basket').
Note: 1.8 % of the spending is in categories whose group could not be told from their names, spending without a
category included: it moves with the CPI as a whole. Choose their groups to price it better.
* Over months before the ledger's first: your basket priced back. Weights: shares of spending carried to the prices
of the December before; the index is chained every December, as TÜİK's (docs/METHOD.md §36). Prices: the change of
the group's prices over the 12 months. Parts: points of the change, adding up to it. Prices of the groups: TÜİK,
through the Ministry of Treasury and Finance (the copy shipped with the program), to 2026-11. See the categories:
finance basket.
```

Half of the demo household's basket is its rent, and the prices of housing rose
39.8 % over the year, more than those of any other group but health and
education: housing alone adds 21.9 of its 33.9 points, and its inflation is 3.9
points above the CPI's. Food, the CPI's largest group, weighs less than half as
much in its basket. The months marked * reach back before the ledger, where its
basket is priced back. `finance basket` shows how each category got its group:

```text
Your basket of 2026 · spending of 2025-10 – 2026-09 (12 months)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━┓
┃ Category                   ┃ Group                     ┃ How           ┃      Spent ┃   Share ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━┩
│ Expenses:Rent              │ 04 Housing and utilities  │ from its name │ 340,418.53 │  48.8 % │
│ Expenses:Food:Groceries    │ 01 Food                   │ from its name │  78,688.80 │  11.3 % │
│ Expenses:Home              │ 05 Furnishings            │ from its name │  61,576.09 │   8.8 % │
│ Expenses:Electronics       │ 08 Communication          │ from its name │  36,931.62 │   5.3 % │
│ Expenses:Clothing          │ 03 Clothing               │ from its name │  35,187.92 │   5.0 % │
│ Expenses:Health            │ 06 Health                 │ from its name │  23,876.66 │   3.4 % │
│ Expenses:Interest and Fees │ Not in the basket         │ from its name │  23,174.98 │   3.3 % │
│ Expenses:Bills:Natural Gas │ 04 Housing and utilities  │ from its name │  20,080.99 │   2.9 % │
│ Expenses:Food:Restaurants  │ 11 Restaurants and hotels │ from its name │  16,179.27 │   2.3 % │
│ Expenses:Bills:Electricity │ 04 Housing and utilities  │ from its name │  16,117.53 │   2.3 % │
│ Expenses:Transport         │ 07 Transport              │ from its name │  14,930.10 │   2.1 % │
│ Expenses:Uncategorized     │ With the CPI              │ not known     │  12,479.00 │   1.8 % │
│ Expenses:Bills:Internet    │ 08 Communication          │ from its name │   7,788.00 │   1.1 % │
│ Expenses:Bills:Phone       │ 08 Communication          │ from its name │   5,376.68 │   0.8 % │
│ Expenses:Subscriptions     │ 09 Recreation             │ from its name │   4,259.76 │   0.6 % │
├────────────────────────────┼───────────────────────────┼───────────────┼────────────┼─────────┤
│ Total                      │                           │               │ 697,065.93 │ 100.0 % │
└────────────────────────────┴───────────────────────────┴───────────────┴────────────┴─────────┘
Change one: finance basket set CATEGORY GROUP, the group as 01 Food, 02 Alcohol and tobacco, 03 Clothing, 04 Housing
and utilities, 05 Furnishings, 06 Health, 07 Transport, 08 Communication, 09 Recreation, 10 Education, 11
Restaurants and hotels, 12 Insurance and finance, 13 Personal care and other, cpi, none ('cpi': moves with the CPI
as a whole; 'none': not in the basket). Its subcategories follow it.
```

### Budgets

The demo household has budgets from its first month, each following the prices
of its group: food 6,000 a month and transport 1,100, and with carry-over
restaurants 1,200, bills 3,700 and clothing 2,800.
`finance budget --month 2026-09`:

```text
Budgets · September 2026
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━┳━━━━━━━┳━━━━━━━━┳━━━━━━━━┓
┃ Category                  ┃ Budget ┃ Carried ┃ Spent ┃   Left ┃ Status ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━╇━━━━━━━╇━━━━━━━━╇━━━━━━━━┩
│ Expenses:Food             │  7,406 │         │ 2,436 │  4,970 │ ok     │
│ Expenses:Bills            │  4,680 │    -448 │ 3,316 │    916 │ ok     │
│ Expenses:Food:Restaurants │  1,534 │   2,144 │ 3,404 │    273 │ ok     │
│ Expenses:Transport        │  1,470 │         │     0 │  1,470 │ ok     │
│ Expenses:Clothing         │  2,820 │  -5,320 │     0 │ -2,500 │ over   │
├───────────────────────────┼────────┼─────────┼───────┼────────┼────────┤
│ Total                     │ 17,910 │  -3,624 │ 9,156 │  5,130 │        │
└───────────────────────────┴────────┴─────────┴───────┴────────┴────────┘
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┓
┃ Without a budget           ┃  Spent ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━┩
│ Expenses:Rent              │ 31,742 │
│ Expenses:Uncategorized     │ 10,458 │
│ Expenses:Home              │  4,544 │
│ Expenses:Interest and Fees │  1,278 │
│ Expenses:Subscriptions     │    380 │
└────────────────────────────┴────────┘
A budget follows the prices of its category's group of the CPI (finance basket), held at 2026-11, unless it is
fixed. Spending counts toward the budget of its deepest category that has one. docs/METHOD.md §37.
```

Food's 6,000 of October 2025 is 7,406 in September 2026, as food prices rose.
The restaurants spent more than their month's budget, and what they carried over
from the months before covers it. Clothing is over: carry-over remembers what
was overspent, April's 9,532 above all, and the months since have not made it
up. In the current month the recurring payments still expected before its end
count too, and a budget they would overrun is *tight*.

`finance budget suggest` takes the last twelve whole months, in today's prices:

```text
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━┓
┃ Category                   ┃ Average ┃ Typical ┃   Months ┃ Suggested ┃            ┃   Now ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━┩
│ Expenses:Rent              │  34,504 │  34,486 │ 12 of 12 │    35,000 │            │       │
│ Expenses:Food              │   9,058 │  10,194 │ 12 of 12 │     9,100 │            │ 7,837 │
│ Expenses:Home              │   5,658 │   3,101 │  9 of 12 │     5,700 │            │       │
│ Expenses:Bills             │   4,837 │   3,596 │ 12 of 12 │     4,900 │            │ 4,854 │
│ Expenses:Electronics       │   3,773 │       0 │  1 of 12 │     3,800 │ carry over │       │
│ Expenses:Clothing          │   3,444 │   4,200 │  8 of 12 │     3,500 │            │ 3,201 │
│ Expenses:Interest and Fees │   2,287 │   2,247 │ 12 of 12 │     2,300 │            │       │
│ Expenses:Health            │   2,270 │   2,114 │  9 of 12 │     2,300 │            │       │
│ Expenses:Transport         │   1,532 │   1,535 │ 10 of 12 │     1,600 │            │ 1,511 │
│ Expenses:Subscriptions     │     394 │     398 │ 12 of 12 │       400 │            │       │
└────────────────────────────┴─────────┴─────────┴──────────┴───────────┴────────────┴───────┘
A month's spending in today's prices of the category's group. Typical: the median month. Months: those with
spending, of the whole months looked at. Suggested: the average rounded up, so that a year of budgets covers a year
of spending. Spending that comes in lumps (the typical month under half the average) is best budgeted with --carry.
Now: this month's budget, without what it carried. Set one: finance budget set CATEGORY AMOUNT.
```

The suggestion is the average month rounded up, so that a year of such budgets
covers a year of the same spending; "Now" is this month's budget, in this
month's prices. Electronics spent once in the year, a purchase in installments
that counts in full in its month: a budget for it is best kept with carry-over,
so that the months without spending save for the month with it.

### Goals

The demo household has two goals, set on its last day: a summer holiday of
90,000 by April 2027 and a new car of 1,300,000 by September 2028
(`finance goal add "New car" 1300000 --by 2028-09`).
`finance goal --date 2026-09-30`:

```text
Goals · 2026-09-30 · savings 636,851 TRY, net worth 689,778 TRY
┏━━━━━━━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━┳━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━┓
┃ Goal           ┃ By      ┃    Amount ┃ There now ┃       ┃ A month ┃ Chance ┃ Half reach it by ┃          ┃
┡━━━━━━━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━╇━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━┩
│ Summer holiday │ 2027-04 │    90,000 │    90,000 │ 100 % │       0 │  100 % │ 2027-04          │ likely   │
│ New car        │ 2028-09 │ 1,300,000 │   546,851 │ 42 %  │  31,381 │   51 % │ 2028-09          │ possible │
└────────────────┴─────────┴───────────┴───────────┴───────┴─────────┴────────┴──────────────────┴──────────┘
A steady 31,381 a month in today's prices reaches every goal by its month. In the middle of the 1,000 futures
savings grow 32,359 a month, to 2029-09.
Amounts are in today's prices: they grow with the CPI from the day they were set. Goals are reached in the order of
their months: the money of an earlier goal is not counted again for a later one. Savings: cash, deposits, foreign
currency, gold, funds and shares, less the debt of cards and overdrafts. The futures are those of finance scenario.
docs/METHOD.md §38.
```

The savings cover the holiday now; what is left of them, 546,851, is 42 % of the
car. Reaching it by September 2028 takes 31,381 a month in today's prices, and
in the middle of the futures the savings grow about as much, 32,359 a month: the
car is reached in about half of them. At 1,100,000 it would need 23,048 a month
and be reached in 90 % of the futures; at 1,500,000, 39,715 and 15 %. Looked at
from a day long after the ledger's last transaction, the futures do not know
what came in since and the savings fall in them; the command warns of an old
ledger. Hence `--date` here, as for the scenarios.

### A week in short

The same household, the week of a Wednesday: `finance week 2026-09-23`

```text
The week of 2026-09-21 – 2026-09-27
Spent      2,554.44 TRY  2,554.44 everyday, 0.00 regular
Came in        0.00 TRY
Cash        203,013 TRY  from 204,519
Net worth   681,452 TRY  +726: saved -2,554, prices +3,281

Everyday spending: 2,554 TRY, 3,545 less than in an average week (6,100 over the last 50, in today's prices with the CPI
to 2026-09); less than in 39 of the 50.
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━┓
┃ What made the difference  ┃ This week ┃ Average week ┃ Difference ┃ Mostly                ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━┩
│ Expenses:Food:Groceries   │         0 │        1,714 │     -1,714 │                       │
│ Expenses:Home             │     2,554 │        1,293 │     +1,261 │ FURNITURE STORE 2,554 │
│ Expenses:Electronics      │         0 │          919 │       -919 │                       │
│ Expenses:Clothing         │         0 │          763 │       -763 │                       │
│ Expenses:Health           │         0 │          525 │       -525 │                       │
│ Expenses:Food:Restaurants │         0 │          357 │       -357 │                       │
│ 2 more                    │         0 │          530 │       -530 │                       │
└───────────────────────────┴───────────┴──────────────┴────────────┴───────────────────────┘
Budgets of September 2026, to 2026-09-27
  Expenses:Clothing: over by 2,500, 2,500 of it from the months before
The next 7 days
  2026-09-28  Time deposit interest  +6,427.00 TRY monthly, about
  2026-10-01  SAMPLE EMPLOYER LTD  +87,257.41 TRY monthly, about
  2026-10-01  Card installments (Sample Card)  -3,177.04 TRY due this month
  2026-10-03  Landlord  -31,163.36 TRY monthly, about
Cash is likely to be lowest around 2026-10-27 in the next 30 days, at about 198,347 TRY (80 % range 196,052 – 199,989).
```

The rent, the bills and the loan are left out of the comparison of a week, for
each falls into one week of the month; a month is compared by all of its
spending. The average of 6,100 is not a typical week: a few large purchases lift
it, and most weeks are below it. So the count beside it says more: less was
spent than in 39 of the 50 weeks before. In made-up households that go on as
before, a week is among the dearest tenth about as often as chance would have it
(10.2 % of the time against 9.5 %). If earlier spending were taken as it was
paid, and not in today's prices, a month would be among them twice as often as
that (METHOD §39.6).

### A question to an assistant

"What made May 2026 dearer than my average month? Keep it short." Asked of the
same household through Claude Code with its smallest model (Claude Haiku 5.5),
which looked at the month in short and at income and spending by month:

> May 2026 spending was 82,724 against an average of 64,435, so about 18,300
> more. Almost all of that is one purchase:
>
> - **Home: +30,411.** A 28,593 payment to APPLIANCE STORE on 22 May, the first
>   time you've paid that shop, plus 4,932 at HOME DECOR.
> - **Groceries: +4,906.** Greengrocer and discount market, 11,567 in total
>   against about 6,661 usually.
>
> Partly offsetting that, you spent nothing on electronics (usually about
> 7,200), clothing (about 4,000), restaurants (about 1,500) or transport (about
> 1,400) this month, and the gas bill was low at 624.
>
> Savings were 6,928 for the month, about 7% of income.

The amounts are the program's, some of them rounded. The share in the last line
is the model's own, and it should say about 8 % (7.7): the month in short did
not have that share yet, and does now. That is why the tools hand figures over
ready-made, and why the pages show the same ones to compare with.

## Layout

| Module | Contents |
|---|---|
| `financeproject/core/` | Pure calculations, no database or network: amounts (`money`), dates, text folding, account kinds (`kinds`), the price book (`prices`), CPI (`inflation`), valuation (`valuation`), the split of a change in value (`decompose`), recurring series (`recurring`), loans and the annual cost rate (`loans`), returns (`returns`), risk (`risk`), cash at a rate that changes (`rates`), portfolio theory with its optimizer (`portfolio`), the mathematics of the cash forecast: scheduled flows, card statements, blocks of weeks, scores (`forecast`), that of the unusual payments (`anomaly`), the paths of the markets, the household along them and Sobol indices (`scenario`), the CPI's groups, their chaining and each group's part of a change (`coicop`), a period against the ones before it (`compare`), a statement's lines against its balances and totals (`reading`), HTML tables (`htmltable`) |
| `financeproject/ledger/` | SQLAlchemy models, database and backups, accounts, transaction rules, splits and edits (`transactions`), the change history (`history`), installments, loans and their payments (`loans`), balance queries and the transaction search (`queries`) |
| `financeproject/prices/` | Clients for the TCMB XML, Frankfurter, EVDS3, the TCMB CPI table, the TCMB policy rate page (`tcmb_rates`), the prices workbook of the Ministry of Treasury and Finance (`hmb`), TEFAS and Yahoo Finance; storing and updating, also the splits a price source reports |
| `financeproject/ingest/` | Reading files (`tables`, `pdf`), bank statements (`statement`) and their templates (`banks/`: account statements, card lists), CSV, writing imports and undoing them (`importer`), the two sides of a transfer (`transfers`), rules, the learned categorizer (`learn`), the category review (`review`), the statements an assistant has read (`drafts`) and their look-up in the text of the PDF (`pdfcheck`) |
| `financeproject/reports/` | Balance sheet, net worth series and chart, change in net worth (`change`), income statement (`income`), cash flow, Sankey, ratios, recurring payments, debts (`debt`), investments: returns, risk, concentration (`investments`), the holdings' portfolios and their out-of-sample test (`portfolio`), the cash forecast and its backtest (`forecast`), the unusual payments (`anomalies`), the scenarios, past crises and what matters most (`scenario`), your inflation and its basket (`basket`), budgets (`budgets`), goals (`goals`), a week or a month in short (`summary`), what needs attention (`alerts`) |
| `financeproject/assistant/` | The ledger for an AI assistant: the tools that read (`tools`), handing in a statement (`statements`), the server (`server`), what connects a program to it (`connect`) |
| `financeproject/web/` | The interface: the application (`app`), its security checks (`security`), the pages (`views/`, `templates/`), styles, scripts, icons and the bundled HTMX and ECharts (`static/`), the Turkish texts (`locales/`), the server (`server`), the home network (`lan`), paired devices and pairing codes (`devices`), the certificates (`tls`), background tasks (`jobs`), the desktop shortcut (`shortcut`) |
| `financeproject/cli.py` | Command line (`finance`) |
| `financeproject/demo.py` | The made-up demo household |
| `financeproject/data/` | Public data shipped with the package: the copies of the CPI and of its groups with their weights, of the policy rate and of the markets month by month ([description](financeproject/data/README.md)) |
| `tests/` | pytest + Hypothesis; `fixtures/` holds saved real TCMB and Frankfurter answers, a shortened copy of the TCMB policy rate page, and made-up Ziraat Bankası statements and a card list; `test_web.py` runs the interface in the test process; `anomaly_bench.py` measures how many planted anomalies are found, `forecast_bench.py` how often the ranges of the forecast hold, `scenario_bench.py` how often the markets fell inside the ranges of the scenarios, `summary_bench.py` whether the comparison of a week or a month leans to one side, `reading_bench.py` which mistakes of reading the checks of a draft find |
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
- **An AI assistant,** only if you connect one (`finance mcp`): what it asks for
  (amounts, payees, balances, reports) goes to the company that runs it, under
  that company's terms, like everything you write to it; so does a statement you
  give it to read. The program itself sends nothing to an AI service and logs
  nothing of what is asked. The descriptions of transactions are written by
  others, and a text in them may pose as an instruction. The assistant is told
  not to follow such a text, and the tools can neither change the ledger nor
  send anything, but its other tools can: do not let it read web pages or
  e-mails, or run commands without asking you, in the same conversation. The
  drafts of the statements it read wait in the data directory's `drafts` folder,
  readable only by you, until you import or discard them.
- **Prices:** `finance price update` asks TCMB (exchange rates, the CPI, the
  policy rate), the Ministry of Treasury and Finance (the CPI's groups),
  Frankfurter, TEFAS and Yahoo Finance. The last two learn which fund and share
  codes are asked for; no amounts or other data are sent. The portfolio reports
  are computed on this computer from the stored prices.
- **Loans, budgets and goals:** their terms, amounts and names are kept in
  your ledger only.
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
   - **07b:** a transfer is booked once whichever of its statements comes first;
     an amount that can be read two ways is refused instead of guessed; a form
     saves only what was changed in it.
   - **10:** a statement no template knows can be read by an AI assistant, but
     only into a draft: what contradicts the bank's figures is refused, what the
     text of the PDF does not confirm is marked, and the import is yours.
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
   so that fat tails show. The cash forecast is a range, not a line; it says
   what it could not use (a card whose statement day the payments do not
   show, dollars held at today's rate, prices it had to leave out), a backtest
   on the ledger's own past shows how often its ranges held, and so do the 200
   made-up households they are measured on. A
   payment that is listed as unusual comes with the reason and the numbers
   behind it, and the page says how many false alarms to expect.
4. **Inflation makes everything look "abnormal".** Real TRY is everywhere: the
   income statement and cash flow have `--real`, the change in net worth shows
   how much inflation took from the lira held, every loan has a real interest
   rate, and 03 gives every return in real TRY, dollars and gold as well.
5. **Privacy.** See "Data and privacy" above. That the ledger never leaves the
   computer stays the rule; an AI assistant is an exception you make yourself.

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
| **05b** | The rest of it, folded under "More": other units (dollars, gold, real lira), holdings not held, a cap per holding, Bayes-Stein and Black-Litterman means, equal risk contribution and shares of risk, trading costs, a robust test of the Sharpe ratios | ✅ |
| **06** | Cash-flow forecasting: the known flows on their days (loan installments, recurring payments, card statements and their installments), the rest drawn again from the past weeks, prediction intervals, a backtest against a forecast with no calendar and against "the balance stays" | ✅ |
| **07** | Anomaly detection: a fixed amount that changed, a bill, a salary or a purchase far from its usual (or from its season), an amount charged twice, a large first payment to somebody new; a budget of false alarms, measured on made-up households with planted anomalies | ✅ |
| **07b** | A second look at all of the above: transfers booked once whichever statement comes first, amounts that can be read two ways, raises in the expected payments and the forecast, forecast ranges that hold about as often as they say, half as many false alarms, ratios over whole months, price sources that fail one by one, faster pages | ✅ |
| **08** | Scenario engine: the household month by month for up to five years over a thousand futures of the markets, drawn a year at a time from their past since 2005 (Monte Carlo); what-ifs next to the same futures without them; eight past crises and every past start (historical stress tests); which of six assumptions matters most (Sobol indices); a bench of how often the markets fell inside the ranges | ✅ |
| **09** | Your inflation: the CPI's thirteen groups weighed by the household's own spending, chained every December as TurkStat chains them, and what each group adds (Ribe's contributions); budgets that follow the prices of their group, with carry-over, the payments still to come and suggestions; goals in today's prices, one after another, with what each needs a month and the chance of reaching it over the futures of 08 | ✅ |
| **10** | A week or a month in short, against the average of a year in the same prices; the ledger for an AI assistant of your own over the Model Context Protocol, for reading only; statements of any bank read by the assistant into drafts, checked against their balances and totals and the text of the PDF, with a bench of planted misreadings | ✅ this version |

## Idea pool: what to take from similar apps

All of these ideas are meant to join the program over time. Any that turn out
not to fit will be changed or reworked. Status: ✅ done, ◐ partly, ☐ planned,
⏸ deferred.

| Source | Idea | Version | Status |
|---|---|---|---|
| Monarch Money | Sankey cash-flow diagram | 01 / 04b | ✅ `finance sankey`, and in the interface |
| | Bill and subscription calendar | 01 / 02 | ◐ recurring payments, card and loan installments are listed ahead (`upcoming`); no reminders |
| | Shared household use | 00 | ◐ account owners and per-person balance sheets; no separate logins |
| | "Why did this month change?" | 01 / 10 | ✅ `finance change`, `finance month`; an assistant puts it into words (`finance mcp`) |
| | Weekly summary | 10 | ✅ `finance week`, and in the interface (Reports); it waits to be opened and is not sent |
| | Forecasts | 06 | ✅ `finance forecast`, and in the interface (Reports → Forecast) |
| Firefly III | Double-entry ledger | 00 | ✅ |
| | Liabilities with interest (loans, debts, mortgages) | 02 | ✅ `finance loan`: terms, payment plans, payments split into principal, interest and taxes |
| | Rule engine | 00 / 01 / 04b | ◐ description or regex → account, also in the interface; amount and payee conditions later |
| | Expected bills | 01 | ◐ found from the ledger, not entered by hand |
| | Savings goals ("piggy banks") | 09 | ◐ goals with an amount, a month and the chance of reaching them (`finance goal`); no money set aside for one in an account of its own |
| | REST API | later | ☐ the interface works on the library directly |
| | Separate import tool | 00 / 01 / 03 | ◐ CSV with column mapping, the Ziraat Bankası account statements and card lists, statements of other banks read by an assistant; more banks as samples arrive |
| Actual Budget | Envelope budgeting | 09 | ◐ monthly budgets that follow prices, with carry-over (`finance budget`); the income is not given out to envelopes |
| | Scheduled transactions | 06 | ◐ the forecast schedules what is detected and the loans' installments; confirming a bill and booking it ahead is open |
| | Custom reports | later | ☐ |
| Sure (Maybe) | Modern net worth interface | 04a / 04b | ✅ the overview (net worth in four units, month by month, what needs attention) and the reports, debts and investments as pages |
| | Access for AI agents | 10 | ✅ `finance mcp`, for reading only |
| Ghostfolio | X-ray: concentration rules (institution, currency, single asset; TMSF deposit insurance limit) | 03 | ✅ `finance concentration` |
| | Hiding the numbers (Zen mode) | 04c | ✅ the wall monitor's guest mode |
| Wealthfolio | TWR and MWR side by side | 03 | ✅ `finance returns` |
| | Splitting a period's change into its sources (income, gains, fees, taxes, FX) | 01 | ✅ `finance change`, in four units |
| | API keys in the operating system keyring | later | ☐ for now a settings file readable only by the user |
| Portfolio Performance | TTWROR, IRR, maximum drawdown and its duration; a reference to check results against | 03 | ✅ its daily TTWROR rule; `returns`, `risk` |
| Beancount, smart_importer | Categorization that learns from past corrections | 01 | ✅ naive Bayes, evaluated in date order |
| hledger | `roi`: TWR and IRR side by side | 03 | ✅ `finance returns` |
| | Forecasts from recurring transactions | 06 | ✅ the recurring series of 01 are the scheduled flows of the plan |
| | Balance sheet, cash flow, income statement | 00 / 01 | ✅ |
| Paisa | Bill calendar | 01 | ◐ `finance upcoming` |
| | Goals | 09 | ✅ `finance goal`, and in the interface (Goals) |
| | Spreadsheet on ledger data | later | ☐ |
| ezBookkeeping | Light enough for a Raspberry Pi | 04c | ⏸ |
| | Receipt scanning (OCR), MCP | 10 | ◐ an assistant reads a receipt or a statement into a draft; a receipt is one line, not split by what was bought |
| Rotki | Encrypted ledger (SQLCipher) | later | ☐ for now disk encryption and owner-only files |
| | Keeping non-sensitive price data apart | later | ☐ |
| ProjectionLab | Monte Carlo and historical backtests | 08 | ✅ `finance scenario`, `finance stress`, and in the interface (Reports → Scenarios) |
| | Inspecting single runs, probability of reaching a goal | 08 / 09 | ✅ every past crisis and every past start one by one, the chance of the cash going under an amount, and of reaching each goal (`finance goal`) |

## Not done in this version

### Not done in 10

- **Tried on made-up data only,** as 05 to 09: the assistant on the demo
  household and on five made-up statements, with one small model, a handful of
  times. Real statements are laid out in more ways than the four of the bench.
- **The assistant's tools change nothing:** they do not enter or correct a
  transaction, nor categorize one that is in the ledger already.
- **A receipt is one line.** It is not split by what was bought.
- **A loan's installment in a draft** goes to one category; it is split into
  principal, interest and taxes only from the bank's own file, or on the loan's
  page.
- **The same movement with two days,** one in the PDF and one in the bank's own
  file, is booked twice.
- **What the PDF's text cannot tell:** whole amounts without decimals or a
  currency; anything on a scan; a wrong sign where neither a balance nor a total
  is printed; a first or last line left out where the days stand as headings and
  no balance is printed.
- **A refused statement is handed in whole again,** which takes the assistant a
  while when it is long.
- **The summary waits to be opened:** no notification and no e-mail. It does not
  know the holidays that move through the year.
- **Everything the assistant asks for goes to its company.** There is no mode
  that gives it totals without payees.

### Found while building 10

- **A what-if with an unknown name was ignored.** `finance scenario
  --no-income 6 --income-of NAME` with a name no income has ran as if nothing
  had been asked, and said nothing. It is an error now, with the names there
  are.
- **A card's statement was compared with the whole debt.** The ledger books a
  purchase in installments whole, and a statement owes only what it has billed:
  the check after the import of a draft, and the start page, told of a
  difference that was none.
- **What the first checks of a draft let through,** as `tests/reading_bench.py`
  showed: 90 to 98 of 100 pairs of exchanged amounts, 3 to 5 of 100 wrong days,
  and in a statement that prints its days without a year every wrong year. The
  PDF's text is now searched with the date and the words around each amount: 2
  to 3 of 100 pairs and less than one wrong day of 100 are left. It also became
  faster: 2,000 lines take 0.1 seconds, not 5.
- **What led the assistant astray** in the trials: a loan's installment listed
  whole next to a total that counts only its interest ("these figures do not add
  up"), the cash that fell without a reason (the card had been paid), and a
  scenario's figures that did not say they are those of the month's end. The
  tools say it now.
- **"Check the date"** stood next to a line whose amount was the wrong one: the
  two were not next to each other in the PDF. Now both are marked, unless the
  balances around the line settle its amount.
- **A draft read again kept its number,** so a page that was open could have
  imported lines nobody had looked at. Every reading has its own number now.

### Not done in 09

- **The prices are the country's.** Your inflation and the budgets follow the
  national prices of thirteen groups: not those of your own city and shops, nor
  of your own basket within a group, where most of what sets households'
  inflations apart lies. Bread and meat are in one group.
- **A goal is not a plan.** In the futures the household saves what its past
  says: it does not put more aside, spend less or sell anything as a goal comes
  near, and no money is set aside for a goal in an account of its own.
- **Budgets are not envelopes:** a budget limits the spending of a month; the
  income is not given out to envelopes, and income has no budget.
- **A budget counts a purchase when it is recorded:** one in installments in
  full in its month, as the ledger books it; a refund in the month it comes.
- **The goals have no chart of their own** over the futures, and the overview
  does not tell when a budget is over.
- **Not tried on a real ledger of years,** as 05 to 08.

### Found while building 09

- **Goals looked at from an old ledger.** From a day three months after the demo
  ledger's last transaction, the futures did not know what had come in since,
  the savings fell in them, and the car was reached in none of them; from the
  ledger's last day, in half. The goals now carry the forecast's warnings (an
  old ledger, a short one), and `finance goal --date` looks from another day.
- **Goals fixed in lira were dropped:** next to goals in today's prices, what
  one of them needs a month could not be said in the same money. Every goal is
  in today's prices.
- **Spent or kept:** the first design asked whether a goal is spent (a holiday)
  or kept (a fund for bad days). Taken one after another, the money of an
  earlier goal is not counted again either way, so it is not asked.
- **The suggestions compared with the budget as it was set:** "Now" showed the
  amount entered, in the prices of its first month, next to a suggestion in
  today's prices. It shows this month's budget now.
- **The new tables were too wide for a phone:** what each budget has left and
  its status, and each goal's chance, were off the screen to the right. On a
  phone they now keep the columns that matter, with the rest in a line under the
  name, as the other pages do.
- **The README of 08 said 549 tests,** the count of 07b; 08 had 592.

### Not done in 08

- **Funds, shares and property keep their value in today's prices.** Their own
  ups and downs are not drawn, so for a household that holds mostly shares the
  ranges are too narrow, and a note says so.
- **A what-if moves only what it names.** A jump of the dollar raises no prices
  (one drawn from the past does: add an inflation of your own for both), a
  crisis does not touch the income, and when the lira runs out the household
  does not sell its dollars or gold: the cash runs into debt at the policy rate.
- **Cash earns the policy rate, before tax,** and a debt in cash pays the same.
  A checking account earns less, a deposit is taxed, an overdraft costs more.
- **The ranges of the markets are a floor.** Of what prices did, 51 to 65 % came
  inside the 80 % range (METHOD §35.10); the inflation of 2021 to 2024 was new
  to the history before it. Gold drifts as the central path says, 2 % a year in
  dollars, while it rose 11 %.
- **The assumptions of "what matters most" are independent,** as the method
  needs; in a crisis they go together (the past crises show that), and over
  five years prices and the rate went together closely.
- **A loan in foreign currency** pays its installments at the origin's rate;
  only what is left of it follows the currency.
- **No goals yet:** the chance of reaching an amount by a day comes with the
  goals of 09. A scenario is not saved either; the page's address keeps it.
- **Not tried on a real ledger of years,** as 05, 06 and 07.

### Found while building 08

- **A crisis replayed on today's rate gave a real rate never seen.** The rises
  of 2023 (from 8.5 to 50 %) added to a rate of 37 % made it 78.5 % while prices
  rose 31 %, a real rate of +34 %, more than three times the most the past had,
  and the demo household's deposits earned 441,000 more in two years from that
  alone. The rate now stays within the real rates of the past, measured along
  each path (METHOD §35.4).
- **Inflation forgot where it had come to.** A year of the past was measured
  against the year before it, but laid after today's: an inflation that rose in
  one block started from today's again in the next. The 80 % range of prices
  held what came in 23 % of the cases five years ahead; going on from the path's
  own inflation, in 51 %. Doing the same with gold and the dollar's own
  surprises made a range 32,000 % wide, and is not done.
- **Lira kept at no interest made saving look poor.** The first version left
  the cash that collected at no interest, which at 31 % inflation loses a quarter
  of its value a year; no household that saves keeps it so for long. Cash now
  earns the policy rate, and pays it while under zero (METHOD §35.6).
- **Prices and the dollar went together** (a correlation of 0.49 over periods of
  two years), and Sobol's method needs inputs that do not. The dollar is taken
  beyond prices instead (−0.08).
- **Random samples were noisy.** With a thousand random rows the shares of a
  function whose shares are known came out about three points off; the two
  halves of a Sobol sequence (one point in every slice) bring that to about half
  for the shares alone and to a tenth or less for the shares with the others
  (METHOD §35.9).
- **Shares of nothing.** The lowest cash of a household that saves moves by a
  few thousand lira whatever the markets do, and Sobol's shares of so little
  were noise (84 % "alone", 75 % "with the others"). Under 1 % of the net worth
  an outcome is now said to hardly depend on the assumptions.
- **A chart in a closed fold stayed empty:** it was drawn at no width. Charts
  are now drawn again when their fold opens.

### Not done in 07b

- **The widest ranges of the forecast are still a little narrow.** The 95 %
  range held in 91 to 93 % of the cases. Of the lines, what is invested is
  forecast worst: its 80 % range held in 63 to 70 %.
- **Raises follow prices, not promises.** The forecast expects a raise in the
  month that brought one a year before; there is no way to tell it of one that
  has been agreed on.
- **Amounts that vary wildly still give more false alarms than asked for:** 8.8
  a year instead of 6 in the benchmark (METHOD §34.10).
- **The two sides of a transfer must be equal.** One that lost a fee on the
  way, was split in two or went into another currency is not recognized as one.
- **Not tried on a real ledger of years,** as 05, 06 and 07.

### Found while building 07b

- **One household says little about a range.** On the demo household the ranges
  of 07 held about as often as they said. On 200 households with habits of
  their own the 80 % range held in 74 % of the cases a week ahead and in 60 %
  at 90 days: the demo is more regular than a household is.
- **What is not known is more than what varies.** The past weeks were drawn
  again as if their average were known exactly, and every bill around the same
  amount as if the bill before it said nothing about the next. Either makes a
  forecast too sure of itself, the more the further it looks.
- **The budget of false alarms was met by luck.** 07's benchmark gave 6.0 a
  year, as many as accepted; but the recurring payments stayed far under their
  half, and the purchases gave 5.5 instead of 3.
- **What is left out never becomes usual.** An outlier is kept out of the spread
  so that it does not hide the next one. The big basket of a shop with small
  ones was kept out every month, and so it stood out every month.
- **A form changes what it cannot show.** A list of accounts without the closed
  one shows the first of the list as if it had been chosen, and saving a note
  booked the transaction there.

### Not done in 07

- **What did not happen is not seen.** A salary that is late, a bill nobody
  sent, a subscription nobody uses (its amount is as usual): the list is of
  payments that were made. (Reports → Recurring payments says what is late or
  not entered yet.)
- **A first winter stands out,** and so does its end: a bill is compared with
  the same month a year before only after about a year and a half.
- **There is no "this one is fine".** A listed payment leaves the list when it
  is older than the days asked for, not when it has been looked at. Marking it
  would need a new table in the ledger; it is a proposal, not done.
- **Only payments.** Transfers between accounts, purchases of funds and
  transactions split over several categories are not looked at, and a charge
  made twice from two accounts or in two different amounts is not recognized.
- **Not tried on a real ledger of years.** The figures above come from
  households made up by the same hands as the method.

### Found while building 07

- **One per cent is not rare.** The first version called a payment unusual at
  one chance in a hundred. A household with a hundred purchases a month got 17
  false alarms a year. The limit is now a number of false alarms a year,
  shared among the payments that are judged (METHOD §34.6).
- **Nobody is unusual among strangers.** Judging a first payment against the
  spread of all one-off payments found 7 % of the planted ones that were forty
  times the usual payment. A plain rule took its place: a tenth of a month's
  spending and three times the usual one-off payment.
- **A small charge hid the large one after it.** The second payment to somebody
  was neither new nor had a history to be compared with, so it could be of any
  size without being listed. It is now compared with the largest one before it.
- **The past changed with the day of the look.** The chance a payment was
  given depended on how many payments the whole ledger held, later ones
  included, so the same payment could be listed today and not tomorrow. It now
  depends on the year before the payment, and a test looks at a ledger month
  by month and compares that with one look at the end.
- **Dollars were deflated with the Turkish CPI.** Purchases in another currency
  looked smaller the newer they were. The index is now applied to lira only.
- **After a high bill an ordinary one looked low,** and was listed as "far
  below its usual". A return to what was usual before is no longer news.
- **The formulas of METHOD were wrong on GitHub.** Its Markdown swallows some
  TeX spacing and braces, so 39 formulas showed commas where there were none,
  lost a per cent sign or a brace; others that ran over two lines were not
  shown as formulas at all, and one used a command that GitHub refuses. They
  are rewritten, and a test keeps them so.
- **The overview is slower than it was.** On a ledger of three years and 4,300
  payments the first version took 0.92 seconds for the page instead of 0.44;
  it takes 0.72 now.

### Not done in 06

- **One cash for the household.** The forecast is of every cash, checking and
  foreign currency account together, whoever owns them; there is no forecast
  of one account or of one person's share, and no way to leave an account out.
- **Seasons need two years.** A monthly bill is expected to be what it was in
  the same month a year earlier only when at least six of the last twelve
  months have that month a year before them to compare with (METHOD §33.2).
  With one year of history a heating bill is the usual amount of the autumn,
  and the forecast does not know the winter; the same goes for school fees,
  holidays and any payment that comes once a year and has been seen once.
- **Nothing planned is known.** A new rent, a loan not yet taken, a large
  purchase: the forecast sees only what the ledger has. (Since 07b it expects a
  raise when one is due, and purchases in installments like the past ones.) The
  one lever is `--inflation`, for what prices do.
- **Dollars and gold are held at today's rate.** The forecast says so in a
  note whenever foreign currency is part of the cash; the rate is not drawn.
- **A card's statement day is found, not asked.** It needs at least four
  payments and a bill that the purchases explain to within 30 %; otherwise
  the card is treated like any other flow, and a note says which card. There
  is no way to give a day by hand, and a card in a foreign currency is not
  modeled.
- **The ranges were narrow beyond a month;** 07b counts what made them so
  (METHOD §33.8). They still draw from at most 52 weeks and cannot know a change
  that the weeks do not show.
- **Not tried on a real ledger of years.** Like 05, the forecast ran on the
  demo household and on small made-up ledgers.

### Found while building 06

- **A bill that steps up was drawn as a climb again.** The first backtest on
  a one-year ledger showed the forecast no better than "the balance stays" at
  30 and 60 days: expenses were over-forecast by 30 to 40 %. The cause was a
  gas bill that goes from hundreds to thousands when the heating starts: its
  ratios to the median of the three bills before are two of 6 to 7 and the
  rest near one, and drawing from them sent one future bill in three up by
  the whole step once more. The ratios are now cleaned (those far from the
  rest are left out, the rest centered) and the last bill is taken as the
  usual amount when it has been the better guess (METHOD §33.2): the error of
  the 30 and 60 day forecasts fell from 5,780 and 16,976 to 1,622 and 5,294
  (against 4,643 and 16,436 for "the balance stays").
- **A test passed because two errors cancelled.** The forecast of the demo
  household from April, held to 6 % of the cash after 90 days, passed while
  expenses were 21,000 too high and card bills 21,000 too low; with the first
  fixed it failed. It now asks for the calendar's accuracy where the calendar
  decides (7 to 30 days) and for being nearer than "the balance stays" later.
- **A statement can fall on a day the month does not have.** A card paid on
  the 29th whose statement closes on the 28th has no payment day in February;
  the payment now falls on the day after the statement. Hypothesis found it
  (a statement day of 28, a payment day of 29, March 2022).
- **A backtest cheats without meaning to.** A loan's installments still to
  come were worked out from every payment in the ledger, those made after the
  forecast's date included. Loans now take the day they are asked about, and
  a test deletes everything after an origin and checks that the plan is the
  same.
- **The backtest's last row flatters it.** Pooled over every day of every
  forecast the ranges held about as often as their headings; by horizon they
  did not at 60 days. The command and the page show both.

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
2. **The forecast, if using it shows the need:** a forecast per owner or per
   account; a raise or a statement day given by hand; a warning, on the phone
   too, when the cash is forecast to fall under the amount you keep.
3. **The unusual payments, if using them shows the need:** "this one is
   fine"; a badge in the list of transactions; payees with few payments judged
   with the help of the others; money that comes in from somebody new.
4. **Budgets and goals, if using them shows the need:** the goals on a chart of
   the futures; a budget told tight by its pace through the month; the overview
   telling when a budget is over; money set aside for a goal in an account of
   its own.
5. **The scenarios, if using them shows the need:** funds and shares drawn from
   their own past; scenarios saved by name; the household selling dollars or
   gold when the lira runs out; an overdraft at its own cost; gold drifting as it
   did.
6. **Bills and scheduled transactions:** confirm a detected recurring payment
   as a bill, get warned when it is late (that its amount changed is told
   since 07).
7. **More in portfolio theory, only if it proves useful:** limits per kind,
   views of your own in Black-Litterman, tax on gains in the costs.
8. **Turkish for the messages of the program's core** (an import's errors, an
   amount that is refused), which the Turkish interface shows in English.
9. **The assistant, if using it shows the need:** a mode that gives it totals
   without payees; suggesting categories for transactions already in the ledger,
   for you to accept; a statement read without an assistant, from the balances
   in the text of its PDF; a summary that arrives by itself.
