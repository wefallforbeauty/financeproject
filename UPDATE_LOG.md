# Update log

## 10 (2026-12-25)

Pull request #17. Version 10 puts a week or a month in short, and opens the
ledger to an AI assistant you already have: it can ask but not change, and it
can read a statement that no template knows into a draft, which is checked
before you import it. The program itself calls no AI service, and everything
else in it works without one.

### A week or a month in short (`finance week`, `finance month`, Reports)

- **Against an average one:** the spending next to the average of the weeks or
  months before (a year of them at most) in the same prices, in how many of
  them less was spent, and the categories that made the difference, with who
  was paid. The differences of the categories add up to the whole one.
- **Regular and everyday:** a week is compared by its everyday spending, for
  the rent falls into one week of the month; a month by all of its spending.
- **The rest at a glance:** what was expected and is not in the ledger, what
  stands out, budgets that are tight or over, what the next 7 or 30 days bring,
  the lowest the cash is likely to get, what cash and net worth did, and
  accounts whose statements end before the days do.
- **Any past week or month** (`finance week 2026-09-23`) is told from what the
  ledger held by its end, so it reads the same whenever it is looked at.

### Statements read by an assistant (`finance draft`, Import)

- **A draft first:** what an assistant reads from a PDF or a photo waits, in a
  file only you can read, until you import it like any other file (preview,
  categories, a backup, undo) or discard it. A statement handed in again is a
  new draft with a new number: what you looked at is what you import.
- **Held against the bank's figures:** the amounts must lead from one printed
  balance to the next and add up to the printed totals. Lines that do not are
  refused, with the place, and the assistant reads it again; if the statement
  is printed so, you see what is missing and where.
- **Held against the PDF's own text:** every amount and balance must be in it,
  the date and the description where this document has those of its amounts.
  The lines to compare with the statement are marked, and rows that are none of
  the lines are listed.
- **Booked once:** a movement read by an assistant and one from the bank's own
  file are matched by account, day and amount.
- **Cards:** balances are shown as a debt, as they are printed; an installment
  printed with the day of its purchase goes to the month it is billed in, and
  finds its purchase; the balance check leaves out what is not billed yet.

### The ledger for an AI assistant (`finance mcp`)

- **Eighteen tools that read,** over the Model Context Protocol (Claude Code,
  Claude Desktop, Cursor and others): the overview, accounts, transactions, the
  reports, forecasts, scenarios, budgets, goals, debts and investments. Sums,
  averages and differences are worked out by the program.
- **For reading only:** the ledger is opened so at every call. The one thing
  the assistant can hand in is a draft. Nothing listens on the network, and
  nothing of what is asked is logged.
- **Three ready requests:** my week, why did this month change, read a
  statement for me.
- **`finance mcp --setup`** and Settings → AI assistant show the lines that
  connect a program, also to the demo household. The package it needs is an
  extra: `pip install -e ".[mcp]"`.

### In the interface

- Reports opens on **the summary**, with the lists behind it folded; the
  overview links to the last week, and tells when a draft waits. The Import
  page lists the drafts. Settings has a card for the assistant. Turkish
  translations for every new text (116).

### The method

- METHOD §39 (a week or a month in short), §40 (a statement read by an
  assistant) and §41 (the ledger for an assistant), with 5 new references.
- `tests/summary_bench.py`: in made-up households that go on as before, weeks
  and months take every place among the earlier ones as often as chance would
  have it, once earlier spending is in the same prices.
- `tests/reading_bench.py`: mistakes planted in the reading of made-up
  statements, and which of them the checks find.
- A handful of trials with a real assistant on made-up data: what they showed,
  and what was changed for it, is in METHOD §40.5 and §41.5.

### Also

- A what-if that names an income the ledger does not have is an error, with the
  names there are; it was ignored before.
- The error for a PDF no template knows says that an assistant can read it.

### Tests

- 774 tests (649 before). New: differences that add up for any spending; weeks
  and months worked out by hand, one that is not over, a ledger that stops
  early, a past week read again months later; amounts against balances and
  totals, misread balances told from misread amounts; dates and amounts in rows
  of text in both ways of writing; the figures looked up in PDFs; drafts
  refused, marked, kept, replaced, imported once, and discarded; planted
  mistakes of twelve kinds; the tools against the reports they come from and a
  small household worked out by hand, on an empty ledger, and without a way to
  write; the server as a client sees it, over a process of its own; the new
  pages in English and Turkish.

## 09 (2026-12-22)

Pull request #16. Version 09 turns to the household's own prices and plans: its
inflation, as its own spending weighs the prices of the CPI's groups; budgets
for its categories that follow those prices; and goals, with what each needs a
month and the chance of reaching it over the futures of 08.

### Your inflation (`finance inflation`, `finance basket`, Reports → Your inflation)

- **The CPI's thirteen groups** (COICOP 2018) month by month since February
  2005, and their weights of 2025 and 2026, from the monthly prices workbook of
  the Ministry of Treasury and Finance, which copies TurkStat's figures. A copy
  ships with the package; `finance price update` (alone: `--only groups`)
  brings the newer months. Nothing is stored unless the groups rebuild the
  workbook's own CPI to 0.1 points.
- **The household's basket:** each year's index weighs the groups by the
  household's spending of the year before when the ledger holds all of it, else
  by its first twelve whole months; the shares are carried to the prices of the
  December the year links at, and the index is chained every December, as
  TurkStat's.
- **The figures:** the household's inflation over twelve months next to the
  CPI's, month by month; each group's weight in the household's basket and in
  the CPI's, its change in prices, and what it adds to each change, across the
  December link (Ribe's contributions).
- **A group for every category:** the one chosen (`finance basket set`, or the
  fold "Your basket"), the one of a name above it, or one guessed from the
  words of its name in English or Turkish. Interest, taxes, fines and donations
  are left out of the basket; what cannot be told moves with the CPI.

### Budgets (`finance budget`, Budgets)

- **An amount a month** for a category or for a name above categories, from a
  month on; a row from a later month changes it. Spending counts toward the
  deepest category that has a budget, and only toward it.
- **Prices and carry-over:** a budget follows the prices of its category's
  group unless it is fixed in lira; with carry-over, what is left or overspent
  goes into the next month.
- **This month:** the recurring payments still expected before the month's end
  count toward their budgets, and a budget is ok, tight (what is still to come
  does not fit in what is left) or over.
- **Suggestions** from the last twelve whole months in today's prices: the
  average month rounded up to two significant digits, with carry-over for
  spending that comes in lumps. In the interface one click takes a suggestion.

### Goals (`finance goal`, Goals)

- **An amount by a month,** in today's prices: it grows with the CPI from the
  day it was set. Goals take their turn in the order of their months, and the
  money of an earlier goal is not counted again for a later one.
- **What is there for each now,** out of the savings (cash, deposits, foreign
  currency, gold, funds and shares, less the debts of cards and overdrafts) or
  the net worth, and what each needs a month to be there in time; a steady
  amount that reaches every goal.
- **The chance** of reaching each over the thousand futures of the scenarios:
  in how many of them, at the end of its month, the savings cover it and the
  goals before it, in that future's prices; and the month by which half of them
  do. The forecast's warnings come with it (an old ledger, a short one);
  `--date` looks from another day.

### In the interface

- **Reports → Your inflation**, **Budgets** and **Goals**, with the details
  folded away: the group of each category, setting a budget, the suggestions,
  every budget with its changes, adding a goal, and how each is made. On a
  phone the tables keep what matters most (what each budget has left and its
  status, what each goal needs a month and its chance, the household's weight
  of each group and what it adds), with the rest in a line under the name.
  Turkish translations for every new text (154).

### The method

- METHOD §36 (your inflation: the chained index, the basket of each year, what
  each group adds), §37 (budgets) and §38 (goals), with 7 new references.
- **A correction to 08:** METHOD §35.2 gave the dollar's rise and that of
  prices since 2005 (18.1 and 18.3 % a year) as support for the central path,
  on which the lira keeps its real value against the dollar. With inflation
  abroad at 2 %, parity would have had the dollar rise about 16 % a year: the
  lira lost about 2 % a year of its real value against it, and the central path
  takes the dollar that much too low. §35.2 and §35.10 say so now; the program
  is unchanged.

### Also

- On the command line the groups have short names (Food, Housing and utilities,
  ...), which can be typed as well, and the new tables fit a terminal.
- The household of the scenarios tells what is within reach in days (liquidity
  tiers 0 and 1) from the rest, for the savings of the goals.
- The demo household has five budgets and two goals.

### Tests

- 649 tests (592 before). New: the copy shipped rebuilds the CPI; a chained
  index and its parts across a December against figures worked out by hand;
  shares carried to a December's prices; a whole year's basket against an index
  computed by hand; a ledger that starts late, too little spending, only
  interest; the groups of 29 category names guessed in both languages; the
  ministry's workbook read from a sample, and refused when its groups do not
  add up; budgets with carry-over, a raise from a later month and payments
  still to come, worked out by hand; the suggestions and their rounding; goals
  over made-up futures whose chances are known, amounts growing with prices,
  goals past and beyond the futures, the same futures for the same seed; the
  commands and the three pages in English and Turkish.

## 08 (2026-12-22)

Pull request #15. Version 08 asks what could come: the household's cash and net
worth month by month, two years ahead or up to five, over a thousand futures of
the markets, with what-ifs on top; the household through the crises of the
past; and which assumption the outcome depends on most. Each describes what the
past suggests; none of it is advice.

### Scenarios (`finance scenario`, Reports → Scenarios → What if)

- **A thousand futures.** Each draws the markets from their past a year at a
  time: what prices, the dollar, the euro, gold and the policy rate did in
  twelve consecutive months beyond what was to be expected then, added to a
  central path on which prices rise as in the last twelve months, the lira
  keeps its real value against the dollar and the euro, gold keeps its value in
  dollars and the rate stays. Each year goes on from the inflation the one
  before it came to. The household's own flows are drawn as the forecast draws
  them, in the prices of each future.
- **What the household holds moves its own way:** lira cash and time deposits
  earn the policy rate, which stays within the real rates of the past; dollars,
  euros and gold follow their path; loans fall as their plans have it; funds,
  shares, pensions and property keep their value in today's prices.
- **The figures:** the cash and the net worth at the end of every month in
  today's prices, with their 50, 80 and 90 % ranges; the net worth also in
  dollars and in grams of gold; the lowest cash on the way and the chance of
  going under an amount; and what comes if the markets go exactly as expected.
- **What if:** the income stops for some months or for good (all of it or one
  series), or it changes; spending changes; a fixed amount is raised in a
  month; a payment, or the purchase of something that keeps its value; a new
  loan with its plan and taxes; another inflation; the dollar and the euro, or
  gold, jumping in a month; another policy rate. Each is shown next to the same
  futures without it.

### Past crises (`finance stress`, Reports → Scenarios → Past crises)

- **Eight periods,** each as if it began next month: May 2006, September 2008,
  May 2013, July 2016, May 2018, March 2020, September 2021 and June 2023. What
  each did beyond what was expected then is added to what is expected now, with
  the household's expected flows, so that a row differs from "as expected" only
  by the markets.
- **Every past start** of the same length since 2006: the range of the net
  worth at the end over all of them, the worst and the best, and when they
  began.

### What matters most (`finance sensitivity`, Reports → Scenarios → What matters most)

- **Six assumptions:** inflation, the dollar and the euro beyond prices, gold,
  the policy rate (each as far as past periods as long went), how generous the
  raises are, and how much is spent without a schedule. For the net worth at
  the end and for the lowest cash: the share of their ups and downs that each
  explains alone and with the others (Sobol indices), with their ranges. An
  outcome that hardly moves is said to, without shares.

### In the interface

- **Reports → Scenarios**, with three tabs. The what-ifs used most are under
  "What if", the rest under "More options"; a chart of the net worth with its
  ranges and, with a what-if, the line without it; the month table; and under
  "More details" the cash chart, the flows month by month and how it is made.
  Turkish translations for every new text (124).
- A chart in a closed fold is drawn when the fold opens.

### The mathematics (`core/scenario.py`, `reports/scenario.py`)

- The moving block bootstrap of the markets' surprises (Künsch 1989), each year
  chained to the inflation of the one before; the past periods replayed, and
  every past start (Bengen 1994); the policy rate within the real rates of the
  past; lira cash at the policy rate, in closed form.
- Sobol indices: the first order of Saltelli et al. (2010), the total of Jansen
  (1999), from the two halves of a Sobol sequence (direction numbers of Joe &
  Kuo 2008, Gray-code order, a random digital shift), with bootstrap ranges.
  METHOD §35, with 16 new references, the bench's tables and what the scenarios
  do not know.

### The data

- **The markets month by month since 2005** ship with the package
  (`market_monthly.csv`): the dollar and the euro of the TCMB's last bulletin
  of each month, and gold from Frankfurter. The ledger's own month-end prices
  extend it.
- **The policy rate before May 2010,** the overnight borrowing rate from
  December 2004, is in the copy of the policy rate as well.

### How well it works (`tests/scenario_bench.py`)

- Standing on every month since 2010 with only the history before it, the 80 %
  range of the dollar held what came in 85 to 87 % of the cases up to a year
  ahead, that of gold in 86 to 88 % and that of prices in 56 to 65 %; five
  years ahead in 68, 31 and 51 %. Until 2020 the ranges of prices held in 73 to
  78 % of the cases up to three years ahead: the inflation of 2021 to 2024 was
  new to the history before it.

### Also

- **The forecast beyond a year:** a raise due a year after one still to come
  depends on whether that one came, and a bill with a season takes the last
  year that had its month when the year before is still to come. Both matter
  for the long horizons of the scenarios, and for the last days of a forecast
  of 366.
- The expected flows of a plan without a draw, and how far the mean of the past
  weeks could be from the truth (`core.forecast.expected_flows`,
  `spending_spread`), for the past crises and the sensitivity.

### Tests

- 592 tests (549 before). New: a surprise against the median of the year
  before, the blocks laid whole and chained, the grid and the price level
  between the middles of months, the central path's real values, the policy
  rate's floor and its real bounds; each holding moving its own way; the
  what-ifs against figures worked out apart (a jump of the dollar to the lira,
  a stop of income with the interest lost, a loan against its plan); every
  crisis from the next month; Sobol indices of the Ishigami function and of a
  sum, and the Sobol sequence (one point in every slice, primitive
  polynomials); the expected flows against draws that do not vary; the commands
  and the three pages in English and Turkish.

## 07b (2026-12-20)

Pull request #14. No new features: the whole program read again from the start
before the scenario engine (08) builds on it, and what was found put right.
Every fix has a test. Most of it was in what the last versions brought (the
expected payments, the forecast, the unusual payments), some of it had been
there since 00.

### Entering and importing

- **A transfer is booked once, whichever of its statements comes first.** The
  bank's statement imported first left a card payment without a category, and
  the card's list then booked the same payment again: the bank's balance was
  short by it. The line without a category is now completed by the other
  account's line, a line nothing is known about finds the whole transfer (also
  one entered by hand, and the payout of a loan), and a rule or a choice made
  later joins the two lines (the second is deleted, with a copy in the history).
- **Two equal payments of one account within three days** were taken for one
  when they came in two statements, and the second was lost.
- **An amount that can be read two ways is refused.** `1,250` at the command
  line was read as 1.25, and `10.000` in the interface as 10. One separator
  with three digits after it is now read as the number format in use writes it;
  where that would make ten of "10,000", both meanings are named and nothing is
  saved. `12.50` with a decimal comma is no longer 1250, nor `12.10.2026` a
  number.
- **A form saves only what was changed in it.** A transaction on a closed
  account moved to another account when its note was saved, and 12.3456 g of
  gold became 12.35.
- **Transfers without a rule:** the category review and the import's preview
  offer your own accounts too. A choice that cannot be saved says why under its
  button.
- Rules: one that points to the statement's own account, or to an account of
  another unit, is passed over instead of making a transfer to itself or
  stopping the import. Regular expressions keep their escapes (`\S` had become
  `\s`).
- The search finds amounts as they are shown, in either number format, and
  looks for `%` and `_` instead of reading them as wildcards.

### Expected payments and the forecast

- **The right month.** A rent due on the 1st and paid on the 31st was taken for
  a payment of the 31st: the next one was expected late, then taken for
  stopped, and the forecast added it once more.
- **Raises.** One raise made a rent or a salary "varying" for good. An amount
  that stays the same between its steps is now fixed, and the forecast raises
  it when a raise is due: most likely in the month that brought one a year
  before, by what prices have risen since.
- **Not entered yet:** a payment whose day has passed, by too little to be
  late, was on no list. It is now listed with its day.
- **Ranges that hold about as often as they say.** On 200 made-up households
  (`tests/forecast_bench.py`, new) the 80 % range held the real balance in 74 %
  of the cases a week ahead and in 60 % at 90 days; it now does in 83 and 79 %,
  and the interval score is 39 to 45 % lower. Besides the raises: what is further
  away is less certain for a bill, too; how far off the average week of the
  past may be is counted; and so are the installments of purchases still to be
  made.
- What was paid after the last price index was put up twice: the bills to come
  were 2 to 4 % too high.
- The chart draws the ranges where they are under zero as well: they began at
  zero there.
- On the demo household of one year the ranges held on 61, 87, 96 and 96 % of
  the days (58, 79, 94 and 98 in 07), against 50, 80, 90 and 95, and the error
  is 2,513 (2,331): on one regular household the differences are chance. On two
  years the error is 3,232 (3,301) and the interval score 5 % lower.

### Unusual payments

- **As much as was paid there before is no news.** A shop with small baskets
  and a big one once a month had the big one listed every month. A purchase is
  now listed only when it is also a quarter above the most paid at the payee in
  the last 400 days.
- On the benchmark's forty households the false alarms at the normal setting
  fell from 6.0 to 3.2 a year (6 are accepted), from 17.2 to 8.8 when the
  amounts vary more wildly than assumed, and from 40 to 4.0 with a big basket
  every month at five shops, a case the benchmark did not have. A purchase ten
  times too large is found as often as before (86 %), one five times too large
  in 41 % of the cases instead of 45; bills and charges made twice as before.

### Reports, debts and prices

- **Ratios cover whole months, as many as there are.** The income and expenses
  of "twelve months" were divided by twelve even when the ledger was two months
  old: an emergency fund six times its size. The month that is not over is left
  out, because its salary may have come and most of its expenses not. Inflation
  protection no longer takes what an account held when it was added for growth.
- **A loan in another currency** was added to the totals in lira and deflated
  with the lira's inflation. The totals and the repayment plan leave it out,
  and its own page names its currency.
- **One price source that does not answer no longer stops the others.** It is
  named in a warning, and the next update gets the rest. When EVDS is down the
  TCMB bulletins serve. Holidays are remembered instead of asked for at every
  update: a weekday without a bulletin that lies between two days with one.
- The bank's balance of a period that is not over yet is compared with today's.

### Faster and safer

- The frontier page takes 0.35 seconds instead of 1.8 on the two-year demo
  household (equal risk contribution takes Newton's full step near its end; the
  same weights to 3e-9 in 3,000 random problems). The forecast and its backtest
  take about as long as before.
- Ledgers and backups are readable only by you from the first byte on, not once
  they are written; the settings file is replaced in one step.
- An account typed in another case is the same account instead of "already
  exists". Cash or installments: amounts too far apart say so.

### Tests and documents

- 549 tests (476 before). Run on the code of 07, 53 of them fail, and four
  files do not start, because they ask for functions 07 did not have. New files:
  `tests/test_transfers.py` and the benchmark of the forecast,
  `tests/forecast_bench.py`, which makes households with habits of their own and
  counts how often each range held.
- METHOD: §33 (the forecast) written again, §34 (unusual payments), and what
  changed in §5.5, §7, §8, §12–14, §21 and §22, with one new reference on how
  rarely wages are changed.

## 07 (2026-12-19)

Pull request #13. Version 07 points at the payments worth a second look: the
ones far from what they usually are, the ones charged twice, the large ones to
somebody new. Nothing is changed or blocked; the page is one more tab under
Reports, and the overview says when something stands out.

### The list (`finance anomalies`, Reports → Unusual)

- **Each payment is compared only with the ones before it.** Looking back
  later gives the same answer as looking on the day, except that a series is
  recognized from all its payments and a month's CPI comes out after it.
- **Recurring payments** (the series of 01: rent, salary, bills,
  subscriptions) are compared with their own history. A fixed amount that
  changed by 5 % or more is listed as news. A varying one is listed when it is
  far from its level, by how much it has varied before: the usual amount is
  the forecast's (the last one, or the median of the last three), and a bill
  with a season is compared with the same month a year before.
- **Other payments** are compared with the last ones at the same payee (6 to
  16 of them), in the same prices, and only a larger one counts, from twice
  the usual on.
- **Charged twice:** the same amount from the same account to the same payee
  within three days, unless that payee has done so twice before (a travel card
  topped up, a canteen).
- **Somebody new:** a first payment of at least a tenth of a month's spending
  and three times the household's usual one-off payment. Somebody paid only a
  few times counts as hardly known: the payment must also be three times the
  largest one before it.
- **Told once:** a subscription that went up is listed in the month it did and
  not in every month after; a bill back at its old level is no news.
- **Too small to matter** is left out: under a thousandth of a month's
  spending, however far in proportion.
- **How many false alarms** is the setting, not how rare a payment must be:
  about 3 a year for the recurring payments and 3 for the others (`--sensitivity
  low`: 1 and 1; `high`: 10 and 10), shared among the payments judged in the
  year before.
- Warnings (costs more, brings in less, charged twice, somebody new) come
  before news (costs less, brings in more, a fixed amount that changed).

### In the interface

- **Reports → Unusual:** how many days to look back; under "More options" the
  day to look back from and fewer or more findings; a table with the date, the
  payee (a link to the payment), the reason in words with its numbers, and the
  amount; under "More details" how it is made.
- **Overview:** "2 payments of the last 30 days stand out", with a link, when
  there are warnings.
- Turkish translations for every new text (47).

### How well it works (`tests/anomaly_bench.py`)

- Forty made-up households of three years with planted anomalies, 110
  purchases a month. At the normal setting a bill that tripled was found in
  98 % of the cases, one that fell to a third in 100 %, a purchase charged
  twice in 93 %, a purchase ten times too large in 86 %, five times in 45 %,
  three times in 15 %.
- On the same households with nothing unusual in them it gave 6.0 false alarms
  a year, as many as it was allowed; with amounts that vary more wildly than
  assumed, 17.
- It has not been tried on a real ledger of years.

### The mathematics (`core/anomaly.py`, `reports/anomalies.py`)

- The prediction interval of one new observation from a log-normal sample,
  turned round into a chance (Student's t, computed without scipy); the spread
  after leaving out what lies beyond 3.5 robust standard deviations; a budget
  of false alarms for the year divided by the payments judged (Tukey 1953,
  Dunn 1961). METHOD §34 with eight new references, the tables of the
  simulations and what the method cannot see.

### Also

- **The formulas of METHOD on GitHub:** its Markdown swallows some TeX
  spacing, braces and per cent signs, and 39 formulas were shown with commas or
  without their end; some that ran over two lines were not shown as formulas,
  and one used `\operatorname`, which GitHub refuses with an error. They are
  rewritten, and `tests/test_docs.py` keeps them so.
- The payee's words are remembered within a run, and the forecast picks a
  bill's usual amount without numpy: the overview of a three-year ledger takes
  0.72 seconds (0.44 in 06, before it looked for unusual payments).
- The usual amount of a varying bill is a function of its own
  (`core.forecast.level_base`), shared by the forecast and the list.

### Tests

- 476 tests (423 before). New: Student's t against printed tables, closed
  forms, the normal limit and 200,000 draws; the budget; each kind of finding
  on a small household, with what must not be listed beside it; prices that
  rose; dollars, which the CPI does not touch; a ledger looked at month by
  month against one look at the end, and a past day with and without what came
  after it; the planted anomalies and the false alarms of six households; the
  command, the page and the overview in English and Turkish; the formulas of
  the documents.

## 06 (2026-12-19)

Pull request #12. Version 06 looks ahead: how much cash the household will
hold on each of the next days, as ranges and not as a line, and a backtest that
says how far to trust them. Nothing changes where it is not used; the page is
one more tab under Reports.

### The forecast (`finance forecast`, Reports → Forecast)

- **What is forecast:** the balance of the asset accounts usable the same day
  (cash, checking, foreign currency), all the household's, in lira; foreign
  currency is held at the rate of the day the forecast is made from, and a
  note says so. 1 to 366 days ahead (90 by default), from today or from
  `--date`.
- **What is known falls on its day.** Loan installments from the loan's own
  plan, to the day and the lira. The recurring payments of 01 (salary, rent,
  bills, a fund bought every month) on their usual days: a fixed amount
  as it is, a variable one as the usual amount times a ratio drawn from the
  ratios seen, the day moved by an offset drawn from those seen. A payment
  that is a little late is expected at once, one that is very late or has
  stopped is not expected, a repayment ends when the debt does, and a
  monthly bill with a season is told from one without by comparing it with
  the same month a year before (needs two years).
- **Credit cards:** the statement day is found from the card's payments (at
  least four, and the purchases must explain 70 % of what was paid), and a
  bill is what was bought in the statement period, the installments billed
  with it, and what is still to be bought. A card that cannot be fitted is
  treated like any other flow, and a note names it.
- **Everything else** is drawn again from the past 52 weeks at most, in
  blocks of up to four consecutive weeks, the same weeks for every line.
- **Prices** rise as in each of the last twelve months of the CPI, drawn
  month by month, or at the rate given (`--inflation`); fixed amounts do not
  follow them.
- **What it shows:** the balance to expect and its 80 and 95 % ranges at 7,
  14, 30, 60, 90 and more days; month by month the flows of each line and the
  balance at the end; the lowest point; the chance of going under zero and
  under an amount to keep (`--buffer`); with `--payments` what it expects day
  by day and each card's statement day. 2,000 futures by default, 100 to
  10,000 (`--draws`), always the same ones for the same ledger (`--seed`).
  Notes say what it could not use: a ledger not kept up to date, holdings
  without a price, foreign currency, no CPI, under half a year of history, a
  card that could not be fitted, a loan paid from outside the cash accounts.

### The backtest (`finance forecast-backtest`)

- The forecast made again from past dates, every 14 days (`--step`), 60 days
  ahead (`--days`), each from the ledger as it was then and nothing after;
  compared with the cash balance that followed. By horizon and over every
  day: how often the real balance was inside the 50, 80, 90 and 95 % ranges
  (should be near the heading), how far off the middle was, and the interval
  score of the 80 % range (Gneiting & Raftery 2007).
- Two forecasts to beat: one that knows no calendar (the net flow of any
  such number of days of the last 180) and "the balance stays".
- On the demo household of one year (14 forecasts, 60 days) the ranges held
  on 58, 79, 94 and 98 % of the days, against 50, 80, 90 and 95; the error was
  2,331 against 28,987 (no calendar) and 29,733 (the balance stays). At 60
  days they held on 36 and 71 % for the 50 and 80 % ranges: too narrow beyond a
  month, which the command says in words. On two years (34 forecasts) the
  pooled figures were 35, 61, 73 and 80 %.

### In the interface

- **Reports → Forecast:** the days ahead and the amount to keep, with "More
  options" (the day it is made from, the rise of prices); notes; four
  figures (the cash now, the cash on the last day with its 80 % range, the
  lowest point, the chance of going under the amount to keep); a fan chart
  (the expected balance, the 50, 80 and 95 % bands, the amount to keep); the
  months as a table; and under "More details" how the range grows, the
  payments and receipts expected, and how it is made.
- **Backtest page:** the coverage table and the error table, with how to read
  them. Turkish translations for every new text (75).

### The mathematics (`core/forecast.py`, `reports/forecast.py`)

- numpy only, like the other models. The plan (scheduled flows, card bills,
  pools of weeks) is a plain data structure that `simulate` draws from; the
  circular block bootstrap, the price paths, the statement day fit and the
  scores are functions of their own with tests of their own. Loans take a
  day to be asked about (`loan_state`), so that the installments paid after a
  forecast's date are not known to it.

### Found while building it

- **A bill that steps up was drawn as a climb again.** On a one-year ledger
  the first backtest showed the forecast no better than "the balance stays"
  at 30 and 60 days: expenses were 30 to 40 % too high because of a gas bill
  that goes from hundreds to thousands when the heating starts. The ratios
  are now cleaned, and the last bill counts as the usual amount when it has
  been the better guess (METHOD §33.2): the error at 30 and 60 days fell from
  5,780 and 16,976 to 1,622 and 5,294.
- **A statement can fall on a day the month does not have;** Hypothesis found
  it (a statement day of 28, a payment day of 29).
- **A test passed because two errors cancelled** (expenses 21,000 too high,
  card bills 21,000 too low); it now asks for what the calendar can give.

### Tests and documents

- 423 tests (367 before): the maths of §33 (ratios, the usual amount, seasons,
  blocks, the price paths, the statement day, the scores worked by hand,
  properties of the quantiles and of the cycles), the plan on the demo
  household (the shape it finds, loan installments to the day, a repayment
  capped by the debt, a card paid what was bought, a late payment and a very
  late one, the same plan when everything after its origin is deleted, notes,
  a card paid at random, a card with few payments, a heating bill, a bill that
  steps up, prices), the forecast against what then happened, the backtest and
  its refusals, the commands, and both pages in both languages.
- README: the forecast in the feature list, the usage, an example with its
  backtest and a picture of the page, what is not done and what was found;
  METHOD §33 and ten new references.

## 05b (2026-12-19)

Pull request #11. Version 05b adds the rest of 05's portfolio theory as
details: every part is folded away under "More options" and "More details" on
the two pages and sits behind options of the two commands, and nothing changes
when they are not used.

### More options

- **Other units** (`--unit usd|gold|real`): the same holdings measured in
  dollars, grams of gold or real lira. Cash is then the unit itself, which
  earns nothing unless a rate is given (`--risk-free`, "Cash earns"), so the
  question becomes "did it beat dollars?", "gold?", "prices?". A holding that
  does not move against cash (the dollar in dollars) counts as cash and is
  left out; a lira money market fund becomes a holding.
- **Holdings that are not held** (`--also CODE`; boxes on the pages): a fund,
  a share, a currency or gold that the ledger prices but no account holds is
  weighed with a weight of zero now, and the portfolios may choose it.
- **A cap on every holding** (`--max-weight`): for least risk, the best ratio
  and the frontier. A cap that cannot hold everything is refused, saying the
  least it can be; hierarchical risk parity and equal risk contribution
  follow their own rules and the page names a weight over the cap.
- **Other means for the best ratio** (`--expected-returns bayes-stein` or
  `black-litterman`): the window's means moved towards one value (Jorion
  1986), or blended with what holding today's portfolio implies (Black &
  Litterman 1992). The tables show the means used next to the window's own.
- **Trading costs** (`--cost`) in the out-of-sample test: a share of every
  amount bought or sold at a rebalancing, taken off the return of the next
  period; the costs a year are shown.

### More details (`--more`)

- **Equal risk contribution** (Maillard, Roncalli & Teïletche 2010): the
  portfolio in which every holding brings the same share of the risk, with
  the range of each weight and, out of sample, a line of its own.
- **Where each portfolio's risk comes from:** each holding's share of the
  variance, which adds up to 100 %; a negative share offsets the rest.
- **A robust test of the Sharpe ratios** (Ledoit & Wolf 2008) next to the
  p-value of §31: studentized, with a circular block bootstrap, so it allows
  for returns that follow one another and for heavy tails. A p under 0.005
  reads "<0.01".

### The mathematics (`core/portfolio.py`)

- The active-set optimizer gets upper bounds (`solve_capped`); the best ratio
  under a cap is found by bisection along the capped frontier. Equal risk
  contribution is Newton's method on a convex function (Spinu 2013).
  Bayes-Stein and Black-Litterman are a few lines each; the robust test uses
  a kernel estimate of the long-run covariance (Parzen kernel, Andrews'
  bandwidth). Still numpy only.

### In the interface

- A folded "More options" part under each form (it opens by itself when an
  option is set in the address, and counts the options set) and a folded
  "More details" part at the end of each page. The options in use are told in
  one note. Turkish translations for every new text.

### Tests and documents

- 367 tests (340 before): the capped optimizer against the conditions an
  optimum must meet (Hypothesis) and worked figures, equal risk contribution
  against closed forms, Jorion's formula and a simulation of its error, the
  Black-Litterman matrix formula, the robust test against a slow written-out
  version and a size simulation, the cost of a rebalancing worked by hand, the
  reports in every option, the commands and the pages in both languages.
- During development the capped optimizer agreed with scipy's SLSQP on 60
  random problems for five caps and three values of the trade-off (the
  objective within 1e-13), the best ratio under a cap was never below what
  SLSQP found, and Bayes-Stein agreed with Riskfolio-Lib's factor to 14
  digits. In a simulation of 300 histories the robust test rejected a true
  equality of two ratios 7 % of the time at the 5 % level when the returns
  followed an autoregression, where the test of §31 rejected 21 % of the time.
- A trial on three years of real prices (three funds, three shares, dollars
  and gold, in a made-up ledger) ran every option in two to four seconds.
  It changed the units: lira cash valued in the unit, the first design, made
  every unit give the portfolios of the lira view, because a holding's excess
  over it is its lira excess times the unit's own change over the period.
  With cash as the unit itself the views differ a great deal (METHOD §32.1).
- README and `docs/METHOD.md` §32 describe the options and the mathematics;
  the roadmap has a row for 05b.

## 05 (2026-11-11)

Pull request #10. Version 05 is portfolio theory on what the household holds,
shown as a description of the past with its uncertainty, not as advice.

### Cash as the benchmark

- **The policy rate** of the TCMB (the one-week repo auction rate, with the
  day each rate took effect since May 2010) is read from the bank's page
  (`prices/tcmb_rates.py`); `finance price update` fetches it (`--only rates`)
  and a copy ships with the package. Cash grows by it every day
  (`core/rates.py`).
- **`finance returns`** and the Returns page say what lira cash earned over
  the same days, before tax.

### Portfolios of the holdings

- **`finance frontier`** and Investments → Portfolios: what is held now next
  to equal weights (1/N), least risk (the global minimum variance portfolio),
  the best return for its risk (the tangency portfolio) and hierarchical risk
  parity, without short selling, with the efficient frontier. Returns are
  weekly by default (daily and monthly on request) and measured above cash;
  `--risk-free` or "Cash earns" gives another rate.
- **How sure:** the covariance has its correlations shrunk towards their
  average (Ledoit & Wolf's constant correlation target), which keeps every
  holding's own variance; every holding's mean comes with its 90 % range;
  every weight with its 5th to 95th percentile over 200 histories resampled
  from the periods.
- **What is left out, and said:** a holding that barely moves against cash (a
  money market fund), one priced only now and then, one without prices. A
  return that looks like an unrecorded split is reported.
- **`finance backtest`** and Investments → Out of sample: each portfolio
  chosen from a window of the past only, held, and chosen again; its return,
  volatility, ratio, largest fall, the share traded at each rebalancing, its
  growth against 1/N and the p-value of the difference in Sharpe ratios
  (Jobson-Korkie with Memmel's correction).
- **The mathematics** (`core/portfolio.py`) needs numpy only: a primal
  active-set optimizer for the quadratic programs, the shrinkage estimator,
  single linkage and the recursive bisection of hierarchical risk parity.

### Prices

- **Splits** a price source reports are kept (`stock_splits`), also from
  before a share was held, so that a share's price history can be followed
  through them. Share prices are asked for from the first stored day on, so
  every split since then is known.
- **Older prices:** Settings → Prices takes a first day ("From"), as
  `finance price update --start` does; the portfolio reports look back up to
  three years.
- The demo household with real prices fetches the policy rate too.

### In the interface

- Two new pages under Investments, in English and Turkish, light and dark,
  and at a phone's width: a chart of risk against return above cash, with a
  key in the page and every point's name placed where it covers nothing; one
  small chart for each portfolio against equal weights on one scale; tables
  that keep the columns that matter on a phone.
- A minus sign comes before the per cent sign in Turkish charts (−%5).

### Tests and documents

- 340 tests (312 before). The optimizer: the conditions an optimum must meet
  on random cases (Hypothesis), closed forms, a search over a grid. The
  shrunk covariance: the paper's formulas written out pair by pair, and a
  sample worked with PyPortfolioOpt 1.6. Hierarchical risk parity: a matrix
  worked through the paper's code with scipy's linkage. The cash index, the
  efficient frontier, resampling, the out-of-sample walk, the test of two
  Sharpe ratios; the sample of returns on a ledger (market days, splits,
  what is left out), the reports, the policy rate page and its update, the
  commands and the pages.
- During development the optimizer agreed with scipy's SLSQP, the shrinkage
  with PyPortfolioOpt and the tree with scipy on 300 random cases each; the
  reports ran on three years of real prices of three funds, three shares,
  dollars and gold. That trial changed the shrinkage target (equal variances
  made the dollar look almost three times as risky as it was) and the market
  days (gold is quoted on weekends).
- A test of loans that failed in the first half of a month is fixed.
- README rewritten for 05, with a picture of the new page;
  `docs/METHOD.md` §29–31 describe cash and the policy rate, the portfolios
  and the out-of-sample test; `docs/DATA_SOURCES.md` the policy rate page.
- New declared dependency: numpy (pandas brought it already).

## 04c (2026-10-20)

Pull request #9. Version 04c opens the interface to the household's phones
and a wall monitor on the home network, and fits it to a phone.

### Phones and a wall monitor

- **Opening to the home network** (Settings → Phones and monitor, or
  `finance ui --lan`): a second server answers over HTTPS on this computer's
  private address, port 8766, next to the one on 127.0.0.1. It serves clients
  with private addresses only, checks the address they name, and stops with
  the interface. "Open whenever the interface starts" opens it by itself only
  on the network it was opened on.
- **Pairing:** the computer shows a QR code with a one-time code (ten
  minutes, five tries; ten wrong tries in ten minutes stop pairing); the device
  gives the household's password (an scrypt hash; `finance ui --password`)
  and a name. A paired device keeps a random key in a secure cookie; only its
  hash is stored, in `devices.json`. Devices are listed with when and from
  where they were last seen, and removed there or all at once with
  `finance ui --forget-devices`.
- **Certificates** (`web/tls.py`): a certificate authority of the computer's
  own, name-constrained to private addresses and this computer's names, signs
  the server's certificate, which is renewed by itself. Phones may install
  the authority once (its fingerprint is shown on the computer) to stop the
  browser's warning.
- **What a device sees:** a phone sees every page but this computer's own
  settings and creating a ledger; a wall monitor sees its own page only.
- **The wall monitor** (`/monitor`): the time, net worth and its change, this
  month, net worth over twelve months and the next two weeks' payments, on
  one screen, refreshed every two minutes, keeping the screen on where the
  browser allows it. **Guest mode** hides every amount and payee; a monitor
  can turn it on, only a phone or the computer can turn it off, and the
  monitor follows within seconds.
- **On a phone:** the menu folds behind a button, a round button adds a
  transaction, fields do not zoom in on iPhones, and "Add to home screen"
  makes an icon (a web app manifest; a full-screen one for the monitor).
- New dependencies: cryptography (certificates) and segno (QR codes).

### In the interface

- Messages after a change and the CSRF token are kept per device, so the
  computer and each phone see their own.
- The overview's figures come from one function that the monitor shares.
- Times (when a device was paired or last seen, and others) are shown in
  this computer's time zone.

### Tests and documents

- 312 tests (291 before): the password hash and the device store; pairing
  codes, their expiry and the limits on wrong tries; the certificate chain,
  its name constraints (a certificate for an internet address from the same
  authority is refused) and its renewal; the guard on the home network (only
  private addresses, only this server's names, the pairing page for unpaired
  devices, origins, the computer's token not accepted there); pairing as a
  person does it; what a phone and a monitor may open; guest mode; a real
  HTTPS server on 127.0.0.1 with its certificate verified, TLS 1.2 or newer
  with authenticated encryption; opening by itself only on the same network;
  the new commands. Pairing a phone and a monitor was also done in Firefox
  (headless, WebDriver BiDi) at a phone's and a tablet's size, which found
  that HTMX leaves `<script>` elements out of a refreshed part of a page (the
  monitor's chart lost its data) and that a removed monitor kept its numbers
  on the screen.
- README rewritten for 04c, with a new picture of a phone and one of the
  wall monitor; `docs/METHOD.md` describes the home network's security and
  the monitor.

## 04b (2026-10-20)

Pull request #8. Version 04b brings the rest of the program into the
interface: the reports, debts and loans, investments and the categorization
rules are pages now, in English and Turkish, light and dark.

### The interface

- **Reports** (`/reports`): the balance sheet on any day in four units, with
  liquidity and each owner's share; the income statement by category and
  month with a chart of income and expenses (also in real TRY, at any depth);
  the cash flow statement; where the money went, as a Sankey diagram of a
  month or a period with a table under it; the change in net worth in four
  units; the household ratios with their benchmarks and the figures they come
  from; recurring payments and what falls due in the next 60 days.
- **Debts** (`/debts`): every debt with its monthly rate, annual cost rate,
  real rate and what is left to pay in today's money. A loan is added from its
  papers, with the rate or the installment (the rate is then worked out), as a
  new loan paid into an account, a loan taken before the ledger, or one whose
  balance is in the ledger already; its page shows the payment plan, records
  payments (early repayments too) and deletes its terms after a backup. Card
  installments by month and each card's balance split; paying several debts
  off by avalanche or snowball; the annual cost rate of a credit offer; cash
  or installments.
- **Investments** (`/investments`): returns of the portfolio and of each
  account, time- and money-weighted, in four units; risk with the value at
  risk, its backtests and a table of correlations; concentration by holding,
  bank and currency, and deposits against the TMSF limit. Any choice of
  accounts.
- **Rules** (`/rules`, next to the category review): the rules in the order
  they are tried; adding (text or regular expression, priority), deleting,
  applying them to the transactions without a category.
- **Charts:** the income statement's bars and the Sankey diagram are drawn in
  the browser (ECharts) with the palette's first three colours, checked for
  colour-vision deficiencies in both themes, with direct labels, a tooltip, a
  table view and a text alternative. In the interface the Sankey groups the
  categories under 2% of the budget as Other, so that no labels overlap.
- **Turkish:** about 440 new texts; numbers in the ratios, the backtest and the
  correlations follow the number format setting, and percentages keep each
  language's order.

### In the library, for the interface

- `define_loan` (`ledger/loans.py`) defines a loan for `finance loan add` and
  the interface alike: the account made when needed, the taxes of its kind,
  the rate worked out from an installment.
- The household ratios carry a key and their details (the reason an inflation
  figure is missing, for example), so the interface can word them in its
  language. `Inflation` remembers the CPI's last month.
- The names of the price sources moved to `reports/context.py`, shared by the
  command line and the interface; the Sankey's `build` takes a smallest share.

### Fixes

- A line meant for narrow screens (the account and category under a
  transaction's description) also showed on wide ones when the transaction
  had no separate payee.
- Wide tables had a light scroll bar in the dark theme.
- The README's examples and `examples/transactions_standard.csv` use generic
  shop and card names instead of real brands.

### Tests and documents

- 291 tests (279 before): every new page in both languages with templates
  that fail on any missing name, on the demo household and on a small ledger;
  adding, paying and deleting a loan, from its rate or its installment, and
  its form's mistakes; paying off and the calculators (a bank's published
  annual cost rate of 13.75%); card installments; rules from the interface;
  investments with and without investment accounts; the warnings in Turkish;
  folding small categories; the correlation table. The pages were also
  clicked through in Firefox (headless, WebDriver BiDi) in both languages and
  themes and at a phone's width, which found overlapping Sankey labels,
  tables cut off at the right, a subtitle shown twice and an untranslated
  inflation source.
- README rewritten for 04b, with two new pictures of the interface;
  `docs/METHOD.md` describes the interface's charts.

## 04a (2026-10-18)

Pull requests #6 and #7. Version 04a is the web interface: `finance ui` opens
the household's ledger in the browser, on this computer only, in English or
Turkish. Version 04 was split: 04b brings the reports, loans and investments
into the interface, 04c phones on the home network and the wall monitor.

### The interface

- **Pages:** the overview (net worth in four units, its monthly chart with a
  table view, this and last month's income, spending and savings rate, the
  payments of the next 30 days, the latest transactions, what needs
  attention); transactions (search while typing, filters, one transaction with
  its legs, plan and history; editing, deleting, adding all four kinds);
  importing (statements, card lists and CSV previewed line by line, the
  categories changeable before writing, every import undoable); the category
  review (suggestions from rules and the learned model, one by one or all
  confident ones, a rule from a line); accounts; the change history; settings.
- **Language and look:** English and Turkish (`web/locales/tr.json`; every
  text of the pages is translated, a test checks it), a light and a dark theme
  or the system's, the number format. The pages fit a phone's screen.
- **Safety:** 127.0.0.1 only; a random key per start, given to the browser
  through the login link and kept in an `HttpOnly`, `SameSite=Strict` cookie;
  the `Host` header checked against DNS rebinding; changes need this origin
  and a token derived from the key; a Content Security Policy without inline
  scripts or `eval`; no framing, no caching, no referrer to other sites.
  HTMX 2.0.11 and ECharts 6.1.0 are bundled, with their licenses and hashes
  (`web/static/vendor/VENDOR.md`).
- **Running it:** `finance ui` (`--port`, `--no-browser`), `finance ui --stop`,
  `finance ui --shortcut` for an icon on the desktop and in the application
  menu (Linux, Windows, macOS). A second `finance ui` opens the running one.
  Updating prices and building the demo run in the background with their
  progress on the page, which reloads itself when they end.
- New dependencies: FastAPI, uvicorn, Jinja2, python-multipart.

### In the library, for the interface

- **Editing transactions** (`update_transaction`, `finance txn edit`): the
  date, description, payee and note of any transaction, the amount of a
  simple one or a transfer, the category and account of a simple one; all or
  nothing.
- **The change history** (`ledger/history.py`, table `changes`,
  `finance txn history`): edits, changes of category, deletions, imports and
  undone imports, with the legs before and after.
- **Import records and undo** (tables `imports` and `import_transactions`,
  `finance imports list` and `undo`): which file added which transactions;
  undoing deletes them, the opening balance it made included.
- **Search** (`find_transactions`, `finance txn list --search`): in the
  description, payee and note, ignoring case and Turkish letters; a number
  also finds the amounts it equals.
- **Automatic backups** before imports, undo and deletions; the newest 20 are
  kept.
- **The category review** (`ingest/review.py`): every uncategorized
  transaction with a rule's or the model's suggestion; a refund may go back to
  an expense category.
- **What needs attention** (`reports/alerts.py`), `create_ledger`,
  `create_demo_ledger`; upcoming payments carry the parts of their labels, so
  the interface can word them in Turkish.
- Ledgers made by 03 get the new tables when they are opened.

### Fixes

- An uncategorized installment purchase on a card list was left out of the
  import's count of uncategorized lines.
- The demo household's shops have generic names instead of real chains
  (pull request #6).

### Tests and documents

- 279 tests (216 before): every page in both languages, with templates that
  fail on any missing name; the login, address, origin and token checks;
  adding, editing and deleting; imports with their preview, changed
  categories, card lists and undo; the review, accounts, settings, background
  tasks, the shortcut, the server's start and stop; the Turkish catalog
  against every text of the pages; the bundled files against their hashes.
  The pages were also clicked through in Firefox (headless, WebDriver BiDi),
  which found that `no-referrer` makes browsers send `Origin: null` with
  forms.
- METHOD.md §27, the interface: its checks, the change history, the chart's
  choices, the languages.
- README: the interface, with pictures of the demo household.

## 03 (2026-10-17)

Pull request #5. Version 03 is the investments module: fund prices from TEFAS
and share prices from Borsa İstanbul, time- and money-weighted returns in four
units, risk with a backtest of the value at risk, and concentration with the
deposit insurance check. It also reads Ziraat Bankası's credit card lists from
PDF.

### Card lists

- **PDF files** (`ingest/pdf.py`): the text of a PDF with the position of every
  piece. Pages that show slices of one tall drawing (a web page saved as PDF)
  are read once. pypdf is a new dependency.
- **The card list template** (`banks/ziraat_card.py`): every transaction block
  with its date, description and amount; installment notes with the purchase
  total, the installment's number and the purchase day; bill payments, the
  card's payments and refunds. The payee is the shop without the place.
- **Into the card's account:** the first installment of a purchase books the
  whole purchase with its plan; later installments of a purchase whose plan
  is in the ledger are skipped; installments of purchases made before the
  ledger are booked one by one.
- **Transfers seen from both sides:** `--payments-from` makes the card's
  payments transfers from that account. A transfer the ledger already has from
  the other account (the same two accounts, the opposite amounts, within three
  days) is not booked again, whichever statement comes first.

### Prices of funds and shares

- **TEFAS** (`prices/tefas.py`): daily fund prices from the site's JSON API, up
  to five years back, for commodities `TEFAS.<code>`.
- **Borsa İstanbul** (`prices/yahoo.py`): daily closes from Yahoo Finance for
  `BIST.<ticker>`. Yahoo adjusts past closes for later splits; the program turns
  them back into each day's price, so that they match the shares held that
  day.
- `finance price update` fetches both (`--only tefas` or `--only yahoo`); a
  split of a share the ledger held is reported until it is recorded.
- `finance split ACCOUNT RATIO`: a split or bonus issue ("bedelsiz")
  multiplies the shares through the trading account, so no value enters or
  leaves. `finance commodity add` takes the price sources `tefas` and `yahoo`.

### Returns, risk, concentration

- `finance returns`: the time-weighted return (Portfolio Performance's
  TTWROR: money in at the start of a day, out at its end) and the
  money-weighted return (XIRR) of the portfolio and of each account, in TRY,
  real TRY, US dollars and grams of gold. Cash flows are what crosses the
  portfolio's boundary; interest, dividends and investment fees are return.
- `finance risk`: volatility, the largest fall with its peak, bottom and
  recovery, one-day value at risk and expected shortfall (historical and
  normal), a rolling backtest with Kupiec's and Christoffersen's tests, and the
  holdings' volatilities and correlations (split-adjusted, on the days they
  were held).
- `finance concentration`: the shares by holding, institution and currency,
  the Herfindahl–Hirschman index, flags above 50 % (Ghostfolio's default),
  and every person's deposits at every bank against the TMSF insurance limit
  (650,000 TRY in 2024, 950,000 in 2025, 1,200,000 in 2026).
- The portfolio is every fund, stock, gold and foreign currency account by
  default; `--account` chooses others (a brokerage's cash account, for
  instance).

### Demo and documents

- The demo household buys a made-up fund every month and a made-up share
  every third month; the share splits two for one in the seventh month.
- METHOD.md §22–26: card lists, fund and share prices, returns, risk,
  concentration; with the papers of Kupiec, Christoffersen, Acerbi and Tasche,
  and the definitions of Portfolio Performance and Ghostfolio.
- DATA_SOURCES.md: TEFAS's new API, Yahoo's split adjustment, the layout of
  the card list.
- 216 tests (186 before), among them the spreadsheet function XIRR's example,
  Kupiec's acceptance regions as tabulated by Jorion, and a made-up card list
  PDF built like the bank's.

## 02 (2026-10-14)

Pull request #4. Version 02 is the debt module: loans with their payment
plans and annual cost rate, payments split into principal, interest and taxes
(also from bank statement lines), cash or installments, plans for paying off
several debts and the real burden of debt.

### Loans

- **Loans** (`core/loans.py`, `ledger/loans.py`): a liability account plus its
  terms: principal, the contractual monthly rate, the number of installments,
  the first due date, the method (equal installments or equal principal),
  KKDF and BSMV, fees, and the bank's number for the loan. New tables `loans`
  and `loan_payments`.
- **Payment plans** as banks print them: the annuity at the rate with KKDF and
  BSMV, interest on the balance each month, every part rounded to the kuruş,
  the last installment taking what is left. They reproduce the worked example
  of İş Bankası's note on the annual cost rate (888.49 a month, the last
  888.47). KKDF and BSMV default to 15 % each on consumer and vehicle loans
  and 0 on others; each loan keeps its own rates.
- **The annual cost rate** (yıllık maliyet oranı) by the formula of the EU
  consumer credit directive and the Turkish consumer credit regulation, with
  time in whole months and days. The bank's example gives 13.7504 %; the
  program 13.7506 %, less than a kuruş of present value apart.
- **The rate from an installment:** when the papers show the installment and
  not the rate, it is worked out from the installment.
- **Payments:** the planned split when the installment is paid as planned;
  otherwise interest and taxes first, one month's worth on the balance, the
  rest principal. Installments collected in parts share one month's interest;
  early repayments lower the principal only; whatever is paid beyond what is
  owed counts as interest. After a payment off the plan, the installments left
  are worked out from the ledger's balance.
- **Loans from before the ledger:** with `--opening-on` the installments due
  by that day count as paid and the account opens at the plan's balance.
- Commands: `finance loan add`, `loan list`, `loan schedule` (`--csv`),
  `loan pay` (`--extra` for an early repayment), `loan delete`.

### Bank statements

- The Ziraat Bankası template tells the kind of each line it can: card
  purchases, transfers (mobile and FAST), the bank's fees and the tax on them,
  cash withdrawals, bill payments (the company becomes the payee) and loan
  installments (the loan's number and the installment's number).
- An installment line of a loan defined with `--reference` is booked as that
  loan's payment, split into principal, interest and taxes. Loan numbers no
  defined loan has are listed after the import with the command to add the
  loan. Installment lines dated before the loan's start in the ledger are
  refused.
- The made-up statements in the tests have one line of each kind.

### Debt decisions

- `finance apr`: the annual cost rate of any offer, from its installments or
  its rate, with fees.
- `finance cash-or-installments`: the installments in today's money at what
  the money would earn (`--rate`, `--annual-rate`) or, by default, at the
  CPI's inflation of the last twelve months; and the rate the plan charges
  over the cash price.
- `finance payoff`: the defined loans and the debts named on the command line,
  paid off highest rate first (avalanche) or smallest debt first (snowball),
  against paying only the least amounts.
- `finance debt`: every debt with its rates, its annual cost rate, its real
  rate after inflation, the installments left and what they are worth in
  today's money; for cards, the installments billed in later months.
- `finance upcoming` lists loan installments too, overdue ones first.

### Demo and documents

- The demo household's consumer loan now has terms: it started five months
  before the ledger, and every installment is split into principal, interest
  and taxes. The household also pays back money borrowed from a friend.
- METHOD.md §16–21: payment plans, payments in the ledger, the annual cost
  rate, cash or installments, paying off several debts, the real burden of
  debt; with the directive, the regulation, the bank's note and studies of how
  people repay debts (Amar et al. 2011, Gal & McShane 2012, Brown & Lahey
  2015).
- DATA_SOURCES.md lists the kinds of statement lines the template
  recognizes.
- 186 tests (158 before).

## 01 (2026-10-12)

Pull requests #2 and #3. The project got its new name and became English and
platform-neutral; then version 01 brought bank statements in and explained
where the money goes: the Ziraat Bankası template, a learned categorizer,
installments, the income statement, the cash flow statement, a Sankey
diagram, recurring payments, household ratios and the decomposition of net
worth changes.

### Name, language and platforms (#2)

- The project is now called **financeproject** (it was Hane-Finans). The
  GitHub repository, the Python package (`financeproject`) and the command
  (`finance`) carry the new name.
- Everything in the repository is in English: code, messages, commands,
  account names, documentation and tests.
  - Account roots: `Assets`, `Liabilities`, `Equity`, `Income`, `Expenses`.
  - Account kinds: `checking`, `time_deposit`, `fx`, `gold`, `credit_card`,
    `consumer_loan`, … (`finance account kinds`).
  - Commands: `finance init`, `account add`, `expense`, `balance-sheet`,
    `networth`, … (`finance --help`).
- The setup no longer assumes Linux. Personal data lives in the user data
  directory of each operating system (found with `platformdirs`); the
  instructions show Windows, macOS and Linux.
- Numbers are written `1,234.56` by default; `finance config number-format
  "1.234,56"` switches to the Turkish style. Dates are shown as ISO
  (2026-10-09).
- The CSV import detects the delimiter and the decimal separator from the
  file. A file whose amounts are all ambiguous (`1.234`) needs `--decimal`.
- Ledgers made by 00 have Turkish account names and are refused with a clear
  message (schema version 2).
- Fixed: account paths such as `Assets:Bank:Checking` were printed with an
  emoji, because the terminal library read `:bank:` as an emoji code.
- The calculations did not change: on the same made-up household, version 00
  and the renamed code give identical net worth tables.

### Bank statements

- **Ziraat Bankası** account statements, as .xlsx or .html
  (`ingest/banks/ziraat.py`), written after a real export:
  - the lines are put oldest first; the bank's running balance must add up
    line by line and the printed debit and credit totals must match,
    otherwise nothing is imported;
  - the merchant of card purchases and the other person of mobile transfers
    become the payee;
  - the bank's receipt number goes into the import key, so the Excel and HTML
    downloads of the same period, or overlapping periods, are imported once;
  - only the table, the period, the currency and the totals are read; the
    account holder's name, address and IBAN are not.
- `finance import FILE --account ACCOUNT` recognizes the bank. `--opening`
  starts a new account at the balance before the statement's first line.
  After the import the ledger's balance is compared with the bank's closing
  balance (predicted on a dry run).
- Excel files are read with python-calamine; openpyxl refuses Ziraat's export.
- `tests/fixtures/make_ziraat_samples.py` writes made-up statements that copy
  the layout and the quirks of the real export (no cell references, an empty
  fill in the style sheet, a bot-protection script in the HTML).
- The CSV import and the statement import share one writer
  (`ingest/importer.py`): categories, duplicate keys, all or nothing.

### Categories

- A **learned categorizer** (`ingest/learn.py`): boolean multinomial naive
  Bayes on the words of the description and the payee, the whole payee, the
  account and the size of the amount. It learns from the ledger's own
  categorized transactions and is used after the rules, when it is at least
  80 % sure.
- `finance categorize` applies the rules and then the model to uncategorized
  transactions (`--dry-run` previews). `--evaluate` walks the ledger in date
  order and guesses each transaction from the earlier ones (prequential
  evaluation). On the demo household: 88.6 % right overall, 75.1 % of the
  guesses reached 80 %, and 98.1 % of those were right.
- `finance txn recategorize ID ACCOUNT` moves a simple transaction to another
  category; the model learns from the correction.
- `finance rule apply` is unchanged; rules can now be previewed.

### Installments

- `finance expense AMOUNT CATEGORY --from CARD --installments N [--first-due
  YYYY-MM]` books the purchase in full and stores its installment plan
  (`ledger/installments.py`, table `installment_plans`). The amount is split
  into equal parts, the remainder going to the first.
- `finance installments` lists the plans, the installments due in the coming
  months, and each card's balance split into installments of later months
  and the rest.

### Reports

- **Income statement** (`finance income-statement`): income and expenses by
  category and month, net saving and savings rate; `--depth`, `--real`,
  `--csv`.
- **Cash flow statement** (`finance cash-flow`): cash at the start and end of
  each month of the tier 0 accounts, with income received, expenses paid,
  investing, card payments, loans, exchange results and the revaluation of
  foreign currency cash (IAS 7).
- **Sankey diagram** (`finance sankey`, PNG): income sources → budget →
  expense categories and savings.
- **Change in net worth** (`finance change`): income, expenses, net saving,
  exchange results, opening balances and the revaluation of each commodity,
  in TRY, real TRY (with the inflation loss on the lira), USD or grams of
  gold. The split is exact (summation by parts; `core/decompose.py`).
- **Household ratios** (`finance ratios`): emergency fund, savings rate, debt
  payments, liquid and investment assets over net worth, inflation protection
  and debt over assets, with the benchmarks of Greninger et al. (1996).
- **Recurring payments** (`finance recurring`) found from the median gap and
  regularity of each payee's transactions, and the payments expected next
  (`finance upcoming`), card installments included.

### Demo household

- Shops as payees, two streaming subscriptions (one gets more expensive), a
  phone and an internet bill, a laptop in 6 and a washing machine in 9
  installments; the card is paid for the month's purchases plus the
  installments due. In the last two months a third of the card purchases stay
  uncategorized, for `finance categorize` to fix.

### Behaviour changes

- `finance import` takes bank statements as well as CSV files; its summary
  says "N were already in" and reports the learned categories.
- New dependency: `python-calamine`.
- The ledger gets a new table, `installment_plans`; existing ledgers of
  schema version 2 get it automatically when opened.

### Tests

- 158 tests (110 before): statements and the Ziraat template, the
  categorizer, installments, the decomposition (a hand-worked example and a
  property test on random ledgers), the income and cash flow statements,
  ratios, recurring payments, the Sankey diagram and the new commands.

## 00 (2026-10-09)

The first version. The foundation of the program: a double-entry ledger,
exchange rate, gold and CPI data, net worth in four units. The plan and the
reasons: the roadmap and the design principles in the README.

### Structure

- Python package `hane_finans` (renamed to `financeproject` after 00). Layers:
  - `core`: pure calculations; no database, no network
  - `ledger`: SQLite + SQLAlchemy
  - `prices`: data sources
  - `ingest`: importing
  - `reports`: reports
  - `cli`: command line
- Command line `finans` (Typer + Rich). The commands were in Turkish; account
  and person names can be typed without Turkish letters.
- 106 pytest tests:
  - saved real TCMB and Frankfurter answers
  - random ledgers with Hypothesis
  - a check against TurkStat's 2005–2026 CPI series
  - the command line tried end to end

### Ledger

- Double entry with signed amounts (assets and expenses +, liabilities, income
  and equity −). The postings of a transaction add up to zero in every unit.
  A posting left without an amount takes the balance.
- Amounts are `Decimal`, stored as text in the database; no floats. Each unit
  has a limit on decimal places: TRY 2, grams of gold 4.
- Buying and selling currency, gold and funds goes through Selinger's trading
  accounts. A transaction balances in each unit on its own, and currency or
  price effects can be separated later.
- Account kinds, liquidity tiers and debt terms:
  - assets: cash, checking, time deposit, foreign currency, gold, fund, stock,
    private pension (BES)…
  - debts: credit card, overdraft (KMH), consumer loan, mortgage, vehicle
    loan…
  - the account's owner (a person) or a shared account
  - institution
  - opening and closing dates
- Helpers:
  - opening balance (natural sign)
  - expense, income, transfer
  - currency/gold exchange (the rate goes into the note)
  - general transaction

### Prices and CPI

- **Currencies:** the TCMB daily XML bulletin, no key. Valuation uses the forex
  buying rate; the price date is the bulletin date. With an EVDS key a range
  comes in one request (`TP.DK.USD.A.YTL`, `TP.DK.EUR.A.YTL`).
- **Gold:** Frankfurter v2 XAU/USD. The average of about fourteen central
  banks, since 1999, no key. Stored per gram in USD; the TRY price follows from
  USD/TRY.
- **CPI:**
  - EVDS3 `TP.TUKFIY2025.GENEL` (2025=100, with a key).
  - Without a key, the monthly changes on the TCMB inflation page are chained
    and scaled so that the 2025 average is 100.
  - A copy of the TCMB table ships with the package (2005-01 – 2026-09).
  - The chained index matches all 249 published annual changes within 0.037
    points (0.008 on average).
- **The move to EVDS3:** EVDS moved to evds3 in 2025. The key now goes in the
  `key` HTTP header; the old `TP.FG.J0` and `TP.MK.KUL.YTL` series were
  archived. The client was written for this.
- **Price priority:** an automatic update never overwrites a price entered by
  hand. For the CPI the order is EVDS > TCMB table > bundled copy.

### Valuation and reports

- **Net worth in four units:**
  - TRY: the headline unit
  - real TRY: in the prices of the latest CPI month. The daily price level is
    interpolated log-linearly between CPI values placed in the middle of each
    month.
  - USD
  - grams of gold
- **Prices are never guessed:**
  - An asset without a price is left out of net worth with a warning.
  - A price older than 7 days is marked "stale".
  - Each value is shown with its price date and source.
- **Liquidity:** assets by tier, short- and long-term debt, liquid net assets.
- **Breakdown by person:** the balance sheet of one person or of the shared
  accounts.
- **Reports:**
  - net worth over time, monthly, weekly or daily, with CSV output.
  - a PNG chart. The four units have separate panels; one axis each, no dual
    axes.

### Import and rules

- **CSV:** the standard layout or a column mapping.
  - The amount can be one column, or money in and out in separate columns.
  - Lines before the header can be skipped.
  - The date format can be given, and the sign can be inverted.
  - The encoding is detected (UTF-8, Windows-1254, ISO-8859-9).
- **Duplicate check:** each row has an import key (a hash of the account,
  date, amount, description and the occurrence number of identical rows). The
  same or overlapping statements are not added twice.
- **All or nothing:** if any row is invalid, nothing is written. A dry run
  previews the import.
- **Categorization rules:** text or regex, by priority. They can also be
  applied to uncategorized transactions later.

### Privacy and tools

- **Location:** personal data lives outside the repository; files are created
  readable only by the user. `.gitignore` is a second safety net.
- **EVDS key:** read from an environment variable or from a settings file
  readable only by the user.
- **Backup:** a consistent copy through SQLite's backup API.
- **Demo household:** a made-up household goes into a separate ledger; writing
  it into the real ledger is refused.
- **Status:** a summary of the ledger, including the check that every unit
  sums to zero.
