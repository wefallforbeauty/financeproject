# Method (version 10)

This document gives the definition, formula and source of everything the
program computes. A section is added whenever a new model is.

## 1. Double-entry ledger

A transaction $T$ is made of postings (legs). Each posting carries an account
$a$, a commodity $c$ and a signed amount $x$. The basic rule:

$$\forall c:\quad \sum_{p \in T, c_p = c} x_p = 0$$

Sign convention (the same as Beancount and ledger):

| Account type | Increase | Example |
|---|---|---|
| Asset | + | bank balance 25,000 → +25,000 |
| Expense | + | 450 TRY of groceries → +450 |
| Liability | − | 3,500 TRY of card debt → −3,500 |
| Income | − | 65,000 TRY salary → −65,000 |
| Equity | − | the counterpart of opening balances |

The balance of account $a$ in commodity $c$ at the end of day $t$ is
$B_{a,c}(t) = \sum x_p$ over the postings dated on or before $t$. Since every
transaction balances in every commodity, all accounts together sum to zero in
every commodity. Valued with any price vector $P(t)$, the total is zero too:

$$\underbrace{\sum_{a \in A \cup L}\sum_c B_{a,c}(t) P_c(t)}_{\text{net worth}} = -\sum_{a \in Q \cup I \cup X}\sum_c B_{a,c}(t) P_c(t)$$

Here A, L, Q, I and X are the asset, liability, equity, income and expense
accounts. The tests check this identity on randomly generated ledgers
(Hypothesis). `finance status` shows that every commodity sums to zero.

Amounts are kept as `decimal.Decimal` and written to SQLite as text: binary
floating point (0.1 + 0.2 ≠ 0.3) is never used in the ledger. Each commodity
has a limit on decimal places (TRY 2, grams of gold 4).

## 2. Several commodities: trading accounts

Buying currency or gold turns one commodity into another. Following Selinger,
each commodity has a trading account (`Equity:Trading:<CODE>`), so that the
transaction balances in each commodity on its own. Buying 1,000 USD for
49,126.70 TRY:

| Account | TRY | USD |
|---|---|---|
| Assets:Bank:Checking | −49,126.70 | |
| Equity:Trading:TRY | +49,126.70 | |
| Equity:Trading:USD | | −1,000 |
| Assets:FX:USD | | +1,000 |

If the dollar later costs 50 TRY, the trading accounts are worth
49,126.70 − 50,000 = −873.30 TRY. A negative equity balance is a credit: this
is an unrealized currency gain of 873.30 TRY. These accounts make it possible
to split a change in net worth into saving, exchange results and revaluation
(§9).

## 3. Valuation

- **Price:** $P_c(t)$ is the latest price known on day $t$. Weekends and
  holidays use the rate of the last business day.
- **Which rate?** The indicative **forex buying** rate of TCMB (ForexBuying).
  It is close to what you would get by selling the currency to a bank, a
  prudent value. Since the same rate is used for reporting in USD, a
  1,000 USD account shows exactly 1,000 USD in the USD view.
- **Cross rates:** a commodity without a direct TRY price is converted through
  one intermediate currency. Grams of gold:

  $$P_{gold}(t) = \frac{\text{XAU/USD}(t)}{31.1034768} \times \text{USD/TRY}(t)$$

  31.1034768 g is one troy ounce. Since the TRY price of gold and the USD unit
  use the same USD/TRY rate, the two views agree:
  $NW_g = NW_{USD} \cdot 31.1034768 / (\text{XAU/USD})$.
- **Stale and missing prices:** the age of a price is the date of its oldest
  leg. If it is older than 7 days, the value is marked "stale". An asset
  without any price is **not guessed**: it is left out of net worth and a
  warning is shown.

## 4. Net worth in four units

$$NW_{TRY}(t) = \sum_{a \in A \cup L}\sum_c B_{a,c}(t) P_c(t)$$

$$NW_{real}(t) = NW_{TRY}(t)\cdot\frac{CPI(b)}{CPI(t)} \qquad NW_{USD}(t) = \frac{NW_{TRY}(t)}{P_{USD}(t)} \qquad NW_{g}(t) = \frac{NW_{TRY}(t)}{P_{gold}(t)}$$

$b$ is the base month: by default the latest published CPI month. Real TRY
reads as "in September 2026 prices". TRY is the headline unit; the other three
measure the same wealth with different yardsticks. Under high inflation, and
with currency and gold moves, they drift apart noticeably.

## 5. CPI

### 5.1 The series

From the January 2026 data on, TurkStat (TÜİK) publishes the CPI (TÜFE) with
base year 2025=100 and the COICOP-2018 classification (13 main groups). Past
data were moved to the new base; monthly and annual rates of change did not
change. The current series on EVDS is `TP.TUKFIY2025.GENEL` (from 2005-01).
The old `TP.FG.J0` (2003=100) ended in January 2026 and is archived.

### 5.2 Without a key: chaining

The TCMB page gives the annual and monthly % change of each month. The index
level is built by chaining the monthly changes, and scaled so that the 2025
average is 100:

$$I_m = I_{m-1}\left(1 + \frac{r_m}{100}\right), \qquad \frac{1}{12}\sum_{m \in 2025} I_m = 100$$

**Accuracy.** The published monthly changes are rounded to 0.01 points, so the
error of each month is at most ±0.005 points. Its effect was measured directly:
the annual changes computed from the chained index match all 249 annual
changes published by TCMB **within 0.037 points, 0.008 on average**
(`tests/test_inflation.py`). January 2026 comes out exactly: +4.84 % monthly,
+30.65 % annual. With an EVDS key, TurkStat's official levels are used.

### 5.3 Splicing different bases

Two bases of the same chained index differ by a constant factor. When an older
series is spliced onto a newer one, the factor is the mean ratio over the
common months (at least 6); the newer series wins where both exist
(`core.inflation.splice`).

### 5.4 The daily price level

The monthly CPI measures the average price level of the month, so it is placed
in the middle of the month: $t_m$ = first day of the month $+ (n_m - 1)/2$
days. Days in between are interpolated log-linearly:

$$\ln P(t) = (1-w)\ln I_m + w \ln I_{m+1}, \qquad w = \frac{t - t_m}{t_{m+1} - t_m}$$

- **Before the series starts:** the first month's value is used.
- **After the middle of the last month:** the last value is held. Later
  inflation is not known yet, and the report says so.

The reference index of inflation-indexed bonds (for example US TIPS, 31 CFR 356
Appendix B) also spreads the monthly CPI over the days linearly. There a lag of
two to three months is used because payments are computed from it. Here the
aim is to measure purchasing power, so no lag is used.

The difference is small but matters under high inflation. Converting a value
of 31 August 2026 into September prices:

- interpolation gives a factor of 1.0093;
- "every day uses its month's index" gives 1.0184.

The second method can be chosen with `--cpi-method monthly`.

### 5.5 The Fisher equation

The real interest rate or real return is $(1+i)/(1+\pi) - 1$ (Fisher 1930). The
real cost of a loan uses it (§21). The returns in real TRY (§24) are taken from
values at constant prices, which comes to the same.

## 6. Liquidity

| Tier | Meaning | Default account kinds |
|---|---|---|
| 0 Immediate | usable the same day | cash, checking, foreign currency |
| 1 Within a week | ≤ 1 week, at market price | time deposit, gold, fund, stock |
| 2 Restricted | can be withdrawn at a cost | private pension (BES), money owed to you |
| 3 Illiquid | takes months | real estate, vehicle, other |

Each account's tier can be changed (`--tier`). Debts have two terms:

- **Short-term:** credit card, overdraft (KMH), money owed to people.
- **Long-term:** loans.

**Liquid net assets** = assets in tiers 0 and 1 − short-term debt.

In household finance the liquidity ratio (liquid assets / monthly expenses) is
established by DeVaney (1994) and Greninger et al. (1996); it is computed with
the other household ratios (§12).

## 7. Import

Every row has an import key:

$$k = \text{SHA-256}\big(\text{account} \mid \text{date} \mid \text{amount} \mid \text{reference or description} \mid n\big)$$

- The account and description are folded (case and Turkish letters removed).
- The amount is normalized (450.00 and 450 count as the same).
- The bank's own number for the line (a receipt number) is used instead of the
  description when the statement has one, so the same statement in two formats
  gives the same keys even if their descriptions differ in spacing.
- $n$ is the occurrence number of identical rows in the same file.

Therefore:

- Two identical purchases on the same day are both recorded.
- Importing the same file again adds nothing.
- Rows that two overlapping statements share are counted once.

**Limit:** without a reference number, a row whose description a bank writes
differently in two statements is taken as new. Bank statements with balances
are checked as in §8.

The decimal separator of a CSV file is detected from all its amounts together
(`core.money.infer_decimal_separator`): a value with both separators, a
repeated separator, or one separator not followed by exactly three digits
decides it. A file whose amounts are all like `1.234` (1,234 or 1.234?) has to
be given the separator explicitly; values that disagree are an error.

An amount typed by hand has no column to be compared with
(`core.money.typed_amount`). One separator with three digits after it is read
as the number format in use writes it: where thousands are written with a dot,
`1.250` is 1,250. Where the dot is the decimal point, `12.345` is 12.345 (grams
of gold), but `10.000` and `1.250` are refused, and both meanings are named:
nobody types the last zero of 10 or 1.25, so it is more likely thousands in the
other format, and a guess would be wrong by a factor of a thousand. A thousands
separator always has to separate thousands (with a decimal comma `12.50` is an
error, not 1250), and percentages are read without thousands (`3.495` is three
and a half per cent).

Categorization rules ignore case and Turkish letters. Rules are tried by
priority and the first match wins. A rule that points to the account the
statement is of, or to an account in another unit, is passed over.

The two statements of a transfer between one's own accounts are one
transaction in the ledger: §22.

## 8. Bank statements

A bank template (`ingest/banks/`) reads a bank's export into a list of lines:
date, description, signed amount, the balance after the line, the bank's
reference number and, when it can be read from the description, the payee.
Before anything is imported:

1. **Order.** Banks list the newest line first or last. Of the two orders whose
   dates do not decrease, the one in which every balance equals the previous
   balance plus the line's amount is taken:
   $B_k = B_{k-1} + x_k$. Lines of the same day are therefore ordered by the
   balances, not guessed.
2. **Running balance.** If neither order satisfies the equation, a line is
   missing or was read wrongly, and nothing is imported.
3. **Totals.** The printed sums of the money-out and money-in lines must equal
   the sums of the lines read.

The balance before the first line, $B_1 - x_1$, can start a new account
(`--opening`). After the import the ledger's balance of the account on the last
day of the statement's period, or today if the period is not over yet, is
compared with the bank's closing balance; on a dry run the comparison uses the
balance the import would produce. This is the bank reconciliation of
bookkeeping, done for every statement.

**Ziraat Bankası** (`banks/ziraat.py`). The table has the columns Tarih,
Fiş No, Açıklama, İşlem Tutarı (Tutar in HTML) and Bakiye, newest line first,
with the period, the currency and the debit/credit totals around it. The
description tells the kind of most lines: card purchases (the merchant between
`İŞYERİ:` and `MUTABAKAT:` becomes the payee), transfers (a mobile transfer
starts with the other person's name), the bank's fees, cash machine
withdrawals, bill payments (the company before `Abone no`) and loan
installments (the loan's number and the installment's number, §17). Only the
table, the period, the currency and the totals are read. Details:
[DATA_SOURCES.md](DATA_SOURCES.md). Credit card lists, which have no balances,
are read from PDF (§22).

## 9. Why net worth changed

Let a group of accounts hold $q_c(t)$ units of commodity $c$, and let
$V_c(t)$ be the value of one unit in the unit of account (TRY, real TRY, USD or
grams of gold). The group is worth $W(t) = \sum_c q_c(t) V_c(t)$. Between
$t_0$ and $t_1$ transactions change the holdings on the dates
$\tau_1 \le \dots \le \tau_n$. Summation by parts gives an exact identity:

$$W(t_1) - W(t_0) = \underbrace{\sum_{k}\sum_c \Delta q_c(\tau_k) V_c(\tau_k)}_{\text{flows, at the prices of their day}} + \underbrace{\sum_c \sum_{j} q_c(s_j) \big[V_c(s_{j+1}) - V_c(s_j)\big]}_{\text{revaluation}}$$

with $s_0 = t_0$, the $s_j$ the transaction dates and the last $s$ equal to
$t_1$. Because every transaction balances in every commodity, the flow into
the group equals minus the value of its legs outside the group. For the whole
balance sheet those counterparts are:

| Counterpart | Line |
|---|---|
| Income accounts | income |
| Expense accounts | expenses |
| `Equity:Trading:*` | exchange results: what buying or selling currency, gold or funds gained or lost against the market price of that day (the spread) |
| `Equity:Opening Balances` | opening balances: accounts that entered the ledger, not a real change |

Income minus expenses is **net saving**, the "active saving" of the household
literature (Juster et al. 2006). The revaluation term holds the holding gains
and losses of each commodity. The split is the household version of national
accounting, where a sector's change in net worth is split into saving and
capital transfers, other changes in volume, and nominal holding gains (SNA
2008, ch. 12).

**Units.** $V_c(t)$ is the TRY price $P_c(t)$ divided by the numeraire's price:
by $P_{USD}(t)$ for dollars, by $P_{gold}(t)$ for grams of gold. In real TRY,
$V_c(t) = P_c(t) \text{CPI}(b)/\text{CPI}(t)$, so the lira itself has a value
that falls with inflation. Its revaluation term is the purchasing power that
inflation took from the lira held; it corresponds to the SNA's split of
nominal holding gains into **neutral** ones (keeping pace with the general
price level) and **real** ones (SNA 2008, §12.76): in real terms only the real
holding gains remain.

**Exactness.** The identity holds to rounding for any prices; the tests check
it on random ledgers in TRY and in dollars, and that both ends equal the
balance sheet. A commodity without a value on a day where one is needed is
left out of the group with all its legs; what moved between it and valued
commodities is shown as moved to or from assets without a price.

## 10. Income statement and cash flow

The **income statement** values every income and expense posting on its own
day (TRY, or real TRY in the prices of the base month) and sums them by
category and month. Net saving is income minus expenses, the savings rate net
saving over income.

The **cash flow statement** applies §9 to the cash accounts only: asset
accounts of liquidity tier 0 (cash, checking, foreign currency accounts). Their
counterparts are grouped as in a company's statement of cash flows (IAS 7):

| Counterpart | Line |
|---|---|
| Income and expense accounts | operating: income received, expenses paid |
| Other asset accounts (time deposits, gold, funds, pension) | investing |
| Credit cards and overdraft | card payments |
| Loans | loans |
| Trading accounts | exchange results |

A credit card purchase does not move cash on the day it is made; the cash
leaves when the card is paid. That is why the operating cash flow differs from
the income statement's net saving, and why card payments have their own line.
Foreign currency held as cash is revalued every day; that term is the "effect
of exchange rate changes on cash" of IAS 7 §28, needed to reconcile the cash at
the start and at the end of each month.

## 11. Installments

A card purchase in $n$ installments is booked in full on the day it is made:
the expense and the debt exist from that day on (accrual). The plan splits the
amount into $n$ equal parts rounded down to the kuruş, the remainder going to
the first part:

$$a_1 = A - (n-1)\left\lfloor \frac{A}{n} \right\rfloor_{0.01}, \qquad a_2 = \dots = a_n = \left\lfloor \frac{A}{n} \right\rfloor_{0.01}$$

so 1,000 in 3 is 333.34 + 333.33 + 333.33. Part $k$ falls due in month
$m_1 + k - 1$, where $m_1$ is the month after the purchase unless given. The
card's balance then splits into the installments of later months (debt not
billed yet) and the rest, and the schedule gives the installment load of the
coming months. Installments that fall due count as debt payments in the
household ratios (§12): they are purchases financed by the card.

## 12. Household financial ratios

Greninger, Hampton, Kitt and Achacoso (1996) asked 156 financial planners and
educators in three Delphi rounds which ratios and values describe a
financially healthy family. Their "financial well-being profile" (Table 2) is
used as published:

| Ratio | Definition | Benchmark |
|---|---|---|
| Emergency fund | liquid assets / monthly expenses | ≥ 2.5 months |
| Savings rate | (income − expenses) / income | ≥ 10 % |
| Non-mortgage debt payments | (loan payments + card installments due) / after-tax income | ≤ 15 % reasonable, ≥ 20 % danger |
| All debt payments | the same with mortgage payments | ≤ 35 % reasonable, ≥ 45 % danger |
| Liquid assets / net worth | | ≥ 15 % |
| Investment assets / net worth | | ≥ 50 % |
| Inflation protection | % growth of net worth / % CPI inflation over a year | ≥ 2 |

Definitions, after the paper: liquid assets are cash and cash equivalents
(cash, checking and time deposits, foreign currency accounts; gold, funds and
stocks are shown in a wider variant); investment assets are gold, funds,
stocks and private pension savings; monthly expenses include debt repayment,
so the loan principal repaid is added to the expenses; debt payments are loan
principal plus the interest and fees paid with it. Debt over assets is shown
as well: a household with negative net worth is insolvent (DeVaney & Lytton
1995).

**Which months.** Income, expenses and debt payments are those of the last
twelve whole months (or the number asked for) before the day of the balances,
or of as many whole months as the ledger has, and the report says which. A
month that is not over is left out: its salary may have come and most of its
expenses not, which would move the ratios from one week to the next. A ledger
whose income and expenses begin in the first seven days of a month has the
whole of that month. Before its first whole month is over, the days since the
first entry are taken for the part of a month they are, and with less than half
a month nothing is said about the expenses of a month.

**Limits.** The benchmarks come from US planners in 1996, so they are signals
for a closer look, not rules. Salaries are recorded after tax, which matches
the paper's debt ratios (after-tax income) but not its savings ratio (gross
income; the paper found the same 10 % median for both). Inflation protection
compares the twelve months up to the latest published CPI month and needs net
worth a year earlier; what an account held when it was added to the ledger
since then is not counted as growth.

## 13. Recurring payments

The transactions of one payee (or description, digits removed), category and
direction form a candidate series. With the gaps $g_i$ between consecutive
dates:

1. The median gap selects a period:

   | Period | Median gap (days) | Tolerance (days) | Least occurrences |
   |---|---|---|---|
   | weekly | 5–9 | ±2 | 3 |
   | every 2 weeks | 12–16 | ±3 | 3 |
   | monthly | 26–35 | ±6 | 3 |
   | every 2 months | 55–66 | ±8 | 3 |
   | quarterly | 84–98 | ±10 | 3 |
   | every 6 months | 170–196 | ±15 | 2 |
   | yearly | 350–380 | ±20 | 2 |

2. At least 75 % of the gaps must lie within the tolerance of the period's
   nominal length.
3. A series of two occurrences also needs amounts within 10 % of each other,
   so that two visits to a shop half a year apart do not count.

The median is robust to a single late, early or doubled payment.

**The amount** is "fixed" when it stays the same (within 2 %) from one payment
to the next, apart from at most one change in three payments: a subscription,
a rent or a salary between two raises. A change holds if the payment after it
is not back at the amount before (a bonus is); one that came with the last
payment is taken to hold, unless more of the earlier changes did not than did.
The amount expected next is the one that holds now. An amount that is not fixed
is "variable", and the median of the last three is expected.

**The next date** is one period after the last one. For calendar periods the
payments have a day of the month: the one the last three are nearest to,
counted across the end of the month, where the last day of a month stands for
the days it does not have. A rent paid on 1 February, 1 March and 31 March is
due on the 1st, one paid on 31 January, 28 February and 1 April on the last
day. A payment made up to ten days before that day is that day's, paid early; one
made before that is the month before's, paid late. The later dates are counted
from there and not from each other, so that the 31st does not become the 28th
after a February.

A series is late once its date has passed by more than the tolerance, and
stopped once a whole period has passed; until it is late, a payment whose day
has passed is listed as not entered yet. `finance upcoming` lists the expected
payments of the next days, those whose day has passed and the card installments
falling due.

## 14. Learned categories

The categorizer is a multinomial naive Bayes text classifier with Laplace
smoothing (McCallum & Nigam 1998; Manning et al. 2008, ch. 13). A transaction
$d$ with the set of features $F(d)$ gets the category

$$\hat c = \arg\max_c \Big[\log P(c) + \sum_{f \in F(d) \cap V} \log \frac{N_{cf} + 1}{N_c + |V|}\Big]$$

where $N_{cf}$ counts the training transactions of category $c$ with feature
$f$, $N_c = \sum_f N_{cf}$ and $V$ is the vocabulary. Each feature counts once
per transaction ("boolean" multinomial naive Bayes). The features are:

- the words of the description and the payee, folded, of at least two
  characters with at least one letter (receipt and card numbers are dropped);
- the whole payee as one feature;
- the balance-sheet account the money moved through;
- the size of the amount in half-decade bins.

Money out is only compared with categories that money out went to before, and
money in likewise. Without a known word the model makes no guess. The guess is
applied when its posterior probability reaches 80 %.

**Evaluation.** Naive Bayes probabilities are known to be poorly calibrated
(Zadrozny & Elkan 2001), so the threshold is checked empirically, with
prequential ("test then train") evaluation (Dawid 1984): the ledger is walked
in date order, each transaction is guessed from the earlier ones only, and
then learned. On the demo household (the year of the README, 207 categorized
transactions, shops with generic names):

| Measure | Value |
|---|---|
| Right, among all guesses | 90.8 % |
| Guesses reaching 80 % | 78.7 % of the transactions |
| Right, among those | 98.7 % |

Beancount's smart_importer uses a linear support vector machine on similar
features. Naive Bayes was chosen because it needs no extra dependency, learns
one transaction at a time and works with few examples.

## 15. Sankey diagram

Income accounts on the left flow into the period's budget in the middle, which
flows to the expense categories and to savings on the right (or, when expenses
exceed income, the gap comes from savings on the left). Band widths are
proportional to the amounts (Schmidt 2008). Up to nine expense categories are
shown; when there are more, the eight largest stay and the rest are grouped as
Other (five and four for income). Colours follow the role of
a flow (income, expense, savings), not the category, so the diagram needs no
legend; every node is labeled with its amount and share of income.

The interface draws the same diagram in the browser. There it also groups the
categories under 2% of the budget as Other (keeping the three largest and
never folding a single one), so that each node keeps a label of one line
without overlapping its neighbours; a label that would still overlap is
hidden, and on a narrow screen the labels give the names only. The amounts
are in the pointer's tooltip and in a table under the diagram.

## 16. Loans: payment plans

The contract states a monthly interest rate $r$. On consumer and vehicle loans
the state also takes KKDF (Kaynak Kullanımı Destekleme Fonu, the Resource
Utilization Support Fund) and BSMV (Banka ve Sigorta Muameleleri Vergisi, the
Banking and Insurance Transactions Tax) as fractions $k$ and $b$ of every
interest payment; loans for buying a home are exempt from both. The
installment of an annuity loan uses the gross rate $g = r(1 + k + b)$:

$$A = \left[ P \frac{g}{1 - (1+g)^{-n}} \right]_{0.01}$$

Each month splits the installment, every part rounded to the kuruş:

$$I_j = [B_{j-1} r], \qquad K_j = [I_j k], \qquad S_j = [I_j b], \qquad P_j = A - I_j - K_j - S_j, \qquad B_j = B_{j-1} - P_j$$

and the last installment repays the principal that is left, $P_n = B_{n-1}$.
With equal principal, $P_j = [P/n]$ and the installment falls month by month.
This reproduces the payment plans banks print: the worked example of İş
Bankası's note on the annual cost rate, 10,000 TRY at 1 % a month for 12
months, gives 888.49 a month (the last 888.47) and 661.86 of interest; 100,000
TRY at 3.49 % with 15 % KKDF and 15 % BSMV gives 6,924.20, of which the first
month is 2,387.20 principal, 3,490.00 interest and 523.50 of each tax (the
annuity formula itself: Kellison 2009, ch. 3 and 5).

Rates are parameters of each loan, because they change by law: banks'
pre-contract forms from before 2023 show BSMV on consumer loans at 5 %, newer
ones at 15 %. The defaults are 15 % and 15 % for consumer and vehicle loans
and 0 for other loans; the bank's pre-contract information form (sözleşme
öncesi bilgi formu) has the loan's own figures. When the papers show the
installment but not the rate, $g$ is the root of $P = A (1 - (1+g)^{-n})/g$
(bisection) and $r = g/(1 + k + b)$.

## 17. Loan payments in the ledger

A loan is a liability account plus its terms (`ledger/loans.py`). A payment is
one transaction: the paying account $-x$, the loan's account $+P$ (principal),
and the interest and the taxes as expenses (one account, or two).

- **As planned.** When the planned installment is paid while the ledger owes
  exactly what the plan says, the plan's own split is used.
- **Otherwise** interest and taxes are paid first and the rest repays
  principal: one month's worth on what was owed when the installment's month
  began. When a bank collects an installment in parts, the parts share that
  month's interest: each pays what the earlier ones left of it.
- **An early repayment** outside the installments lowers the principal only.
- **More than is owed** (late interest, fees) is booked as interest; a
  payment typed by hand is refused instead.
- **After a payment off the plan** the installments left are worked out again
  from the ledger's balance, with the same rate and number of installments
  (the bank may shorten the term instead).
- **A loan from before the ledger** (`--opening-on`): the installments due by
  that day count as paid and the account opens at the plan's balance after
  them, or at the balance given.

On a Ziraat Bankası statement an installment line reads
`<loan number> hesap <n>. taksit ödeme tutarı`. Once a loan has its number
(`--reference`; spaces, dashes and case do not matter), such a line is booked
as a payment of installment $n$ split as above. The import key stays the
line's own, so importing the statement again adds nothing.

## 18. The annual cost rate

The annual cost rate (yıllık maliyet oranı) is the annual rate $X$ at which
what the borrower receives and what they pay back are worth the same:

$$\sum_k C_k (1+X)^{-t_k} = \sum_l D_l (1+X)^{-s_l}$$

$C_k$ are the amounts paid out to the borrower, $D_l$ the installments, fees
and other charges, and $t_k$, $s_l$ the times in years from the first flow.
This is the APR of the EU consumer credit directive (2008/48/EC, Annex I),
which the Turkish consumer credit regulation (Tüketici Kredisi Sözleşmeleri
Yönetmeliği, 2015) takes over. Time is counted in whole months back from each
flow's date, a month being 1/12 year, and the days left over are divided by
the length of the year that ends on the last of them (365, or 366 when that
year holds 29 February). The root is found by bisection.

İş Bankası's note works through 10,000 TRY for 12 months at 1 % a month with a
50 TRY file fee and finds 13.7504 % (13.75 %). The program finds 13.7506 %;
the gap is less than one kuruş of present value, within the rounding of the
note's own working, and the tests check the result. Without fees the annual
cost rate is the gross monthly rate compounded, $(1+g)^{12} - 1$: 70.31 % for
the 3.49 % loan above, against 54.4 % for $12g$ and 41.9 % for $12r$.
`finance apr` computes it for any offer; `finance loan list` for every loan.

## 19. Cash or installments

Paying $C$ now or $n$ installments of $a$, the first in $m$ months: in today's
money the installments are worth

$$PV = \sum_{j=0}^{n-1} a (1+d)^{-(m+j)}$$

at the monthly rate $d$ that the money earns while it stays in the account
(a deposit rate after tax), or at the monthly rate of inflation, which compares
the two in real terms. Without a rate the program takes the CPI's change over
the last twelve months. The installments are cheaper when $PV < C$.
Equivalently, the plan's own rate is the internal rate of return $i$ of the
flows $+C, 0, \ldots, -a, \ldots, -a$ (what the installments charge over the
cash price), and the installments are cheaper when $i < d$. Installments "at
the cash price" charge nothing; at 30 % inflation a year, six of them starting
next month are worth about 7 % less than paying cash.

## 20. Paying off several debts

Given a monthly budget $M$ at least the sum of the least payments, every month
each debt grows by its rate (interest and taxes), each gets its least payment,
and the rest of the budget goes to one debt at a time:

- **avalanche:** the highest rate first. With a fixed budget, fixed least
  payments and no fees, this order pays the least interest;
- **snowball:** the smallest balance first. It pays more interest but clears a
  first debt sooner.

A debt paid off frees its least payment for the next one. The "as now" plan
pays only the least payments. A loan's least payment is its next installment
and its rate the gross monthly rate $g$; other debts take the rate and least
payment given (default 0). Early repayment fees are not counted.

Studies of how people repay debts find that many prefer to close small debts
first even when it costs more ("debt account aversion", Amar et al. 2011), and
that closing debts one by one helps people keep going (Gal & McShane 2012;
Brown & Lahey 2015). The program shows both orders and the cost of the
difference rather than choosing.

## 21. The real burden of debt

A debt in lira loses real value as prices rise. The installments left,
discounted at the expected inflation $\pi$ a year, are worth

$$PV = \sum_j A_j (1+\pi)^{-t_j}$$

in today's money, with $t_j$ in years as in §18. A loan's real interest rate
is $(1+g)^{12} / (1+\pi) - 1$ (Fisher, §5.5). $\pi$ defaults to the CPI's change
over the last twelve months; `--inflation` sets another expectation. These are
statements about purchasing power under that assumption, not forecasts: at
30 % inflation the 3.49 % loan above still costs 31 % a year in real terms.
`finance debt` lists every debt this way; a card's balance also shows how much
of it is installments billed in later months (§11). A loan in another currency
is listed in that currency and left out of the totals, the real rate and the
plans of §20: $\pi$ is the lira's inflation, not that currency's.

## 22. Credit card lists

**Reading a PDF.** A PDF page is text placed at coordinates. `ingest/pdf.py`
reads every piece of text with the origin of its text matrix in the drawing's
coordinates ($x' = a x + c y + e$, $y' = b x + d y + f$ for the current
transformation $[a b c d e f]$). Ziraat Bankası's internet banking prints
a web page: one tall drawing that every PDF page shows a clipped slice of, so
every page carries the same pieces. A page whose pieces equal an earlier
page's is read once.

**The card list** ("Kart Hareketleri", `banks/ziraat_card.py`). Each
transaction is a block anchored on its amount: a number written `1.234,56`
with a currency word at its right. The block reaches down to the next amount.
Left of the amount column are the day and short month (`17 Eki`), the year,
the description (one or more lines, pieces on the same height joined left to
right) and, for an installment, a note `(<total> TL İşlemin <i>/<n> Taksidi)`.
Text right of the amount (the page's buttons) and outside any block (the
holder's name above, the bank's address below) is not read. Spending has no
sign and becomes a negative change of the card's account; payments and
refunds carry `+`.

**Installments.** An installment line shows the month's part $a_i$ of a
purchase of total $T$ in $n$ parts, and the purchase day before the
description (`15/07`). The purchase month is the line's month minus $i-1$; its
year follows from that. The ledger books a purchase in installments in full on
its day (§11), so:

- if the card has a plan with the same $T$ and $n$ bought within 7 days of the
  purchase day, the line is already counted and is skipped;
- otherwise, for $i = 1$ the purchase is booked in full with a plan whose first
  installment falls in the line's month;
- otherwise ($i > 1$, a purchase made before the ledger) the line is booked as
  an expense of $a_i$, with a note; the following months are booked the same
  way when their lists are imported.

**Payments and transfers.** Money paid from the bank to the card stands on both
statements and is one transaction in the ledger, whichever statement comes
first (`ingest/transfers.py`). What says that a line is a transfer, and to
where, is a rule that points to an account of one's own, or `--payments-from`
for a card's payments; a line about which nothing is known may be one, too.
Before it is booked, its other side is looked for among the transactions of
exactly two legs with the opposite amount, at most 3 days away. It is

- *whole*, with both legs on accounts of one's own, entered by hand or booked
  from the other account's statement: the line adds nothing; or
- *waiting*: the other account's line alone, its second leg without a category.
  The line is what it waited for, and that leg goes to the line's account. The
  other end has to be known for this: a lone amount somewhere else could be
  anything.

Two lines of the same account's statements are never the two sides of one
transfer, however alike: an account shows each movement once, so a second
payment of the same sum two days later is a second payment. Lines whose other
end is known choose first, then those nearest in days, and no transaction is
the other side of two lines. The same is done later, when a line without a
category is given an account of one's own by a rule or by hand: if the other
side waits in the ledger, the two become one transaction (the history keeps a
copy of the one deleted); if the ledger has the whole transfer, nothing is
changed and the program says which transaction holds it.

## 23. Fund and share prices

**Funds** come from TEFAS (`prices/tefas.py`): one request per fund gives its
daily prices for 1, 3, 6, 12, 36 or 60 months back; the shortest look-back
reaching a week before the first day needed is asked for. Prices are TRY per
share with up to six decimals, read as decimals.

**Shares** come from Yahoo Finance's chart API (`prices/yahoo.py`). Its closes
are adjusted for later splits: after a bonus issue of 100 % every earlier close
is halved. The ledger holds each day's number of shares, so each close is
turned back into the price of its day:

$$P_t = \tilde P_t \prod_{s:\ t_s > t} \frac{\text{numerator}_s}{\text{denominator}_s}$$

over the splits $s$ after day $t$ (rounded to the kuruş for BIST). The request
always runs to today, because the adjustment covers every split up to now.

**Splits in the ledger.** `finance split` multiplies the shares held at the end
of the day before by the ratio $k$ (new shares per old share), dropping
fractions: $q' = \lfloor k q \rfloor$. The $q' - q$ new shares come from the
trading account of the share (§2), so no value crosses the portfolio's
boundary and the value stays the same while the price falls by $k$. A price
update reports a split of a share the ledger held on that day until such a
transaction is recorded.

## 24. Returns

**The portfolio** is a set of asset accounts: by default every fund, stock,
gold and foreign currency account. Its value at the end of day $t$ is
$V_t = \sum_{a,c} B_{a,c}(t) P_c(t)$ in TRY, every calendar day.

**Cash flows** are what crosses its boundary. A transaction with a leg in the
portfolio brings in or takes out
$F = -\sum_{p \notin \text{portfolio}} x_p P_{c_p}(t)$ over its other legs,
except the trading accounts (the units exchanged, §2) and the income and
expenses of the investments themselves (`Income:Interest`,
`Income:Dividends`, `Income:Investments`, `Expenses:Investments`), which are
return. Buying a fund with money from the bank is an inflow, a dividend paid
into a portfolio account is return, spending from a foreign currency account
is an outflow. A day's inflows $CF^{in}_t$ and outflows $CF^{out}_t$ are summed
separately.

**Time-weighted return.** As in Portfolio Performance's "true time-weighted
rate of return", inflows count at the start of the day and outflows at its
end:

$$1 + r_t = \frac{V_t + CF^{out}_t}{V_{t-1} + CF^{in}_t},\qquad \mathrm{TWR} = \prod_t (1 + r_t) - 1,\qquad \text{a year: } (1+\mathrm{TWR})^{365/D} - 1$$

over the $D$ days of the period. It measures the investments whatever was
added or taken out. With daily values the money bought during a day earns
that whole day's change: a purchase at the day's price counts as if made at
the previous close.

**Money-weighted return** (XIRR): the yearly rate $X$ with

$$-V_0 - \sum_t CF^{in}_t (1+X)^{-\tau_t} + \sum_t CF^{out}_t (1+X)^{-\tau_t} + V_D (1+X)^{-\tau_D} = 0,\qquad \tau_t = \frac{t - t_0}{365}$$

solved by bisection. It measures the investor's money and depends on when it
went in. On the example of the spreadsheet function XIRR the program gives
37.336 %.

**Units.** Every $V_t$ and flow is converted at its own day's rate: real TRY
by the CPI factor of §5.4, US dollars by USD/TRY, grams of gold by the TRY
price of a gram. The same formulas then give the return in that unit: the TWR
in real TRY is the return after inflation, in gold it is the return against
holding gold.

## 25. Risk

The portfolio's returns are taken on **market days**, the days with a price of
something it holds (or of the dollar a holding is priced through); the
calendar days in between fold into the next market day. All in TRY.

- **Volatility:** $\sigma = s(\ln(1+r)) \sqrt{252}$, the sample standard
  deviation of daily log returns for about 252 trading days a year.
- **Maximum drawdown:** with the growth index $I_t = \prod_{u \le t}(1+r_u)$,
  $\max_t \left(1 - I_t / \max_{u \le t} I_u\right)$ with the day of the peak,
  the bottom, and the first day back at the peak, if any (Magdon-Ismail &
  Atiya 2004).
- **Value at risk** at level $\alpha$ (95 %, 99 %), one day. Historical: with
  the returns sorted $r_{(1)} \le \dots \le r_{(n)}$ and
  $k = \lceil n(1-\alpha) \rceil$, $\mathrm{VaR} = -r_{(k)}$ and the expected
  shortfall $\mathrm{ES} = -\tfrac{1}{k}\sum_{j \le k} r_{(j)}$, the mean loss
  of the worst days (Acerbi & Tasche 2002). Normal: with the mean $\mu$ and
  standard deviation $\sigma$ of the returns and $z = \Phi^{-1}(\alpha)$,
  $\mathrm{VaR} = z\sigma - \mu$ and $\mathrm{ES} = \sigma \varphi(z)/(1-\alpha) - \mu$.
  In TRY: times the portfolio's last value.
- **Backtest:** each day's historical VaR from the 250 market days before it is
  compared with that day's return; a loss beyond it is an exception $h_t = 1$.
  Kupiec's (1995) test of the share of exceptions, $x$ of $n$ against
  $p = 1 - \alpha$:

  $$LR_{POF} = -2\ln\frac{(1-p)^{n-x} p^x}{(1-x/n)^{n-x} (x/n)^x} \sim \chi^2_1$$

  It reproduces the acceptance regions tabulated by Jorion (2007) for 255
  days: at 99 % fewer than 7 exceptions; at 95 % between 7 and 20.
  Christoffersen's (1998) test of independence uses the counts $n_{ij}$ of
  day pairs going from state $i$ to $j$, $\pi_{01} = n_{01}/(n_{00}+n_{01})$,
  $\pi_{11} = n_{11}/(n_{10}+n_{11})$ and $\pi = (n_{01}+n_{11})/\sum n_{ij}$:

  $$LR_{ind} = -2\ln\frac{(1-\pi)^{n_{00}+n_{10}}\pi^{n_{01}+n_{11}}}{(1-\pi_{01})^{n_{00}}\pi_{01}^{n_{01}}(1-\pi_{11})^{n_{10}}\pi_{11}^{n_{11}}} \sim \chi^2_1,\qquad LR_{cc} = LR_{POF} + LR_{ind} \sim \chi^2_2$$

  The p-values are $\mathrm{erfc}(\sqrt{LR/2})$ for one degree of
  freedom and $e^{-LR/2}$ for two. A p-value under 5 % says the VaR had too
  many (or too few) exceptions, or that they came in clusters.
- **Holdings:** each holding's volatility, largest fall and correlation with the
  portfolio use its prices on the market days it was held, in the units after
  the recorded splits (a price before a 2-for-1 split is halved), so that a
  split is not a fall. Correlations are Pearson's, between daily log returns on
  the days both are known.

## 26. Concentration

`finance concentration` looks at the financial assets (liquidity tiers 0–2,
§6), or at the accounts given:

- the shares $s_i$ by holding (commodity), by institution and by currency (a
  fund or share counts in the currency it is priced in);
- the Herfindahl–Hirschman index $H = \sum_i s_i^2$ over the holdings and the
  effective number of holdings $1/H$ (Hirschman 1964): 0.25 is as spread as
  four equal holdings;
- a flag when one investment (not a currency), one institution or one currency
  holds more than 50 % (`--threshold`), the default of Ghostfolio's X-ray
  rules for accounts and currencies;
- every person's deposits at every bank (checking, time deposit, foreign
  currency and gold accounts with a bank set), against the deposit insurance
  of the TMSF, per person and bank, principal and interest together:
  650,000 TRY in 2024, 950,000 in 2025, 1,200,000 in 2026. The limit is
  raised every year by the revaluation rate; `--insured-limit` gives another.
  A joint account's insurance is shared among its holders, which the ledger
  does not know.

## 27. The interface

`finance ui` serves a web application on the library (FastAPI, Jinja
templates, HTMX) with uvicorn on 127.0.0.1 only; nothing it shows is computed
differently from the command line.

**Who may use it.** Every web page open in a browser on this computer can send
requests to 127.0.0.1 too. Four checks keep them out:

- *Session.* A random key of 256 bits is made at every start. The browser is
  opened at `/login?token=…`, which puts the key into a cookie (`HttpOnly`,
  `SameSite=Strict`); every other page needs it. Cookies do not tell ports
  apart, so the cookie's name carries the port.
- *Address.* A site can point a name of its own at 127.0.0.1 and then read the
  answers as its own (DNS rebinding; Jackson et al. 2009). The `Host` header
  must therefore be `127.0.0.1:PORT` or `localhost:PORT`.
- *Changes.* A `POST` must carry a token derived from the key
  (HMAC-SHA-256), in a header (HTMX) or a form field, as in OWASP's
  synchronizer token pattern; and its `Origin`, when the browser sends one,
  must be this address. The referrer policy is `same-origin`: under
  `no-referrer` the Fetch Standard has browsers send `Origin: null` with form
  posts, which the origin check would refuse; other sites still get no
  referrer at all.
- *Scripts.* The Content Security Policy allows only the page's own scripts
  (`script-src 'self'`): no inline scripts or handlers, no `eval` (HTMX runs
  with `allowEval: false`). Inline style attributes are allowed, because
  ECharts's tooltip uses them. Frames are refused, pages are not cached.

An upload may be 25 MB at most; it waits in a folder only the user can read,
between the preview and the import, and is deleted after either.

**Changes are kept.** Every edit, change of category, deletion, import and
undo is a row of the change history, with the transaction's legs before and
after it. Every import is a record of the transactions it added, so undoing
it deletes exactly those (and its opening balance, if it made one). Before
every import, undo and deletion a backup is made with SQLite's online backup
API; the newest 20 of these are kept.

**The net worth chart.** It shows one unit at a time, so it has no legend: the
title and the pressed unit button name the series. People read position along
a common scale more accurately than length, angle or area (Cleveland & McGill
1984), so the line carries the values; the light area under it is only there
to show the amount, which is why the axis starts at zero. The last point is
marked and labeled; the pointer shows the month's value first, then its date.
The same numbers are a table under the chart, and the chart's text
alternative states the first and last values. The dark theme has its own
steps of the same blue, checked against the dark background, not an inverted
light one.

**The report charts.** The income statement's chart puts each month's
income and expenses side by side on one axis in TRY (grouped bars; a legend
names the two, the last month's bars carry their values, the pointer shows a
bar's value first, then its series and month). The categorical colours are
the first three slots of the reference palette (blue, orange, aqua) in both
themes, checked for every pair under the common colour-vision deficiencies.
Aqua on the light background has a contrast of 2.7:1, under the 3:1 asked of
graphics (WCAG 1.4.11), so the marks in that colour always have a direct label
and the numbers are in a table too. Every chart has a text alternative and is
drawn again when the theme changes.

**Languages.** The texts are written in English and looked up in a Turkish
catalog; one with a count has a singular and a plural form (Turkish uses one
form after a number). A percentage keeps each language's order: 50% in
English, %50 in Turkish.

## 28. Phones and the wall monitor

Opened to the home network, the interface runs a second server next to the
first: in a thread of its own, on the same application, over HTTPS on this
computer's private address (port 8766). The guard tells the two sides apart
by the connection (HTTPS on that port) and checks each its own way.

**Who is home.** Only clients with private addresses (RFC 1918, link-local)
are served, and the `Host` header must name this computer's address or its
names (`name`, `name.local`), against DNS rebinding as on the computer's side.
Opening by itself at start happens only when the computer still has the
address it was opened on, so a laptop on another network (a café's, which
uses private addresses too) stays closed.

**Pairing.** The computer makes a one-time code of ten letters from an
alphabet of 31 without look-alike characters (0/O, 1/I/L), about 2^50
possibilities, shown as a QR code of the pairing address. The code pairs one
device within ten minutes and dies after five wrong tries; ten wrong tries in
ten minutes stop pairing altogether. The device must also give the
household's password, kept as an scrypt hash (Percival & Josefsson 2016) with
N = 2^17, r = 8, p = 1, OWASP's minimum: one check takes about a quarter of a
second and 128 MB, and runs in a worker thread so the server keeps answering.
A paired device gets a random key of 256 bits in a cookie (`HttpOnly`,
`Secure`, `SameSite=Lax` so that a home-screen icon carries it, 400 days, the
longest browsers keep one); only the key's SHA-256 is stored, so the file
does not let anyone in. Its changes need a CSRF token derived from its key,
and an unpaired device's only change, pairing, must name this server's
origin.

**Certificates.** A certificate authority of the computer's own (EC P-256,
ten years) signs the server's certificate (EC P-256, 397 days, within the
398-day limit browsers set for server certificates). The authority is
name-constrained (RFC 5280, 4.2.1.10): it can vouch only for private
addresses, `.local` names and this computer's name, so a phone that installs
it trusts nothing on the internet through it, even if its key were stolen.
The server's certificate covers the computer's names and home addresses, and
is made again when it nears its end or the addresses change; the authority
stays, so a phone installs it once.

**What a device sees.** A phone sees every page except this computer's own
settings (the ledger, the demo, backups, the EVDS key, the desktop shortcut,
the devices, stopping) and creating a ledger. A wall monitor is held to its
own page. Removing a device ends its access at once; a page part that asks
the server afterwards gets a refusal and the page loads again, so a removed
monitor does not keep its numbers on the screen.

**The monitor.** One page for a screen across the room: the time, net worth
and its change, this month, net worth over twelve months (one series, so no
legend; the last value is written at the line's end, as the screen has no
pointer) and the payments of the next two weeks. It refreshes every two
minutes and asks every five seconds whether guest mode changed. In **guest
mode** no amount and no payee is shown: net worth as its change in percent,
the chart in percent of its first month, the payments by their kind (income,
a payment, card installments, a loan installment). A monitor may turn guest
mode on, but only a phone or the computer may turn it off, so that a guest
cannot. Where the browser allows it (the Screen Wake Lock API), the page keeps
the screen on.

## 29. Cash and the policy rate

The investment reports need to say what the money would have earned doing
nothing. That benchmark is Turkish lira at the policy rate of the TCMB, the
one-week repo auction rate, which the bank lists with the day each rate took
effect, back to May 2010 (`prices/tcmb_rates.py`; a copy ships with the
package and `finance price update` refreshes it). Before it the policy rate
was the overnight borrowing rate; the copy has it from December 2004. The rate $R_d$ of day $d$
is a simple yearly rate in per cent. Cash grows every calendar day
(`core/rates.py`):

$$\frac{C(t_1)}{C(t_0)} = \prod_{t_0 < d \le t_1} \left(1 + \frac{R_d}{100 \cdot 365}\right)$$

so a rate of 36 % held for a year compounds to
$(1 + 0.36/365)^{365} - 1 = 0.433$. A rate given by hand
(`--risk-free`, "Cash earns") is taken as what a year earns, and turned into
the daily step that compounds to it.

`finance returns` shows this growth over its period next to the portfolio's
returns. Sections 30 and 31 measure every return above it.

What it is not: an offer. It is before the tax withheld on interest, and
deposits have paid more and less than the policy rate, at times by much (in
2022 and the first half of 2023 deposit rates stood well above it).
Before December 2004 the reports ask for a rate by hand. From 2010 to 2018
the bank often lent at more than the one-week rate (through its late
liquidity window), so lira earned more than the rate there says.

## 30. Portfolio theory: other ways to weigh the holdings

`finance frontier` takes what the investment accounts hold today (§24) and
asks how else the same holdings could have been weighed. It describes a
sample of the past. It is not advice, and it says how little the sample
knows.

**The returns.** For every holding the prices the ledger has are used,
whether or not it was held then. Prices are taken at the last market day of
every week (`--frequency weekly`, the default), every market day, or every
month: a fund's price is published a day late and markets close at different
hours, which blurs daily returns of different assets against each other more
than weekly ones. A market day is a day on which most of the holdings are
quoted: gold is quoted on weekends and local holidays too, when nothing else
moves. A holding takes its last price on or before the day. A share's prices before a split are divided by its ratio,
for every split its price source reported or the ledger recorded (§23), so a
split is no return. With $P_{i}(t)$ the price of holding $i$ in TRY and
$c_t$ what cash earned in period $t$ (§29), the excess return is

$$x_{t,i} = \frac{P_i(t)}{P_i(t-1)} - 1 - c_t$$

The window is the longest one in which every holding has prices, at most
three years unless `--start` says otherwise; at least 20 periods are needed.
Left out, and said so:

- a holding that moves less than 0.5 % a year against cash (a money market
  fund): it is cash, and its ratio of return to risk would divide by almost
  nothing;
- a holding without a new price in more than a third of the periods: priced
  now and then, it would look calm;
- a holding without any price.

A return of one period below −45 % or above +90 % is reported as a likely
split nobody recorded.

**The inputs.** $\hat\mu$ is the mean of the $T$ excess returns of the $N$
holdings and $S$ their covariance. By default the covariance is shrunk
towards equal correlations (Ledoit & Wolf 2004b): the target $F$ keeps every
variance of the sample and gives every pair the average correlation $\bar r$,

$$\hat\Sigma = \delta F + (1-\delta) S,\qquad f_{ii} = s_{ii},\quad
f_{ij} = \bar r \sqrt{s_{ii}s_{jj}},\qquad
\delta = \max\lbrace 0, \min\lbrace 1, \kappa/T \rbrace \rbrace,\quad \kappa = \frac{\pi - \rho}{\gamma}$$

Here $\pi = \sum_{i,j} \pi_{ij}$ with
$\pi_{ij} = \frac1T \sum_t (x_{ti}x_{tj} - s_{ij})^2$ measures the sampling
error of $S$ (the returns taken from their means),
$\gamma = \sum_{i,j} (f_{ij} - s_{ij})^2$ how far the target is from the
sample, and $\rho$ how the errors of the two move together:

$$\rho = \sum_i \pi_{ii} + \bar r \sum_{i \ne j} \sqrt{\frac{s_{jj}}{s_{ii}}}
\frac1T \sum_t (x_{ti}^2 - s_{ii})(x_{ti}x_{tj} - s_{ij})$$

with $S$ and every average over the periods taken with divisor $T$. The page
shows $\delta$: the share by which every correlation is pulled towards the
average. With two holdings there is one correlation and nothing to shrink.
`--covariance sample` uses $S$ as it is (divisor $T-1$).

The same authors' estimator with a target of equal variances (Ledoit & Wolf
2004a) is not used. A household's holdings differ a hundredfold in variance,
a managed exchange rate next to a share, and that target made the calmest
holding look almost three times as risky as it was when it was tried on real
prices. The implementation agrees with PyPortfolioOpt's (Martin 2021) to 15
digits on 300 random samples; the tests hold a sample worked with it, and the
paper's formulas written out one pair at a time.

**The figures.** With $P$ periods a year (52, 252 or 12), a portfolio $w$
has the yearly excess return $P \hat\mu' w$ and the volatility
$\sqrt{P w'\hat\Sigma w}$; their quotient is its Sharpe ratio (Sharpe
1966, 1994). The mean is scaled, not compounded, as the ratio's convention
is. A ratio below zero says little: when less than cash was earned, less
risk makes the ratio worse, not better (Israelsen 2005), and in a country
where cash earns 40 % a year whole years pass with every holding under it.
The pages say so and show the return above cash next to every ratio. For each holding the page also gives the 90 % range of its mean,
$P(\hat\mu_i \pm 1.645 s_i/\sqrt{T})$: how far the mean of $T$ periods can
be from the true one. It depends on the length of the window in years, not
on how often prices are sampled (Merton 1980), and for a few years it is
wide: often wider than the difference between two holdings.

**The portfolios.** All are fully invested and never short:
$w \ge 0$, $\sum_i w_i = 1$.

| Portfolio | Definition | Uses |
|---|---|---|
| What you hold now | today's shares of the holdings in their total value | |
| Equal weights (1/N) | $w_i = 1/N$ (DeMiguel, Garlappi & Uppal 2009) | nothing |
| Least risk | $\min_w w'\hat\Sigma w$: the global minimum variance portfolio | $\hat\Sigma$ |
| Best return for its risk | $\max_w \hat\mu' w / \sqrt{w'\hat\Sigma w}$: the tangency portfolio | $\hat\mu$, $\hat\Sigma$ |
| Hierarchical risk parity | López de Prado (2016), below | $\hat\Sigma$ |

The ratio of the tangency portfolio does not change when $w$ is scaled, so it
is found as $\min_y y'\hat\Sigma y$ with $\hat\mu' y = 1$, $y \ge 0$, and
$w = y/\sum_i y_i$ (Cornuéjols & Tütüncü 2007, chapter 8). When no holding
earned more than cash, there is no such portfolio and the page says so.

**The efficient frontier** (Markowitz 1952) is the set of portfolios with the
least risk for their return: the solutions of
$\min_w \tfrac12 w'\hat\Sigma w - \lambda \hat\mu' w$ for $\lambda$ from 0
(least risk) up to where everything is in the holding with the highest mean.
With the bounds $w \ge 0$ it is made of pieces; 60 values of $\lambda$ trace
it. The bounds do part of the work of shrinkage (Jagannathan & Ma 2003).

**Hierarchical risk parity** uses no means and inverts no matrix. From the
correlations $\rho_{ij}$ of $\hat\Sigma$: the distance
$d_{ij} = \sqrt{(1-\rho_{ij})/2}$; the distance between the columns of that
matrix, $\tilde d_{ij} = \sqrt{\sum_k (d_{ki} - d_{kj})^2}$; a single-linkage
tree on $\tilde d$; the holdings in the order of its leaves, similar ones
side by side. Then the list is halved again and again, and the money of a
piece is split between its halves in inverse proportion to their variances,
$\alpha = 1 - V_1/(V_1+V_2)$, where a half's variance $V$ is that of its
inverse-variance portfolio. The tree's leaf order follows scipy's `linkage`
(Virtanen et al. 2020); the tests hold a matrix worked through the paper's
code.

**The optimizer** is a primal active-set method for convex quadratic programs
(Nocedal & Wright 2006, algorithm 16.3), written for this problem: the
holdings at zero form the working set, the rest is solved exactly, a step
that would make a weight negative stops there, and a weight is set free again
when its multiplier is negative. It is exact for these small problems and
needs nothing beyond numpy. The tests check the conditions an optimum must
meet (Karush–Kuhn–Tucker) on random cases, closed forms where no bound
binds, and a search over a grid; during development its results agreed with
scipy's SLSQP on 300 random cases to 12 decimal places.

**How fragile it is.** Means are the weak input: an error in a mean costs
about ten times what the same error in a variance does (Chopra & Ziemba
1993), and the portfolio with the best ratio leans on them (Michaud 1989).
To show it, the periods are drawn again with replacement (Efron 1979) 200
times; each time the inputs are estimated and the portfolios chosen again.
The page gives the 5th and 95th percentile of every weight. This follows
Michaud's resampling (Michaud & Michaud 2008) with rows of the sample in
place of draws from a normal distribution, which keeps the fat tails and the
weeks in which everything fell together; it treats the periods as
independent. A weight that runs from 0 % to 100 % says the portfolio is
mostly the sample's noise.

Also to keep in mind: share prices leave out dividends (§23); a managed
exchange rate looks calm until it moves, and volatility measures the window,
not what can happen; risk is measured in lira.

## 31. Out of sample

`finance backtest` asks what the portfolios of §30 would have earned if they
had been chosen without knowing what came next (DeMiguel et al. 2009). At a
rebalancing day the weights are chosen from the $M$ periods before it only
(`--window`: 52 weeks, 250 days or 36 months, or half the history when that
is shorter), held for $s$ periods (`--step`: about a month), and chosen again. Between
rebalancings the weights drift with the returns,
$w_i \leftarrow w_i (1 + r_{t,i}) / (1 + r_{t,p})$ with
$r_{t,p} = \sum_i w_i r_{t,i}$. When no holding had beaten cash in a window,
the best-ratio portfolio does not exist; least risk is held instead, and the
page counts how often.

From the returns after the first window:

- the return a year, compounded; the mean above cash, the volatility and
  their ratio as in §30; the largest fall from a peak (§25);
- **traded each time:** $\tfrac12 \sum_i \lvert w_i^{\text{new}} - w_i^{\text{drifted}} \rvert$, averaged over the rebalancings: the share of
  the portfolio sold and bought again. Trading costs and the tax on gains are
  not counted, so a portfolio that trades much is flattered (`--cost` counts
  the costs, §32.6);
- **against 1/N:** $\prod_t (1+r_{t,p}) / \prod_t (1+r_{t,1/N}) - 1$, also as
  a line over time, one small chart for each portfolio on the same scale;
- **p:** the two-sided p-value of the hypothesis that the portfolio's Sharpe
  ratio equals that of equal weights (Jobson & Korkie 1981, with Memmel's
  2003 correction). With means $\mu_a, \mu_b$, standard deviations
  $\sigma_a, \sigma_b$ and covariance $\sigma_{ab}$ of the two series of
  excess returns over $T$ periods:

$$z = \frac{\sigma_b \mu_a - \sigma_a \mu_b}{\sqrt{\theta}},\qquad
\theta = \frac{1}{T}\left(2\sigma_a^2\sigma_b^2 - 2\sigma_a\sigma_b\sigma_{ab} + \tfrac12\mu_a^2\sigma_b^2 + \tfrac12\mu_b^2\sigma_a^2 - \frac{\mu_a\mu_b}{\sigma_a\sigma_b}\sigma_{ab}^2\right)$$

The test assumes independent, normal returns; with fat tails it finds
differences too easily (Ledoit & Wolf 2008), so a small p is a hint and a
large one is the usual case. §32.7 gives a version that does not assume it. DeMiguel et al. estimate that the mean-variance
portfolio needs about 3,000 months of data to beat 1/N with 25 assets; a
household has a few years.

"What you hold now" keeps today's shares all along. That is not a choice
made from the past: if today's shares came about by letting what rose grow,
the test flatters them.

## 32. Portfolio theory, more

Sections 30 and 31 are the whole of the matter for most uses. The rest of
the portfolio theory sits behind "More options" and "More details" on the
pages (and in the options `--unit`, `--also`, `--max-weight`,
`--expected-returns`, `--cost` and `--more` of `finance frontier` and
`finance backtest`). Without them nothing changes: every default is what
§30 and §31 describe.

### 32.1 Other units

`--unit usd`, `gold` or `real` measures the same holdings in dollars, grams
of gold or lira of the base month's prices (§4). If $u(t)$ is the price of
the unit in lira on day $t$ (for real lira, the price level of §5.4), a
holding's return in the unit is

$$r^{u}_{t,i} = \frac{P_i(t)/u(t)}{P_i(t-1)/u(t-1)} - 1$$

**Cash is the unit itself**, which earns nothing: $c^{u}_t = 0$, unless a
rate is given (`--risk-free`, "Cash earns"; it is then a rate in the unit's
own terms, a dollar deposit's for instance). The returns above cash are
then the returns in the unit, and a holding that does not move against cash
counts as cash and is left out (§30): the dollar in dollars, gold in grams of
gold. A lira money market fund, cash in lira, is a holding in dollars, since
it moves with the exchange rate. For real lira cash keeps its purchasing
power and nothing more; the price level after the last published CPI month
is held constant (§5.4), and the page says so when the window reaches it.

The obvious alternative, lira cash at the policy rate valued in the unit,
$c^{u}_t = (1 + c_t) u(t-1)/u(t) - 1$, was tried first and gives almost
nothing new: a holding's excess over it is

$$r^{u}_{t,i} - c^{u}_t = (r_{t,i} - c_t) \frac{u(t-1)}{u(t)}$$

the excess in lira times the unit's own change over the period, a number
close to one. Weights, risks and ratios would be those in lira, whatever the
unit. What the units change is the question: in lira, "did it beat lira at
the policy rate?"; in dollars, "did it beat dollars?"; in grams of gold,
"gold?"; in real lira, "did it keep up with prices?". With a managed
exchange rate the answers differ a great deal: lira holdings look calm in
lira, and in dollars they are the volatile ones; the dollar looks like the
loser against lira cash and is the zero point in dollars; gold, which no
more than kept up with lira cash, can be the best holding in dollars.

### 32.2 Holdings that are not held

`--also CODE` (the boxes under "More options") adds a commodity the ledger
knows and has prices for, but that no account holds: a fund, a share, a
currency, gold. It takes part in the sample like any holding: its weight now
is zero; the portfolios may choose it. The window shortens to where its
prices begin, as for any holding, and the page says so. A code the ledger
does not know, or one without prices, is an error that says how to add it
(`finance commodity add`, then `finance price update`). The currencies that
the TCMB tables carry are only downloaded for currencies some account uses
(§23), so a currency that is not held needs prices entered by hand or
downloaded once with it held.

### 32.3 A cap on every holding

`--max-weight 40` (or "At most in one holding") adds the bound $w_i \le c$
to least risk, the best ratio and the frontier: $0 \le w_i \le c$,
$\sum_i w_i = 1$. It is feasible only when $c \ge 1/N$; with $c = 1/N$ the
only portfolio is equal weights. A cap below it is refused, saying the least
it can be.

*Least risk and the frontier.* The active-set method of §30 gets upper
bounds: every weight is at 0, at $c$, or free. At least one weight is kept
free, so the equality constraint never becomes dependent on the bounds; the
free weights solve the equality-constrained problem exactly, a step that
would cross a bound stops there, and a weight leaves its bound when its
multiplier has the wrong sign. The frontier is traced by the same 60 values
of $\lambda$ as before, and ends at the best mean the cap allows: the
holdings filled in the order of their means, each up to $c$.

*The best ratio.* The trick of §30 (scaling $w$) fails, since $c$ is not
scale free. The best ratio under the cap lies on the capped frontier
$w(\lambda) = \arg\min \tfrac12 w'\hat\Sigma w - \lambda\hat\mu' w$, at the
$\lambda$ where the line from cash touches it. With $m(\lambda) = \hat\mu' w(\lambda)$ and $\sigma^2(\lambda) = w(\lambda)'\hat\Sigma w(\lambda)$ that is
the root of $\lambda m(\lambda) - \sigma^2(\lambda)$, which is negative at
$\lambda = 0$ and changes sign once, because the ratio of a linear and a
convex homogeneous function is quasi-concave. It is found by bisection. When
no mean is above cash there is no best ratio, as before.

Hierarchical risk parity and equal risk contribution (§32.5) are not capped:
their weights come from their own rules, and the page says when one is over
the cap. During development the capped solutions agreed with scipy's SLSQP
on 60 random problems for five caps and three values of $\lambda$ (the
objective differing by at most $10^{-13}$), and the best ratio under a cap
was never below what SLSQP found; the tests hold worked figures, and the
conditions an optimum must meet (§30) on random cases.

### 32.4 Other estimates of the means

The best ratio leans on the means, the weakest input (§30). `--expected-returns`
chooses it from means that are less noisy than the window's own. The window's
own means are still what the holdings' table shows in its "Above cash a year"
column; the portfolios' returns above cash and the chart then use the means
the portfolios were chosen from.

*Bayes–Stein* (Jorion 1986) moves the means towards a common value, the
mean of the least risk portfolio, $\mu_0 = \mathbf 1'S^{-1}\bar x / \mathbf 1'S^{-1}\mathbf 1$:

$$\hat\mu_{BS} = (1-\phi) \bar x + \phi \mu_0\mathbf 1,\qquad
\phi = \frac{N+2}{(N+2) + T (\bar x - \mu_0\mathbf 1)'S^{-1}(\bar x - \mu_0\mathbf 1)}$$

with $S$ the sample covariance. The further apart the means are, in units of
what $T$ periods can tell, the less they are moved; the page gives $\phi$.
In a simulation of 8 holdings with 120 periods and the same true mean for
all, the mean squared error of the means fell from $5.1\cdot10^{-5}$ to
$2.1\cdot10^{-5}$, and $\phi$ averaged 0.52. The factor agrees with
Riskfolio-Lib's (Cajas) to 14 digits; the tests hold Jorion's formula and
the simulation. Only the means change: the covariance is the one chosen for
the page (§30).

*Black–Litterman* (Black & Litterman 1992) blends two opinions about every
holding. The prior is what holding today's portfolio $w_0$ would imply: the
returns that make it the best choice, $\Pi = \delta \hat\Sigma w_0$
(reverse optimization; $\delta = 2.5$, a risk aversion typical of
the literature), with covariance $\tau\hat\Sigma$. The view is the window's
own means $\bar x$, each as uncertain as a mean of $T$ periods:
$\Omega = \hat\Sigma/T$. The posterior mean is the average of the two weighted
by their precisions (He & Litterman 1999),

$$\hat\mu_{BL} = \frac{\Pi/\tau + T\bar x}{1/\tau + T}$$

which is $[(\tau\hat\Sigma)^{-1} + \Omega^{-1}]^{-1}[(\tau\hat\Sigma)^{-1}\Pi + \Omega^{-1}\bar x]$ with $P = I$. With $\tau = 1/T$, as here, the two weigh
the same: $\hat\mu_{BL} = (\Pi + \bar x)/2$. The result is a blend of what
you hold now and what the window says; a holding not held (§32.2) has
$w_0 = 0$ and takes its prior from how it moves with the rest. The tests
hold the matrix formula.

Which holdings the choice favours, and with what weights, depends on
this input more than on any other the page offers; neither estimator makes
the means known.

### 32.5 Equal risk contribution and the share of the risk

The share of the portfolio's risk that holding $i$ brings is

$$\mathrm{RC}_i = \frac{w_i (\hat\Sigma w)_i}{w'\hat\Sigma w}$$

the weight times how much the variance changes per unit of weight, over
the variance. The shares add up to 1 (Euler's theorem for the volatility,
which is homogeneous of degree one). A share above the weight says the
holding moves with the rest of the portfolio; a negative share, that it
offsets it. "More details" gives the shares of every portfolio.

The **equal risk contribution** portfolio (Maillard, Roncalli & Teïletche
2010) is the long-only one in which every holding brings the same share,
$\mathrm{RC}_i = 1/N$. Like hierarchical risk parity it uses no means. It
is the minimum of the convex function $\tfrac12 y'\hat\Sigma y - \sum_i \ln y_i$ for $y > 0$ (Spinu 2013), whose zero gradient is
$y_i(\hat\Sigma y)_i = 1$ for all $i$; with $w = y/\sum y$ that is equal
shares. Newton's method with a line search that keeps $y$ positive
converges in a few steps. With equal correlations its volatility lies
between that of least risk and that of equal weights (Maillard et al.
2010). The ranges under its weights are found as for the others (§30). The
tests hold the closed forms for one correlation and for two holdings,
and during development the weights agreed with SLSQP's.

### 32.6 Trading costs

`--cost 0.5` charges a half per cent of every amount bought or sold at a
rebalancing (§31). With $w^{\text{new}}$ the weights chosen and
$w^{\text{drift}}$ what the old ones grew into, the rebalancing costs

$$\kappa \sum_i \lvert w^{\text{new}}_i - w^{\text{drift}}_i \rvert$$

of the portfolio's value, taken off the return of the period that follows:
$(1 + r_{t,p})(1 - \text{fee}) - 1$. The first purchase is not charged, since
every portfolio makes it alike; the same rule makes equal weights pay for
bringing their drifted weights back. The page shows the costs paid a year
(their total over the years tested), and the figures of §31 are net of
them. Spreads and the tax on gains are not counted.

### 32.7 A test of the ratios that does not assume independence

The p of §31 assumes independent, normal returns. Returns of a managed
rate, or of funds priced with a lag, follow one another; shares have fat
tails. The robust p (Ledoit & Wolf 2008) asks the same question, "is the
Sharpe ratio of this portfolio different from that of equal weights?", with
a studentized bootstrap that allows for both.

With $a$ and $b$ the two series of excess returns, $\mu$ their means and
$\gamma$ their second moments, the difference of the ratios is
$\hat\Delta = \mu_a/\sigma_a - \mu_b/\sigma_b$ with $\sigma^2 = \gamma - \mu^2$. Its standard error $s$ is found by the delta method from the
long-run covariance of $(a - \mu_a,\ b - \mu_b,\ a^2 - \gamma_a,\ b^2 - \gamma_b)$: autocovariances up to a bandwidth, weighted by the Parzen
kernel (Newey & West 1987; Andrews 1991, with his plug-in bandwidth for
that kernel, from an autoregression of order 1 of each series). The
statistic is $d = \lvert\hat\Delta\rvert / s$.

Its distribution when the ratios are equal is found by the circular block
bootstrap (Politis & Romano 1992): blocks of $T^{1/3}$ (rounded)
consecutive periods are drawn with replacement, so that what follows what is
kept; each of $M = 1000$ draws gives $d^\ast = \lvert\hat\Delta^\ast - \hat\Delta\rvert / s^\ast$,
with $s^\ast$ found from the draw's own blocks. The p-value is
$(1 + m) / (1 + M)$ with $m$ the number of draws with $d^\ast \ge d$, so it is never below 0.001; the pages
write "<0.01" under 0.005. The draws use a fixed seed, so a page shows the
same figure every time.

In a simulation of 300 histories of 120 periods the plain test of §31
rejected a true equality of the ratios (0.15 a period in both series) at the
5 % level 5.7 % of the time when the returns were independent and normal,
and the robust test 4.3 %; when both series followed an autoregression of
order 1 (coefficient 0.35) the plain test rejected 20.7 % of the time and the
robust test 7.0 %. For a true difference (0.30 against 0 a period) the plain
test found it in 89 % of the histories with independent returns and 84 % with
autocorrelated ones, the robust test in 90 % and 65 %: what the plain test
gains with dependence is false alarms. The tests hold a slower, written-out
version of the statistic and a smaller size simulation.

## 33. Cash-flow forecast

The question is "how much will the cash accounts hold on each of the next days, and how sure is that?". The answer is not a line but many: the future is simulated 2,000 times and the quantiles of the simulated balances on each day are the ranges. What is known falls on its day; what is not is drawn again from the past. The forecast describes what the past suggests, not what will happen.

### 33.1 What is forecast

The cash is the asset accounts that can be used the same day (liquidity tier 0 of §6: cash, checking and foreign currency accounts), all the household's, in lira. Foreign currency stays at the origin's rate, the rate on the day the forecast is made from, and the forecast says so; a holding with no price on that day is left out and named. With $T$ the origin (the end of a day, today unless a date is given), $B_0$ the balance at its end and $F_s$ the net flow into cash on day $s$, the forecast of day $t = 1, \dots, H$ ($H \le 366$, 90 unless another is asked) is

$$B_t = B_0 + \sum_{s=1}^{t} F_s .$$

Every transaction that moves cash is a flow. Its line (income, expenses, investing in other assets, card payments, loans, other) is that of its largest counterpart other than a trading account, the rule of the cash flow statement (§10); exchange results and equity adjustments are "other". The ledger is read once, and a plan is built from what is dated up to its origin and nothing later, which is what lets §33.7 stand at past dates. At least 8 weeks of transactions are needed; under 26 weeks the ranges are called rough, and a last transaction more than 14 days before the origin is noted.

A flow is of one of three kinds, and a plan has some of each.

### 33.2 Flows with a schedule

**Loans.** The installments a loan's own plan still has (§16, §17), each on its due date and for its exact amount. Which installments are paid is taken as of the origin, so that a payment dated after it is not known before.

**Recurring payments.** The series of §13 (a salary, a rent, a bill, a fund bought every month), with the same period rules. A series that has stopped, or whose next date has passed by more than $\max(\text{tolerance}, \text{period}/3)$, is left out as more likely ended than late; a payment that is late by less is expected on the first day. A repayment of a debt cannot be more than what is still owed, so it ends when the debt does.

The payments to come are drawn one after another in every future, because what one of them is says something about the next: a rent that goes up in October is the new rent in November, and a bill that has crept up does not start from the old level again.

*An amount that stays the same* (a fixed series of §13: a rent, a subscription, a salary) is the amount that holds now until a raise, whatever prices do. When the raises come is told best by the payment of the year before, as contracts are renewed and salaries reviewed in a month of their own. Of the past payments that came a year after a raise let $n_1$ be the number and $r_1$ those that came with a raise again, and of all the others $n_0$ and $r_0$. The chance that a payment comes with a raise is

$$q_1 = \frac{3 + r_1}{4 + n_1} \quad \text{a year after a raise}, \qquad q_0 = \frac{\frac12 + r_0}{\frac12 Y / g + n_0} \quad \text{otherwise},$$

with $g$ the days from one payment to the next and $Y = 365.25$. The numbers added are a guess to start from, worth four payments and half a year of them: three raises in four a year after one, and one a year among the others. They are the program's own choice, and a few payments outweigh them. A raise at $t$ makes the amount $\max \bigl( 1, \rho P(t) / P(t_0) \bigr)$ times as large, with $P(t) / P(t_0)$ the rise of prices since the last one (or since the series began) and $\rho$ drawn from what the past raises were over the rise of prices before them, and from 0.85, 1 and 1.15. It never makes it smaller: cuts in nominal terms are rare, of wages at least (Dickens et al. 2007). Without a CPI a raise is one of the past ones. A past payment that was out of line, with the next one back at the old amount (a bonus), is no raise: as often as that happened a payment to come is out of line too, by one of the same ratios. A debt paid back in equal parts is not raised. The list of payments shows the amount with a raise when the chance of one is a half or more.

*An amount that differs every time* (a bill). The amounts $x_1, \dots, x_n$ (the last 13) are first put into the prices of the last month the CPI is known for (§33.5), so that inflation is not taken for noise. The usual amount and the ratios to draw from are then found:

- With $m_b(k)$ the median of the $b$ amounts before $x_k$, the error of "the next is the median of the last $b$" is $e_b = \frac{1}{n-1} \sum_{k=2}^{n} \lvert \ln (x_k / m_b(k)) \rvert$. The usual amount is the median of the last three ($b = 3$), which is steady against the noise of one month, unless there are at least three comparisons and $e_1 < 0.8 e_3$, in which case it is the last amount ($b = 1$): a bill that moves in steps (the heating starts) is better told by the last one, when the median of three takes two months to catch up.
- The ratios are $\rho_k = x_k / m_b(k)$. A bill that steps up has two or three ratios far above one and the rest near it, and drawing from them would send one future bill in three up by the whole step once more. With $\ell_k = \ln \rho_k$, $\tilde\ell$ their median and $s = \max(1.4826 \mathrm{MAD}(\ell), 0.2)$ (the robust standard deviation, Rousseeuw & Croux 1993, with a least value), the ratios with $\lvert \ell_k - \tilde\ell \rvert > 3s$ are left out as a level shift or a one-off (the rule of Hampel's identifier, Davies & Gather 1993). Of the $m$ that are kept the median is taken off, so that a climb is not drawn as a ratio either. Measured from their own middle they look closer together than they are, so they are spread out again: $r_k = \exp \bigl( (\ell_k - \mathrm{median}(\ell)) \sqrt{m / (m-1)} \bigr)$.
- The next amount is the usual one times a ratio drawn at random, and it then counts as a past amount itself: $x_{n+1} = m_b(n+1) r$, $x_{n+2} = m_b(n+2) r'$ with $x_{n+1}$ among the $b$ before it, and so on. The level of a bill can so wander as it has before, and what is further away is less certain. What is paid on day $t$ is $x_{n+j} P(t)$, with $P(t)$ the price level of §33.5.

On a ledger of one year the first version, which drew from the raw ratios, expected 30 to 40 % more expenses than were paid in the next 30 days, because of a gas bill that went from hundreds to thousands; leaving the steps out brought the error of the 30 and 60 day backtest down to a third of what it was.

*Seasons.* A monthly bill that follows the season is better forecast as what it was a year before. For the last up to twelve months that have the same month a year before them, the mean of $\lvert \ln (x_k / m_3(k)) \rvert$, $\varepsilon_{\text{level}}$, is compared with that of $\lvert \ln (x_k / x_{k-12}) \rvert$, $\varepsilon_{\text{season}}$ (two payments of one month are added up first). If at least six months can be compared and $\varepsilon_{\text{season}} < 0.7 \varepsilon_{\text{level}}$, the amount expected for a month is that of the month a year before, times a ratio from the $x_k / x_{k-12}$; a bill with no season never passes the test. The ratios are drawn as they followed each other, from one drawn at random on: a winter that is colder than the last is so for more than a month. It takes two years of ledger to show a season: with one year a heating bill is the usual amount of the autumn.

*The day.* A monthly payment falls on its usual day (§13), moved by an offset drawn from its last twelve deviations from it, of those that leave it after the origin: what has not come by then is not early any more. A payment due shortly after the last day of the forecast is in the plan too, as it may come early. A payment of any other period is on its date exactly.

### 33.3 Credit cards

Spending on a card leaves cash when the card is paid. For a card with a statement closing on day $c$ and usually paid on day $p$ of the month, one payment is what was bought in the statement period (between the closing before and this one), plus the installments billed in the month of payment (the whole of an installment purchase is not a purchase here, only its parts are billed, §11). The part of the period after the origin is drawn from the card's own spending (§33.4). Installment purchases still to be made will be billed too: for every number $k$ of months that a part was billed after its purchase, the parts billed with a delay of $k$ are a pool of their own by the week of the purchase, and the weeks of the month that is $k$ months before the payment's and not over yet are drawn from it. Left out, as they were at first, the bills were too small and the cash looked better the further away. A payment falls on the first day after the closing that is day $p$ of a month; in a month too short to have that day it falls on the month's last day, or on the day after the closing when the closing was on that last day.

The closing day is found from the card's past payments $P_j$ (the last 12 besides the first, which may include a balance carried over and only opens the first window). For every candidate day $c = 1, \dots, 31$ (the last day of a month that is shorter) the purchases of each window are added up, $S_c(j)$, and

$$E(c) = \sum_j \bigl| P_j - S_c(j) - I_j \bigr| ,$$

with $I_j$ the installments billed that month; the day with the smallest error is taken (the latest when several tie). At least four payments are needed: with three, several days of the month tie too easily. The fit counts as found when $E(c) / \sum_j P_j \le 0.3$, and the page then tells the share left unexplained. A card that fails either test, or is not in lira, is treated like the other flows, and a note names it. What each past payment was over its purchases and installments, $P_j - S_c(j) - I_j$ (a fee, a part carried over), is drawn with every bill to come; it is zero when the payments follow the purchases. This rule is the program's own; no reference was found for it.

### 33.4 Everything else: weeks drawn again in blocks

What has no schedule (groceries paid in cash, irregular transfers, purchases of funds and shares, windfalls) is kept as a pool for each line: the totals $w_1, \dots, w_n$ of the last $n \le 52$ weeks, in the prices of §33.5, the last week ending at the ledger's last transaction. A series of §13 is never in a pool, nor is a loan payment or the payment of a modeled card; a card's purchases make pools of their own.

The future weeks are drawn from the past ones with the circular block bootstrap (Künsch 1989 for the blocks; Politis & Romano 1992 for the wrap-around): blocks of $b = \min(4, \max(1, \lfloor n/3 \rfloor))$ consecutive weeks, each starting at any week, so that what follows what is kept. All the pools and the cards' purchases use the same drawn weeks, so that a week of heavy spending is heavy in all of them. A week's total is spread evenly over its seven days. Efron's bootstrap (1979) without blocks would draw weeks as if independent, which understates the spread of a month when heavy weeks come together.

Weeks drawn from the past have the past's mean. A household spends more or less than it did, and over a quarter that is the larger part of what is not known. So in every future the whole past is drawn once more in the same way, and the weeks are moved by what that does to the mean. With $\bar w$ the mean of the past, $i_t$ the weeks drawn for the future and $\bar w^{\ast}$ the mean of the past drawn once more,

$$w_{n+t} = \bar w + \sqrt{\frac{n}{n-b}} \bigl( (w_{i_t} - \bar w) + (\bar w^{\ast} - \bar w) \bigr) .$$

The root makes up for a sample lying nearer to its own mean than to the true one: for independent weeks the mean of a block has $1 - b/n$ times the variance about $\bar w$ that it has about the true mean.

### 33.5 Prices

Variable bills, the pools and the card purchases follow prices; fixed amounts follow them only with a raise. All are held in the prices of the last month the CPI is known for at the origin. The index of a month comes out on the third of the next month or the first working day after it, and is taken as known from the fifth on, in a backtest too. An amount paid in a month with an index is converted with the daily price level of §5.4. For one paid later prices are taken to have risen since the middle of that last month at the rate expected from there on, the geometric mean of the rates below: last week's bill is not in the prices of six weeks ago.

From there to the horizon every month's inflation is one of the monthly rates of the last twelve months of the CPI, drawn independently month by month, and prices move at a constant rate within a month; so what prices will do is as uncertain as it was lately. With fewer than six monthly changes of the CPI the prices are held constant, and the forecast says "no CPI" (and, with no CPI at all, notes it). With a rate given (`--inflation`) it is the same every month, and the draw is a smooth path. The yearly rate shown is the twelve monthly changes compounded.

### 33.6 The ranges

With $N$ draws (2,000; 100 to 10,000 are accepted) and a fixed seed, so that a page shows the same figures every time, the simulated balance $B_t^{(i)}$, $i = 1, \dots, N$, gives for each day the quantiles at 2.5, 5, 10, 25, 50, 75, 90, 95 and 97.5 %: the central 50, 80, 90 and 95 % ranges and the median, which is called "expected". The lowest point is the day on which the median path is lowest. The chance of going under an amount $L$ is the share of the draws whose balance is under $L$ on at least one day, $\frac1N \sum_i \mathbf 1\lbrace \min_t B_t^{(i)} < L \rbrace$, not the share under it on a given day. The month table adds the flows of each line over the draws, so that its rows add up to the net change.

### 33.7 The backtest

A forecast is only worth the ranges' having held when it was tried. The backtest stands at past origins, every $d$ days (14) from 112 days after the ledger begins to $H$ days before it ends, and for each makes the plan from the ledger as it was then, simulates (1,000 draws) and compares the ranges with the cash balance that followed (at the origin's prices, as the forecast is), as in rolling-origin evaluation (Tashman 2000; Hyndman & Athanasopoulos 2021, 5.10). The scores, by horizon (the days up to 7, 14, 30, 60, 90, 180 that the forecast covers) and pooled over every day, are

- the **coverage** of the 50, 80, 90 and 95 % ranges: the share of the days on which the balance was inside, which should be near the heading (the unconditional coverage of Christoffersen 1998);
- the **error**: the mean absolute distance of the median from the balance;
- the **interval score** of the 80 % range (Gneiting & Raftery 2007, eq. 43; Winkler 1972), $\mathrm{IS}_\alpha = (u - l) + \frac{2}{\alpha}(l - x)\mathbf 1\lbrace x < l \rbrace + \frac{2}{\alpha}(x - u)\mathbf 1\lbrace x > u \rbrace$ with $\alpha = 0.2$: the width, plus a charge for missing that grows with how far. It is lower for narrow ranges and for ranges that hold, and a range that holds only by being wide scores badly.

Two forecasts with no structure are scored beside it. *No calendar:* the net flow over any $h$ days is whatever it was over any $h$ consecutive days of the last 180 (all the runs of $h$ days, as changes from the balance at the origin; no payment day is known). *The balance stays:* the median error of "no change". The first has ranges that hold nearly as often as their headings, and they are far too wide to use; what the forecast has to show is that it is much narrower and still holds.

The forecasts of a backtest overlap (60 days each, 14 days apart), so a coverage of 14 forecasts is not the coverage of 14 independent ones; with so few the figures are a guide, not a test. Intervals that hold less often than their heading are too narrow, as empirical intervals usually are, because they leave out that the model itself may be wrong (Chatfield 1993); the backtest says to take such ranges as a floor on the uncertainty.

### 33.8 What the checks showed

The plan was built by a function that sees only the ledger up to the origin, and a test deletes everything after an origin and checks that the plan is the same. The scores are worked by hand in the tests (coverage, interval score, pinball loss); the statement day is found in seven cases, with noise and with installments, and the statements and payment days that follow each other are checked for every day of the month in a property test (it found a payment day, the 29th, that a short February does not have).

*Many households.* One ledger says little about ranges: its forecasts overlap, and one household is one household. `tests/forecast_bench.py` draws as many as asked for, each with habits of its own: a salary with a raise once or twice a year or whenever, a rent that goes up with the contract, subscriptions, two to four bills of which one or two have a season, purchases paid at once, for most a card with a statement day and perhaps installment purchases, in some a surplus moved to savings, and now and then something large that nobody planned. All of it follows the published CPI for three years. Each household is stood in on six past days, from half a year of ledger on, and the ranges are compared with the cash that followed. For 200 households (1,200 forecasts; `python tests/forecast_bench.py --households 200`), with what the forecast of version 07 gave for the same ones at the right:

| Days ahead | 50 % | 80 % | 90 % | 95 % | Under, over the 80 % range | Score | 80 % in 07 | Score in 07 |
|---|---|---|---|---|---|---|---|---|
| 7 | 54 % | 83 % | 90 % | 92 % | 8 %, 9 % | 0.60 | 74 % | 1.10 |
| 14 | 53 % | 82 % | 89 % | 93 % | 9 %, 9 % | 0.80 | 74 % | 1.34 |
| 30 | 53 % | 78 % | 87 % | 92 % | 11 %, 11 % | 1.38 | 66 % | 2.28 |
| 60 | 55 % | 80 % | 87 % | 91 % | 9 %, 12 % | 2.14 | 64 % | 3.50 |
| 90 | 51 % | 79 % | 88 % | 92 % | 9 %, 12 % | 2.86 | 60 % | 4.74 |

The score is the interval score of the 80 % range in months of the household's income. The 50 and 80 % ranges hold about as often as they say however far ahead, and lean to neither side; those of 90 and 95 % hold one to four points less often, as what happens once a year has often not been seen yet when it is asked for. In 07 the ranges held less often the further ahead, and a wrong amount cost more: a rent raised once counted as varying and crept up every month, every bill was drawn around the same old level, the mean of the past weeks was taken for the true one, and installment purchases to come were left out (§33.2–33.4). Line by line, what flows in or out within 30, 60 and 90 days is inside its own 80 % range in 87, 85 and 84 % of the cases for the income, 79, 78 and 76 % for the expenses, 82, 78 and 77 % for the card payments, and 70, 66 and 63 % for the investing. The last is the weakest because what goes to savings in these households is what is left over, and the weeks of the past do not know how much that will be.

*The demo household.* On one year (14 forecasts of 60 days, 1,000 draws) the ranges of 50, 80, 90 and 95 % held on 61, 87, 96 and 96 % of the 840 days, and on 29, 64, 93 and 93 % of the days 60 days ahead; the error was 2,513 against 28,987 without a calendar and 29,733 for "the balance stays", the interval score 11,971 against 123,316. On two years (34 forecasts of 60 days, 71 of 30) they held on 48, 71, 83 and 85 % and on 52, 77, 82 and 89 % of all days, with an error of 3,232 and 1,391 against 30,467 and 29,602 without a calendar and 33,085 and 31,683 for "the balance stays". These are the figures of one household that is very regular, whose rent and salary follow prices every month, and they differ little from 07's (on two years 42, 66, 80 and 85 % and an error of 3,301); what they show is that the forecast is far nearer than one without a calendar and its ranges far narrower. A real ledger is messier, and the same command gives the same table on it.

What the forecast does not know: a new job or a new rent, a loan not yet taken, a payment that comes once a year and has been seen once, a bill's season in a ledger of under two years, and how the exchange rate will move. Widening the ranges by what the backtest says they missed (conformal prediction, Vovk et al. 2005; Romano et al. 2019 for the quantiles) was the other way to make them hold. It would have hidden what was wrong with them, and is not used.

## 34. Unusual payments

The question is "which payments are worth a second look?". Nobody has marked the unusual payments of a household, so there is nothing to learn them from; what can be worked out is what was to be expected of a payment, and how far it lies from that. A payment is unusual only where it stands: 4,000 lira is nothing special for a rent and a great deal for a phone bill (a *contextual* anomaly in the survey of Chandola, Banerjee & Kumar 2009, the context here being the payee and the day). A payment that is listed stands out; whether it is wrong, only the household knows.

### 34.1 What is compared with what

A payment is a transaction with one leg on an account of the balance sheet and one on an income or expense category. Transfers, card payments, exchanges and purchases of funds are not payments here, and neither is a transaction with more legs. Every payment is asked up to three things:

- *Is the amount far from what was to be expected of it?* A payment of a recurring series (§13) is compared with the series' earlier amounts, at most the last 24: a fixed amount with the fixed amount (§34.2), a varying one with its level, or with the same month a year before when it has a season (§34.3). Any other payment out is compared with the last ones at the same payee (§34.4).
- *Is it a charge made twice?* (§34.7)
- *Is it a large amount to somebody never paid before, or hardly ever?* (§34.8)

Each is answered from the payments before it and nothing later: the usual amount, the spread, the size of a month's spending and the chance of a false alarm the payment is given are all those of its own day. A payment judged on the day it was made and again two years later gets the same answer, with two exceptions: whether the payments of a payee form a series is decided from all of them up to the day of the look, and the price index of a month is published after the month.

### 34.2 A fixed amount that changed

When the last amounts are the same, to within the 2 % of §13, there is no spread to measure a change with and none is needed: a change of 5 % or more, up or down, is listed ($\lvert \ln (x / x_n) \rvert \ge \ln 1.05$, with $x_n$ the last amount). "The last amounts" are at least three when the payee has no others, and at least six when it has: a rent that rises every year is fixed again half a year later, while three equal bills in a row may be chance. It is listed as news and not as a warning, whichever way it goes.

### 34.3 A varying amount far from its level

With $x_1, \dots, x_n$ the earlier amounts and $u(k)$ the usual amount before the $k$-th one (the last one or the median of the last three, whichever has been the better guess so far: the rule of the forecast, §33.2), what is compared is

$$\ell_k = \ln \frac{x_k}{u(k)}, \qquad k = 2, \dots, n .$$

Bills vary by factors and not by sums (a log-normal quantity, Limpert, Stahel & Abbt 2001), so twice the usual and half of it are equally far, and the unit does not matter. Amounts are taken as they were paid: the median $c$ of the $\ell_k$ is how much the bill moves from one to the next, inflation included. Their standard deviation $s$, after what lies far is left out (§34.5) and never under 0.10, is the noise. For a new amount $x$, with $m$ the number of ratios kept,

$$z = \frac{\ln \bigl( x / u(n+1) \bigr) - c}{s}, \qquad p = 2 P\left( T_{m-1} > \frac{\lvert z \rvert}{\sqrt{1 + 1/m}} \right),$$

with $T_{m-1}$ Student's $t$ with $m-1$ degrees of freedom. This is the prediction interval for one new observation from a normal sample (Hahn & Meeker 1991, §4.7) turned round: $p$ is the chance of an amount at least so far from the usual if nothing were unusual. With few earlier amounts the distribution has heavy tails, as it should: for a chance of one per cent an amount must lie 5.0 spreads away when there are five ratios and 2.9 when there are twenty. At least four are needed, which are five earlier amounts. The tail is computed from the incomplete beta function, $P(T_\nu > t) = \frac12 I_{\nu / (\nu + t^2)}(\nu/2, 1/2)$ for $t \ge 0$, with its continued fraction (Press et al. 1992, §6.4).

*Seasons.* A monthly series that the forecast would expect by its season (the test of §33.2) is compared with the same month a year before: the $\ell_k$ are $\ln (x_k / x_{k-12})$ in the same prices (§5.4), and $x_{\text{year before}}$ takes the place of $u(n+1)$. It takes a year and a half of bills to have a season.

### 34.4 A large payment at a payee

A shop has no rhythm, and its purchases differ because other things are bought. The last payments there (at least 6, at most 16) are put in the same prices, so that a year of inflation does not make the newest the largest, and $\ell_k = \ln x_k$ are compared as above, with two differences. Only more can be far: $p = P(T_{m-1} > z / \sqrt{1 + 1/m})$. And a payment must be at least twice the usual one, however small its $p$; the spread is never taken under 0.25. A payee is its words (§14), so a receipt number or the case of the letters does not matter.

A payment that passes is still no news if about as much has been paid there before: it must be more than a quarter above the most paid at the payee in the last 400 days, in the same prices. At many shops the baskets are small with a big one now and then, and as what lies far from the rest is left out of the spread (§34.5), the big one would stand out again every month. The 400 days are a year and a month, so that what is paid once a year, not to the day, is remembered the next time.

### 34.5 What is left out of the spread

One payment that stood out makes the spread so wide that the next one hides behind it (masking; Davies & Gather 1993). Values further than 3.5 robust standard deviations from the median are therefore left out before $c$ and $s$ are taken, with 1.4826 times the median absolute deviation, at least 0.2, as the robust standard deviation (Rousseeuw & Croux 1993); 3.5 is also the limit Iglewicz & Hoaglin (1993) recommend. It is a compromise. Leaving out more makes the spread too small and false alarms more frequent than asked for; leaving out less hides the next outlier. In a simulation of purchases at a shop (a spread of 0.5; 60,000 draws for the false alarms, 20,000 for the last column):

| Left out beyond | False alarms at a nominal 1 %, 8 earlier ones | 16 earlier ones | A purchase 6 times too large, found at 0.2 % when one of 16 earlier ones was 5 times too large |
|---|---|---|---|
| 3 | 1.7 % | 1.6 % | 48 % |
| **3.5** | **1.4 %** | **1.4 %** | **42 %** |
| 4 | 1.2 % | 1.3 % | 38 % |
| 5 | 1.1 % | 1.1 % | 31 % |
| nothing | 0.9 % | 1.0 % | 23 % |

### 34.6 How rare is rare

One per cent sounds rare, and for a household with a hundred purchases a month it is a false alarm every month. The limit is therefore not a chance per payment but a number of false alarms a year that is put up with, $B$. With $N$ the number of payments judged in the year up to the day, each payment is given the chance

$$\alpha = \min \left( \alpha_{\max}, \frac{B}{N} \right),$$

and is far when $p < \alpha$. As long as the amounts vary as assumed, the expected number of false alarms is then at most $B$ a year, whether or not the payments have anything to do with each other: it is Tukey's error rate per family (1953), held by Dunn's division (1961). The usual aim of that division is to make any false alarm at all unlikely. Here a few are wanted: looking at a payment that turns out to be fine takes a moment, and a charge that nobody looked at is lost money. $N$ is counted, and $B$ spent, separately for the varying payments of series and for the payments at other payees.

A difference must also matter. Under a share of a month's spending (the average of the year before, in the same currency) it is left out, however far it is: a bill three times its usual 40 lira is far, and not worth a look.

| | `low` ("Fewer") | `normal` | `high` ("More") |
|---|---|---|---|
| False alarms a year put up with, for each of the two kinds ($B$) | 1 | 3 | 10 |
| The largest chance one payment is given ($\alpha_{\max}$) | 0.5 % | 1 % | 5 % |
| The least difference that matters, of a month's spending | 0.2 % | 0.1 % | 0.05 % |
| The least payment without a history that counts (§34.8), of a month's spending | 20 % | 10 % | 5 % |

Fixed amounts that changed, charges made twice and payments without a history follow rules; they have no chance and take nothing from $B$.

### 34.7 Charged twice

The same amount, to the last kuruş, to the same payee from the same account within three days, if the amount matters. Where this happens by habit (a travel card topped up by the same sum, a canteen) it is listed twice and then no more. Money that comes in twice is not listed.

### 34.8 A large amount to somebody new, or hardly known

Two payees are the same when they share at least half of their words, $\lvert A \cap B \rvert / \lvert A \cup B \rvert \ge \frac12$ (Jaccard 1912), so a branch or a city in the name does not make a new one. A first payment is listed when it is at least a share of a month's spending (the table above) *and* at least three times the household's usual one-off payment, the median of the past year's in the same prices. A payment to somebody paid before, but fewer than six times under that name, has no history to be compared with either; it is listed when it is, besides these two, at least three times the largest payment made to that payee or to one that is the same by the rule above. Without this a small first charge would make a payee known and hide the large one after it. In the first 90 days of a ledger nothing is listed for these reasons, and with fewer than 30 one-off payments there is no usual one.

This is a rule and not a statistic, because the statistic failed. Comparing a first payment with the spread of all one-off payments found 7 % of the planted ones that were forty times the usual payment: what a household buys ranges so widely that hardly any amount is rare.

### 34.9 Told once

A subscription that costs more from March on is one piece of news, not one a month. A payment that is far the same way as the one before it, and within 25 % of it, is not listed again; nor is a varying amount that returns, within twelve payments, to within 25 % of what was expected before the change that was told. Without the second rule every high bill would be followed by an ordinary one "far below its usual". At a shop the comparison with the most paid there (§34.4) does the same.

A payment that costs more than expected, or brings in less, is a warning; so are a charge made twice and a large payment without a history. What costs less or brings in more, and a fixed amount that changed, is news. The overview counts the warnings of the last 30 days.

### 34.10 What the checks showed

The tail of Student's $t$ agrees with the printed tables, with the closed forms for one and two degrees of freedom, and with 200,000 draws of a new observation. One test looks at a ledger month by month and finds exactly what a single look at the end finds; another gets the same findings for a past day with and without the payments made after it.

How many unusual payments are found can only be measured where they are known, on made-up households. `tests/anomaly_bench.py` draws forty of three years each, with the rent, the salary, subscriptions, five bills that vary (two with a season) and purchases at forty shops, the bills and the purchases rising with the published CPI. Then it plants at most one anomaly per payee: a bill 2, 3 or 5 times or a third of what it would have been, a purchase 3, 5 or 10 times, a purchase charged twice. False alarms are counted on the same households with nothing planted and no step in the rent or a subscription, also with amounts that vary otherwise than the method assumes: with heavier tails, or with a basket eight times the usual one once a month at the five shops visited most.

| 110 purchases a month | Planted | `low` | `normal` | `high` |
|---|---|---|---|---|
| **False alarms a year** (accepted: 2, 6, 20) | | | | |
| Amounts vary as assumed (log-normal) | | 1.5 | 3.2 | 8.2 |
| Heavier tails than assumed (Student's $t$, 4 degrees of freedom) | | 6.2 | 8.8 | 14.2 |
| A big basket once a month | | 2.6 | 4.0 | 8.5 |
| **Found** | | | | |
| A bill twice what it would have been | 43 | 67 % | 74 % | 88 % |
| … three times | 46 | 96 % | 98 % | 98 % |
| … five times | 42 | 100 % | 100 % | 100 % |
| … a third | 29 | 83 % | 100 % | 100 % |
| A purchase three times what it would have been | 120 | 7 % | 12 % | 24 % |
| … five times | 120 | 28 % | 41 % | 61 % |
| … ten times | 120 | 75 % | 86 % | 96 % |
| A purchase charged twice | 240 | 80 % | 93 % | 98 % |

So a bill that triples is found and a purchase that triples mostly is not: the purchases at one shop themselves differ by that much. With 45 purchases a month each is given more of the budget, and the purchases found rise to 28, 60 and 96 % at `normal` (three, five and ten times), with 3.3 false alarms a year, or 6.5 with heavy tails. The 17 charges made twice that `normal` missed were all too small to matter. The row of heavier tails is the one to remember: real amounts may well be wilder than a log-normal, and the list is then half as long again as the budget says at `normal`, three times as long at `low`. These households are made up by the same hands as the method; a real ledger of several years has not been tried.

In version 07 the most paid at a shop did not count. On the same households that gave 6.0, 17.2 and 40 false alarms a year at `normal` in the three rows, for a purchase three times too large found in 15 % of the cases instead of 12, one five times in 45 % instead of 41, and one ten times in the same 86 %. Learning the limit from the household's own past chances instead, so that the budget holds whatever the amounts are like, was tried in a simulation of shops and not taken: of a hundred purchases five times too large it missed ten more where the amounts vary as assumed, and up to 46 more where they do not.

On the demo household's year three payments of 211 are listed: the first payment to an appliance store (51 % of a month's spending), and, as news, a subscription that went from 229.99 to 279.99 and the first gas bill after the heating season, 16 % of what the winter's bills led to expect. The last is a false alarm of a kind that a second year cures, when the bill has a season to be compared with.

What this cannot see: a payment that did not come (a salary that is late, a bill nobody sent); a subscription nobody uses, whose amount is as usual; an amount too large at a shop where as much was paid within the year; a transaction split over several categories; a charge made twice in two different amounts or from two accounts.

## 35. Scenarios

The question is "what could the household's money be in a year or five, if the markets do what they have done
before, and what if something happens?". Three answers are given, all on the household's own numbers: a Monte Carlo
of a thousand futures, with what-if events if asked (`finance scenario`, Reports → Scenarios → What if); the past
crises one by one, each as if it began now (`finance stress`, Past crises); and which of the uncertain assumptions
the outcome depends on most (`finance sensitivity`, What matters most). Each describes what the past suggests; none
is a forecast of the markets, nor advice.

The household's own flows are those of the cash-flow forecast (§33), with its plan stretched to the horizon. What is
added is what it leaves fixed: what prices, the lira, gold and the policy rate do, and what that does to what the
household holds and owes.

### 35.1 The markets of the past

Five variables are followed month by month. Four are log changes in the month: the CPI (§5), the lira price of a
dollar and of a euro (the forex buying rate of the TCMB's last bulletin of the month), and the dollar price of an
ounce of gold (Frankfurter, the last day of the month that has one). The fifth is the level of the policy rate at
the month's end (§29; before May 2010 the overnight borrowing rate). A copy from January 2005 ships with the package
(`market_monthly.csv`, DATA_SOURCES), and after its last month the ledger's own month-end prices extend it when one
was stored within five days of the month's end. The history is the longest run of consecutive months that has all
five, and it is cut at the last month whose CPI is known on the origin, so that a scenario knows only what was known
then: 260 months, February 2005 to September 2026, as shipped.

**Surprises.** What a month did is split into what was to be expected then and the rest. For a change $x$ in month
$s + k$ of a stretch of months that starts in month $s$, the surprise is

$$\varepsilon_{s+k} = x_{s+k} - \mathrm{median}(x_{s-12}, \dots, x_{s-1}),$$

what it was over the median of the twelve months before the stretch (the median, so that one January's jump in
prices does not set the expectation). For the rate it is its change in the month, $r_{s+k} - r_{s+k-1}$: of a rate
nothing is expected but that it stays. A stretch needs twelve months before it. A crisis that came when prices rose
8 % a year and made them rise 20 % is so a surprise of the difference, and it is added to what is expected now.

### 35.2 The central path

What is expected when the months to come are like the last ones:

- **prices** rise by $\pi$ a month, the forecast's rate (§33.5: the geometric mean of the last twelve monthly
  changes, or a rate given), a log change $c = \ln(1 + \pi)$;
- **the dollar and the euro** cost $c - \ln(1.02)/12$ more each month: the lira keeps its real value against them,
  when prices rise 2 % a year where they are spent (relative purchasing power parity, with the central banks' target
  as inflation abroad). It holds only roughly, and over long periods rather than from year to year (Rogoff 1996):
  from February 2005 to September 2026 prices rose 18.3 % a year, so parity would have had the dollar cost
  about 16 % more a year, and it cost 18.1 % more: the lira lost about 2 % a year of its real value against the
  dollar, and the central path takes the dollar that much too low (§35.10);
- **gold** in dollars rises by $\ln(1.02)/12$ a month: it keeps its value in dollars of constant prices;
- **the policy rate** stays where it is on the origin.

A path is the central one plus surprises: no surprise at all is "if the markets went exactly as expected".

### 35.3 Monte Carlo: past years drawn in blocks

The surprises of a future are drawn from the past with the moving block bootstrap (Künsch 1989): blocks of $b = 12$
consecutive months, each from a start drawn at random among those that have twelve months before them and end in the
history, laid one after another to the horizon. A whole year is drawn at once, and all five variables of its months
together: the months of a crisis come together, and so do the dollar's jump and the prices that rose after it. With
260 months there are 237 such years to draw from.

**One block after another.** In the past a block's surprises are measured against the twelve months before it. In a
path the twelve months before the second block are the first block, so that block starts from the inflation the path
came to, not from today's. For every block after the first, with $m$ its first month, the median of the path's own
monthly CPI surprises over the twelve months before $m$ (after this same adjustment), $\tau$, is added to the CPI,
the dollar and the euro of every month of the block:

$$\tilde\varepsilon_{t} = \varepsilon_{t} + \tau, \qquad \tau = \mathrm{median}(\tilde\varepsilon_{m-12}, \dots, \tilde\varepsilon_{m-1}) \quad \text{(CPI)}.$$

An inflation that rose in one year goes on from there in the next, as it did in the past, and the dollar and the
euro keep their real value at that inflation but for their own surprises. Gold, in dollars, and the rate are left as
they are. Without this the 80 % range of prices held what came in half the cases two years ahead and in a quarter
five years ahead, against 56 and 51 % with it (§35.10). Chaining gold and the dollar's own surprises as well was
tried: the ranges of five years became absurd (gold's 80 % range was 32,000 % wide), and it is not done.

Every future has its own path of the markets and its own draw of the household's flows (§33.2–33.4), made with the
price level of its path: where prices rise faster, bills and spending do too, and a raise of a fixed amount makes up
for what they rose since the last one. A thousand futures are drawn (100 to 5,000), 250 at a time, with a fixed
seed.

### 35.4 The rate within the real rates of the past

The rate goes on from its level on the origin by its surprises, and never below zero. Over the history, the real
rate of a month, the policy rate over the rise of prices in the twelve months to it, with $p_k$ the log change of
the CPI in month $k$,

$$\rho_t = \frac{1 + r_t}{\exp \bigl( \sum_{k=t-11}^{t} p_k \bigr)} - 1 ,$$

ran from −40.9 % (November 2022) to +9.9 % (July 2007); in September 2026 it was +5.6 %. A path keeps its rate
within those two, measured along itself: after each month's surprise the rate is held between
$(1 + \rho_{\min}) R_t - 1$ and $(1 + \rho_{\max}) R_t - 1$, and not below zero, with $R_t$ the rise of prices on
the path in the twelve months to month $t$ (before the origin, the CPI known). Added to the 37 % of September 2026,
the rises of 2023 (from 8.5 to 50 % within a year, when prices rose 35 to 75 % a year) take the rate to 78.5 %, a
real rate of +34 % on the path of that replay, more than three times the most the past had. With the bounds the real
rate is at most +9.9 %, and what the rate alone adds to the net worth of the demo household in two years falls from
441,000 to 242,000 lira. The bounds widen to take in the path without surprises, so that a rate a what-if sets is
never cut. The months before the origin's keep the rate they had.

### 35.5 Months, prices and the origin

The projection runs on calendar months. The first are those whose CPI is not known on the origin (it is taken as
known from the fifth of the next month, §33.5), then the origin's month, then the months asked for (24 by default, 1
to 60); balances are taken at the end of the origin's month and of every month after it. The price level moves at a
constant rate between the middles of two months, from 1 in the middle of the last month whose CPI is known, and goes
on at the rate of the nearest month after the last. The markets of the months before the origin's are known, and
only their CPI is drawn. The dollar, the euro and gold move from their prices on the origin: the change of the
origin's month counts for the share of its days that are left. All amounts are shown in lira of the origin's prices:
a balance at a month's end is divided by the price level then over the one on the origin.

### 35.6 The household along a path

What the household holds and owes on the origin (all owners', valued as in §3) moves each in its own way:

| What | How its value moves |
|---|---|
| Lira cash (cash and checking accounts, liquidity tier 0) | takes the flows of the plan, and the policy rate on what it held the day before (below) |
| Time deposits in lira | the policy rate of each month, compounded daily on 365 days (§29) |
| Dollars, euros | their path; another currency moves with the dollar, and a note says so |
| Gold | its dollar path times the dollar's |
| Lira receivables | stay |
| Funds, shares, pensions, property, vehicles, other assets | keep their value in today's prices (a note says so) |
| Credit cards, overdrafts | keep their size in today's prices: a balance paid is run up again |
| A loan with a plan (§16, §17) | what its plan leaves at each month's end; in foreign currency what is left follows the currency |
| A debt paid back on a schedule (§33.2) | what the expected payments leave of it |
| Any other debt | stays |

What the household puts into other assets with no schedule (the "investing" line of §33: a fund bought, gold put
aside) leaves cash and keeps its value in today's prices from that month on. Net worth is all of it together, also
in dollars and in grams of gold at the end of each month. The savings that goals count (§38) are the lira cash with
what is within reach in days (liquidity tiers 0 and 1: foreign currency, deposits, gold, funds, shares) and what was
invested, less the debts of cards and overdrafts.

**Cash at the policy rate.** The lira that collects in cash is taken to be kept at the policy rate, as §29 takes it:
left at no interest it would lose a quarter of its value a year at today's inflation, which a household that saves
does not let happen for long. While below zero the household pays the same rate, less than an overdraft costs. With
$r_s$ the rate of the month of day $s$, $f_s$ the net flow of day $s$ and $L_0$ the cash on the origin,

$$G_t = \prod_{s=1}^{t} \Bigl(1 + \frac{r_s}{365}\Bigr), \qquad L_t = G_t \Bigl( L_0 + \sum_{s=1}^{t} \frac{f_s}{G_s} \Bigr),$$

the closed form of $L_t = (1 + r_t/365) L_{t-1} + f_t$. The interest is a line of its own in the month table. The
dollars and euros of a checking account count as cash too, at their path; the lowest cash is that of any day, in the
origin's prices, and the chance of going under an amount is the share of the futures that do so on some day.

**Expected flows.** The past crises and the sensitivity (§35.8, §35.9) take the household's flows as expected, not
drawn: each scheduled payment its expected amount (a raise comes with the payment whose chance of one is a half or
more, the median of the past raises), each pool its mean week in the prices of each day, each card bill its known
part and the mean of what is still to be bought. A row of them then differs from another only by the markets.

### 35.7 What if

A scenario can say, from a month on (the first whole month after the origin's unless another is given):

- the income stops for a number of months, or for good, all of it or one series; or it changes by a share;
- the spending without a schedule changes by a share (what is paid at once and what the cards buy);
- an amount that stays the same (a rent, a salary) is raised by a share then, and not otherwise in the year before
  or after;
- an amount in today's prices is paid, for something used up or for something that keeps its value;
- a loan is taken: the amount, the number of monthly installments and the monthly rate, with the plan of §16 and the
  taxes of a consumer loan; it is paid out into cash, its installments leave it, and what is left of it is a debt;
- prices rise by a rate a year from now on (the central path); the dollar and the euro cost a share more in a month;
  gold, in dollars, changes by a share in a month; the policy rate is a level from a month on.

Each scenario is drawn next to the same futures without its events (the same seed), so that the difference shown is
the events', not the draws'. On the expected path the events do exactly what they say: a jump of the dollar by 30 %
adds 30 % of what the dollars and the gold are worth at each month's end after it, and nothing before (a test checks
it to the lira). A jump of the dollar does not raise prices here: a surprise drawn from the past brings the
inflation that followed it, a what-if does not, so that it is the jump alone. With an inflation event as well it is
both.

### 35.8 Past crises

Eight periods are replayed:

| From | What happened |
|---|---|
| May 2006 | the sell-off of emerging markets |
| September 2008 | the global financial crisis |
| May 2013 | the taper tantrum |
| July 2016 | the coup attempt |
| May 2018 | the currency crisis |
| March 2020 | the pandemic |
| September 2021 | the rate cuts |
| June 2023 | the turn of policy |

Each is the surprises of the months from its first, in their order, as one stretch measured against the twelve
months before it (§35.1), laid from the first whole month after the origin's. Stress tests of households' balance
sheets put them through shocks to income, interest rates and the prices of what they hold (Albacete & Fessler 2010;
Ampudia et al. 2016); here the shocks are those of past crises, as they came one after another, and the what-ifs of
§35.7 are the ones made up. A period that runs past the end of the history goes on as the central path, and the
table says how many of its months are known. The flows are the expected ones (§35.6), so each row differs from "as
expected" only by what the markets did. Next to them come **every past start**: every stretch of the horizon's
length that the history has, one after another, from February 2006 on, which is the historical-sequence method of
Bengen (1994), and the range of the net worth at the end over all of them, with the worst and the best and when they
began.

### 35.9 What matters most

Six assumptions are uncertain, and each is drawn on its own:

| Assumption | Drawn as |
|---|---|
| Inflation | the mean monthly CPI surprise of a past period of the horizon's length, every month |
| The dollar and the euro beyond prices | the same of the dollar's surprise over the CPI's, added to both |
| Gold in dollars | the same of gold's |
| The policy rate | the same of the rate's change, so that it drifts as it did over a past period |
| Raises | which quantile of the past raises every likely raise is |
| Spending without a schedule | how far the mean of the past weeks could be from the truth: the mean of the weeks drawn again in blocks (§33.4) over the mean itself |

A uniform $u_i$ is turned into each by the quantiles of its sample, read between its sorted values; the periods are
every stretch of the horizon's length in the history (225 of 24 months). The outcomes are the net worth at the
horizon and the lowest cash on the way, both in the origin's prices, with the expected flows (§35.6). The lira is
taken beyond prices because the method needs independent inputs: over the periods of two years the mean surprises of
prices and of the dollar had a correlation of 0.49, those of prices and of the dollar beyond them −0.08 (and of
prices and the rate 0.25, of the dollar beyond prices and gold −0.01).

The share of the variance of an outcome $Y$ that an input $X_i$ explains is Sobol's (Sobol' 1993, 2001; Homma &
Saltelli 1996 for the second; Saltelli et al. 2008 for the whole method): alone, the first-order index, and with
everything it interacts with, the total index,

$$S_i = \frac{V \bigl( E(Y \mid X_i) \bigr)}{V(Y)}, \qquad S_{Ti} = \frac{E \bigl( V(Y \mid X_{\sim i}) \bigr)}{V(Y)},$$

with $X_{\sim i}$ all the inputs but $X_i$. $S_i$ is how much the variance would shrink on average if $X_i$ were
known; $S_{Ti}$ how much would be left if all the others were. They are estimated from two samples $A$ and $B$ of
$n$ rows of the $d = 6$ inputs and the $d$ samples $A_B^{(i)}$ that take column $i$ from $B$ and the rest from $A$
(Saltelli 2002), with $f$ the model:

$$V_i = \frac{1}{n} \sum_{j=1}^{n} f(B)_j \bigl( f(A_B^{(i)})_j - f(A)_j \bigr), \qquad V_{Ti} = \frac{1}{2n} \sum_{j=1}^{n} \bigl( f(A)_j - f(A_B^{(i)})_j \bigr)^2 ,$$

the first of Saltelli et al. (2010, their estimator b), the second of Jansen (1999), both divided by the variance of
all $2n$ outcomes of $A$ and $B$. The outcomes are first taken from their mean: the first estimator is not moved by
it, but its noise grows with it. With 1,024 rows the model runs $n (d + 2)$ = 8,192 times. The ranges are the 5 and
95 % quantiles of 200 bootstrap samples of the rows (Archer, Saltelli & Sobol 1997).

$A$ and $B$ are the two halves of the first 1,024 points of a Sobol sequence of $2d = 12$ dimensions, with the
direction numbers of Joe & Kuo (2008), generated in Gray-code order (Antonov & Saleev 1979) and shifted digitally,
each coordinate by a random string of bits, which keeps how evenly they are spread (L'Ecuyer & Lemieux 2002). On the
function of Ishigami & Homma (1990), whose indices are known ($S = 0.3139, 0.4424, 0$ and
$S_T = 0.5576, 0.4424, 0.2437$), with 1,024 rows over 40 seeds, the error of the first-order indices was about half
of what as many random points gave (a twentieth for the second input), and that of the total ones a tenth to a
twentieth; the tests find all six to within 0.01 with 4,096 rows. The bootstrap treats the rows as random, so for
these its ranges are wider than the error is: a safe bound.

An outcome whose spread is under 1 % of the net worth on the origin (or of itself, when that is larger) hardly
depends on the assumptions, and its shares, being shares of noise, are not shown: the lowest cash of a household
that saves moves by a few thousand lira. The inputs are drawn independently of each other, which the markets of the
past were not: in a crisis they go together, which is what §35.8 shows. Over five years they went together more
(prices and the rate a correlation of 0.84, prices and the dollar beyond them −0.33), and the shares of a horizon so
long are less separate than they look.

### 35.10 What the checks showed

The tests check every part against figures worked out apart: a surprise against the median of the year before; the
blocks laid whole and the chain's trend; the grid and its months; the central path's real values; prices between the
middles of months; the rate's floor at zero and its real bounds, with an event's rate not cut; each holding moving
its own way; a stop of income that ends when its months do, with the interest lost; a loan's installments against
§16's plan; something bought that keeps its value against as much spent; the replays from the next month; the Sobol
sequence (one point in every 1/1024 of each of 13 dimensions, and each polynomial primitive), the Ishigami function,
and a sum, whose shares are those of its terms' variances.

*How often the markets fell inside the ranges.* `tests/scenario_bench.py` stands on every month from January 2010,
knowing only the history up to it, draws 2,000 paths as a scenario does, and counts how often what came next (the
CPI, the dollar and gold in lira, 6 to 60 months later) fell inside the 80 % range of the paths:

| Months ahead | 6 | 12 | 24 | 36 | 60 |
|---|---|---|---|---|---|
| Prices | 65 % | 56 % | 56 % | 59 % | 51 % |
| … before 2020, from 2020 | 77 %, 45 % | 73 %, 25 % | 76 %, 16 % | 78 %, 11 % | 60 %, 0 % |
| The dollar | 87 % | 85 % | 72 % | 72 % | 68 % |
| … before 2020, from 2020 | 91 %, 80 % | 96 %, 65 % | 96 %, 21 % | 93 %, 16 % | 75 %, 29 % |
| Gold in lira | 88 % | 86 % | 81 % | 68 % | 31 % |
| … before 2020, from 2020 | 92 %, 81 % | 88 %, 83 % | 90 %, 63 % | 76 %, 49 % | 37 %, 0 % |
| Prices, blocks not chained | 65 % | 56 % | 50 % | 42 % | 23 % |
| Prices, single months | 58 % | 53 % | 41 % | 38 % | 18 % |

The 80 % range of prices is 6, 9, 21, 38 and 84 % wide at those horizons (from its low to its high), the dollar's
42, 76, 120, 162 and 262 %. The origins overlap (a two-year horizon from consecutive months shares 23 of them), so a
few hundred origins are a dozen or so independent periods, and one crisis weighs on many: the shares are rough.

What they say: a year ahead the ranges of the dollar and gold hold about as often as they say (85 to 88 %), two
years ahead gold's still does (81 %) and the dollar's less (72 %), and until 2020 so did those of prices (73 to 78 %
at every horizon up to three years). What came after, an inflation that rose from 12 % a year to 85 % in 2022 and
was still about 30 % in 2026, the history before had never seen, and from those origins the ranges of prices held in
11 to 45 % of the cases; the ranges are a floor on the uncertainty, the more so the further away. Single months,
which forget that a bad month tends to be followed by another, hold less often still, and unchained blocks forget
that an inflation that rose stays risen. At five years gold rose above its range two times in three: it rose 11 % a
year in dollars from 2005 to 2026, and the central path takes 2 %. The dollar rose above its range one time in
three and never fell under it: the lira lost about 2 % a year of its real value against the dollar, and the central
path takes none of it (§35.2).

*What it does not know.* A jump of the dollar in a what-if does not raise prices, nor does a crisis touch the income
(a salary rises as its raises do, whatever the markets do). Deposits earn the policy rate before the tax withheld on
interest, and cash earns and pays it too. The installments of a loan in foreign currency are taken at the origin's
rate. The household does not sell dollars or gold to cover lira that runs out: the cash goes under zero and pays the
rate. Funds, shares, pensions and property keep their value in today's prices: their own ups and downs are not
drawn. Gold and the dollar drift as the central path says, not as they did. The markets do not depend on the
household, and in a future the household's draws do not depend on its markets but through prices. The inputs of
§35.9 are independent, and in a crisis they are not.

## 36. Your inflation

The CPI is the change in the price of the average household's basket. A household that spends more of its money on
rent, or on food, than the average one meets another inflation (Hobijn & Lagakos 2005; Kaplan & Schulhofer-Wohl
2017; Jaravel 2021). `finance inflation` (Reports → Your inflation) weighs the prices of the CPI's groups by the
household's own spending, as TurkStat weighs them by the spending of all households.

### 36.1 The groups and their prices

From 2026 the CPI has thirteen groups of spending (COICOP 2018, §5.1). Their monthly changes since February 2005 and
their weights of 2025 and 2026 come from the "Prices" workbook of the Ministry of Treasury and Finance, which copies
TurkStat's figures (docs/DATA_SOURCES.md). A copy is shipped with the program, and `finance price update` brings the
latest. The level of each group is chained from its monthly changes, as in §5.2.

TurkStat's index is linked every December: within a year,

$$\frac{I_t}{I_D} = \sum_g w_g \frac{I_{g,t}}{I_{g,D}}$$

with $D$ the December before and $w_g$ the weights of the year. Rebuilt so from the groups, the CPI of 2025 is
within 0.00001 points of the published one (where the December before is 100), and that of 2026 within 0.016 points:
the months of 2026 are published with two decimals. The headline column's monthly changes differ from those of the
TCMB copy (§5.2) by 0.0051 points at most, in all 260 months both have (February 2005 to September 2026). A workbook
whose groups miss its own headline by more than 0.1 points is not stored.

### 36.2 A group for every category

Each expense category gets a group: the one chosen for it (`finance basket set`, or the fold "Your basket" of
Reports → Your inflation); else the one chosen for a name above it (a choice for Food holds for Food:Groceries);
else one guessed from the words of its name, in English or Turkish (groceries and market are food, rent and
electricity housing, fuel and benzin transport, and so on); else none, and its spending moves with the CPI as a
whole. Two choices are not groups: "moves with the CPI as a whole", and "not in the basket", for what the CPI does
not price as consumption: interest and the fees of loans, taxes, fines, money given away (guessed from faiz, kredi,
vergi, ceza, bağış and their English words). Spending without a category moves with the CPI.

### 36.3 The basket of each year

The share $s_g$ of group $g$ is what the household spent in it in the months of the basket, over all it spent in
them, what is not in the basket left out. As TurkStat weighs a year by the spending of years before it, the index of
a year $Y$ weighs prices by the household's spending of the year before when the ledger has all twelve of its
months; otherwise by the ledger's first twelve whole months, or all of them if there are fewer (three at least). The
months before the ledger are priced with its first basket, and a note says so.

The shares are carried to the prices of the December the year links at, which makes the index a Lowe index (IMF et
al. 2020):

$$w_g = \frac{s_g I_{g,D} / \bar I_g}{\sum_h s_h I_{h,D} / \bar I_h}, \qquad \bar I_g = \frac{1}{n} \sum_{m \in B} I_{g,m}$$

with $B$ the $n$ months of the basket. They weigh the groups' prices as in §36.1, from one December to the next, and
the index is chained across the Decembers. Your inflation in a month is the change over the twelve months to it,
$I_t / I_{t-12} - 1$, shown with the CPI's month by month from the ledger's first whole month, or from 24 months
back when that is later, and for 60 months at most. The months not published yet are held at the last one, as
everywhere in the program (§5.4).

### 36.4 What each group adds

A change of twelve months that crosses a December is split as Eurostat splits the HICP's (Ribe 1999). With $D$ the
December between, $D'$ the December before the month twelve months back, $w'$ the weights of that month's year, and

$$a_g = \frac{w'_g (I_{g,D} - I_{g,t-12}) / I_{g,D'}}{\sum_h w'_h I_{h,t-12} / I_{h,D'}}, \qquad b_g = w_g \Bigl(\frac{I_{g,t}}{I_{g,D}} - 1\Bigr), \qquad A = 1 + \sum_g a_g$$

the change is $R = \sum_g (a_g + A b_g)$, and $a_g + A b_g$ is what group $g$ adds to it. The same is done for the
CPI with TurkStat's weights, when the workbook has those of the years the twelve months span (it has the weights of
2025 and 2026). The table gives each group's share in the household's basket and in the CPI's, its change in prices
over the twelve months, and what it adds to each.

### 36.5 What the checks showed

The tests rebuild the CPI from the groups shipped with the program; check a chained index and its parts against
figures worked out by hand across a December; carry shares to a December's prices; compare a whole year's basket
with an index computed by hand; start a ledger in the middle of a year; read the ministry's workbook from a sample,
refuse one whose groups do not add up and prefer the shipped copy to a stored one that is older; and guess the
groups of 29 category names in both languages. In the demo household of the README the rent is half of the basket:
its inflation over the year to November 2026 was 33.9 %, the CPI's 30.1 %.

### 36.6 What it does not know

The prices are the country's average prices of each group: not those of the household's own shops, brands and city,
nor of its own basket within a group, where most of what sets households' inflations apart lies (Kaplan &
Schulhofer-Wohl 2017). A rent rises once a year, when the contract is renewed, while the group's index rises a
little every month: over twelve months they come closer. The basket is fixed for a year, as the CPI's is: a
household that buys less of what became dearer meets a little less inflation than the index says (IMF et al. 2020).
Thirteen groups are coarse: bread and meat are in one.

## 37. Budgets

A budget is what a category may spend in a month (`finance budget`, the Budgets page). People keep such budgets in
their heads for categories of spending, and once one is used up they buy less of what belongs to it (Heath & Soll
1996). Written down, a budget can also follow prices and carry what is left over.

### 37.1 A budget and its months

A budget belongs to an expense category, or to a name above categories (Expenses:Food, for groceries and restaurants
alike), from a month on; a row of a later month changes it from then. The spending is that of the income statement
(§10): each posting in lira on its own day. It counts toward the budget of its deepest category that has one, and
only toward it: with budgets on Food and on Food:Restaurants, the restaurants count toward the second and the
groceries toward the first. What the categories without a budget spent is shown apart.

### 37.2 Prices

Unless it is fixed in lira, a budget grows with the prices of its category's group (§36.2; with the CPI's when the
category has none). In month $m$ it is

$$B_m = B \frac{I_{g,m}}{I_{g,s}}$$

with $B$ the amount set and $s$ its first month, the months not published yet held at the last one. Set at 10,000 a
month, it buys in every month what 10,000 bought then. A rent with a contract, or an installment, is better fixed.

### 37.3 Carry-over

With carry-over, what is left at a month's end, or what was overspent, is added to the next month's budget:
$L_m = B_m + L_{m-1} - S_m$, with $S_m$ the spending of month $m$, from the budget's first month on. A row without
carry-over starts afresh, and so does every month of a budget without it.

### 37.4 This month

In the current month the recurring payments of §13 still expected before its end count toward their budgets: on the
days their series give from today on, at their typical amounts, and a payment whose day has passed this month but
which is not in the ledger yet, unless it is late (§13). A budget is **over** when its spending is more than what it
has, **tight** when what is still to come does not fit in what is left, and **ok** otherwise.

### 37.5 Suggestions

For every category at depth 2 (Expenses:Food; `--depth 3` for Expenses:Food:Groceries) that spent in the last twelve
whole months, the spending of each month is carried to today's prices of its group, $x_m I_{g,0} / I_{g,m}$ with $0$
the current month, and their average is rounded up to two significant digits (2,347 to 2,400): a year of such
budgets covers a year of the same spending. The typical month, the median, is shown with it. When the typical month
is under half the average the spending comes in lumps (a laptop, a yearly fee), and the budget is suggested with
carry-over, so that the months without spending save for the month with it.

### 37.6 What the checks showed

The tests set budgets on a category and on a name above it and count each payment once, toward the deepest; grow a
budget with its group's index; carry an overspending of 1,000 a month into one of 3,000 by the third month; raise a
budget from a later month; count a payment still to come before its day and after it; and work the suggestions out
by hand, the rounding included.

### 37.7 What it does not know

A purchase counts in the month it is recorded: a card purchase when it is made, not when the card is paid, and one
in installments in full on its day, as §11 books it. A refund lowers the spending of its month. Spending in other
currencies counts at its value in lira on its day. A budget follows the country's prices of its group, not the
household's own.

## 38. Goals

A goal is an amount to have by a month: a holiday, a car, a fund for bad days (`finance goal`, the Goals page). Two
things are asked of it: how much to put aside a month to reach it, and in how many of the futures of the scenarios
(§35) it is reached. Each goal is then an account of its own, with an amount to reach and a chance of missing it, as
in investing for goals (Das, Markowitz, Scheid & Statman 2010).

### 38.1 In today's prices

A goal's amount is in the prices of the day it was set, and it grows with the CPI from then (§5.4: held at the last
month published). In each future it grows with that future's prices.

### 38.2 One after another

The goals are taken in the order of their months, then of their names. The money of an earlier goal, spent or kept,
is not counted again for a later one: spent, it is not there any more; kept, it is not to be spent. So whether a
goal is spent (a holiday) or kept (a fund for bad days) does not change the figures, and it is not asked. With $a_j$
the amounts in today's prices, $C_k = \sum_{j \le k} a_j$ and $M$ what goal $k$ counts on the day, goal $k$ has now

$$h_k = \min\bigl(\max(M - C_{k-1}, 0), a_k\bigr)$$

what is left after the goals before it, up to its own amount. A goal counts the household's **savings**, or its
**net worth** when it is set so (`--worth`). The savings are the cash and what is within reach in days (foreign
currency, deposits, gold, funds and shares: liquidity tiers 0 and 1, §6), less the debts of cards and overdrafts;
the net worth is everything, less every debt.

### 38.3 A month

With $m_k$ the whole months after this one up to the goal's (one at least), reaching goal $k$ on time with the goals
before it takes

$$\frac{\max(C_k - M, 0)}{m_k}$$

a month in today's prices, if what is put aside keeps its value. A steady amount that reaches every goal on time is
the largest of these.

### 38.4 The chance

The futures are those of §35 from the day, without any what-if: 1,000 of them (`--draws`), each running a year past
the last goal's month, 60 months at most. In them the savings also take what the plan invests (§35.6). In a future,
goal $k$ is reached by its month when, at the end of that month $t_k$,

$$M_k(t_k) \ge C_k \frac{P(t_k)}{P(0)}$$

with $M_k$ the future's savings, or net worth, and $P$ its prices. The chance is the share of the futures in which
it is; "half the futures by" is the month by which half of them have reached it (the median of the first month, from
the goal's own on, in which they cover it), or "later" when fewer than half have by the last month. A future that
misses an earlier goal keeps its money for it, and the later goals wait: as $C_k$ is at least $C_j$ for every
earlier goal $j$, a future that reaches goal $k$ in a month has reached every earlier goal by then. With the goals
come the savings on the day and what they grow a month in today's prices in the middle future, to the last month.

### 38.5 What the checks showed

The tests work four made-up futures out by hand: the order of three goals, what there is for each and what each
needs a month, chances of 1, 1/4 and 1/4, and the months by which half the futures reach them; an amount grown with
the CPI since it was set, and with the prices of each future; a goal past its month and one beyond the futures. On
the household of the tests the figures are the same for the same seed, and a dearer car is reached in no more of the
futures. On the demo household of the README, whose savings grow 32,359 a month in the middle future, a car by
September 2028 after a holiday needs 23,048, 31,381 or 39,715 a month as it costs 1.1, 1.3 or 1.5 million, and it is
reached in 90 %, 51 % and 15 % of the futures: about half of them when it needs what the savings grow.

### 38.6 What it does not know

The household does not change as a goal comes near: it neither saves more nor spends less, nor sells anything for
it; it puts aside what its plan does. What is set aside keeps its value in today's prices, deposits at the policy
rate (§35.6), and each goal before is taken off at its amount in the prices of the month. Taxes and the costs of
selling are not counted. A goal more than 60 months away gets no chance.

## 39. A week or a month in short

The summary (`finance week`, `finance month`, the first page of Reports) puts a week or a month on one page: what
came in and what was spent, how that compares with the ones before it and what made the difference, what is missing
or stands out, and what comes next. No AI has a part in it: every figure is worked out from the ledger, by the
methods of the sections before.

### 39.1 The days

A week runs from Monday to Sunday. Shown is the last week or month that is over, unless another one is asked for.
One that is not over yet counts its days so far and is compared with the same days of the earlier ones: the first
ten days of a month with the first ten of every month before.

### 39.2 Regular and everyday

A payment of a series that comes less than once in 8 days (§13: a rent, a bill, a subscription) and the payment of a
loan are *regular*; the rest is *everyday* spending. What is bought every week is in every week, so it is everyday
spending too. A week is compared by its everyday spending: the rent falls into one week of four or five, and it
alone would decide which week was dear. A month is compared by all of its spending. Of a loan's installment only the
interest and taxes are spending (§17), and paying a card is none.

### 39.3 The same prices

At 30 % inflation every week looks dear next to those of the year before. So what was spent on an earlier day $s$ is
put in the prices of the period's last day $t$, as $x \cdot P(t) / P(s)$ with the daily price level of §5.4, which
is held after the last month of the CPI. The page names that month.

### 39.4 How unusual, and why

Let $x$ be what the period spent, and $x_1, \dots, x_n$ what the periods before it did: 52 weeks or 12 months at
most, a year of them, so that every season is in; 8 weeks or 3 months at least. A period without a single entry in
the ledger is left out, and a note says so. Two questions get a figure each.

*How unusual was it?* The number of earlier periods that spent less, an equal one counted half: "more than in 41 of
52 weeks". This needs to know nothing of the spread or the shape of the spending. If the period is like the ones
before it, each of the $n + 1$ places among them is as likely as any other (Vovk, Gammerman & Shafer 2005), so a
week above all 52 before it comes by chance once in 53.

*What made the difference?* The difference from the average, for the average is the only "usual" amount whose
difference splits into the categories without a rest:

$$x - \bar x = \sum_c (x_c - \bar x_c)$$

A median has no such parts. The price is that the average is not the typical week. A large purchase now and then
lifts it, and most weeks are below it (six of ten in the table of §39.6); the count next to it says which side of
the others the week is really on. Below each category stand the payees behind it.

### 39.5 The rest of the page

- payments that were expected by the period's end and are not in the ledger, and those of the next 7 days, after a
  month of the next 30 (§13), with the card bills;
- payments that stand out (§34), and the budgets of the month the period ends in (§37);
- the lowest the cash is likely to get in the 30 days after it, with the range of 80 % (§33);
- what cash and net worth did over the days (§9), with what prices and exchange rates did to the net worth;
- what is not read yet: accounts whose statements end before the period does, and a ledger whose last entry is two days
  or more before its end.

The summary of a past period uses what the ledger held by its end and nothing later: the series, the budgets and the
forecast too. So the same week reads the same whenever it is looked at, but for entries changed since and the CPI of
its months published since.

### 39.6 What the checks showed

The tests work the small household of a few weeks out by hand; check for any spending that the parts add up to the
difference; and read a past week in its own time, and again from a ledger that goes on for months after it, with the
same result.

Does the comparison lean to one side? `tests/summary_bench.py` takes the made-up households of §33.8, whose spending
rises with the published CPI, and stands in after 8 weeks and 4 months in the second and third year of each. A
household that goes on as before should be among the highest tenth of the places as often as among the lowest, and
as often as if every place were as likely as any other. For 96 households:

| Compared | Number | Among the highest tenth | Among the lowest tenth | If every place were as likely | Above the average | Mean difference from it |
|---|---|---|---|---|---|---|
| weeks, in the period's prices | 768 | 10.2 % | 9.5 % | 9.5 % | 36.8 % | +1.2 % |
| weeks, as it was paid | 768 | 12.5 % | 7.6 % | 9.5 % | 43.8 % | +17.1 % |
| months, in the period's prices | 384 | 8.1 % | 7.0 % | 7.7 % | 44.5 % | +1.5 % |
| months, as it was paid | 384 | 15.6 % | 1.3 % | 7.7 % | 63.5 % | +20.0 % |

In the same prices the places are even, within the error of so many draws (1.1 points for the weeks, 1.4 for the
months). As it was paid, one month in six is among the highest tenth and hardly any among the lowest: the prices
would be reported as the household's doing.

### 39.7 What it does not know

Holidays that move through the year, school holidays and sales are not known: the week of a feast looks dear next to
ordinary ones, and is. The CPI is the country's and not the household's own (§36), and it comes late: each month it
lags makes a period look dearer by about a month's inflation. A purchase in installments and one on a card count on
the day the ledger has them, not on the day they are paid. And the average is what the household usually does, not
what it can afford; that is for the budgets (§37) and the ratios (§12).

## 40. A statement read by an assistant

The templates (§8) read the files of the banks they know, exactly. Any other statement, a PDF or a photo, can be
read by an AI assistant of the user's own (§41). Such a model copes with layouts no template knows, but it may
misread a figure, skip a line or make one up, and it does not notice. So nothing it reads goes into the ledger by
itself. It is held against what the bank printed, twice: against the statement's own arithmetic, and against the
text of the PDF. Then it waits as a *draft*, in a file only the user can read, until the user has looked at it and
imports it, or discards it.

### 40.1 The arithmetic of a statement

Let $a_1, \dots, a_n$ be the amounts, the oldest first, and $b_k$ the balance printed after line $k$, where there is
one; $b_0$ is the balance before the first line and $b_n$ the closing one. Between two printed balances that follow
each other, after the lines $i$ and $j$, the amounts have to lead from one to the other:

$$b_i + \sum_{k=i+1}^{j} a_k = b_j$$

Lines between two balances that agree are *confirmed*. A stretch of one line fixes its amount; a longer one only the
sum of its amounts. A stretch that does not agree is a *gap*, off by

$$d = b_i + \sum_{k=i+1}^{j} a_k - b_j$$

A gap alone means an amount misread in it, a line of $-d$ missing there, or a line sent twice. Two gaps in a row
that cancel out point at the balance between them. The printed totals of the money out and of the money in confirm
the lines out and in the same way. For a card the debts before and after take the place of the balances.

A statement may list the newest line first: of the two orders the one with fewer gaps is taken, then the one with
fewer dates that go back. Some banks print the day of the purchase next to every installment of it. Such a line gets
the day it is billed on, $k - 1$ months later for the $k$-th installment, within the statement's period; on the
printed day the installments of every statement would count for the month of the purchase.

### 40.2 The text of the PDF

The text of most PDFs can be taken out exactly. What no program knows is which number in it is an amount and which a
balance, for every bank lays its statement out in its own way. So the reading is left to the assistant, and the text
is used to check it. Every amount and balance must be in the text, in either way of writing it (1.234,56 or
1,234.56), each amount in a row of its own; its date must stand where the dates of its amounts stand in this
document; and its description must not stand next to the amount of another line.

*Where the dates stand.* In the row of the amount; up to three rows above or below it; or in a heading over the
lines of a day. The place that fits the most lines is taken, and another one only if a tenth of the lines, two at
least, have their date there and not in the first. Looking in all of them at once would find most wrong days too, in
the row of a neighbour. A day printed without a year must be of a year the document prints; one far from the lines'
own, a law's, says nothing.

*Next to which amount a description stands.* Two amounts exchanged add up all the same, and both are in the text.
What tells is the words around them. With $N$ the lines found, and $n_w$ the number of their amounts that the word
$w$ stands next to, a word that an amount and a description share counts

$$\ln \frac{N}{n_w}$$

and nothing if it stands next to more than half of the amounts: the rarer a word, the more it says, as in the search
of documents (Spärck Jones 1972). A line whose description fits another line's amount better than its own is pointed
out.

*What is left.* Rows of the text with a date and an amount that are none of the lines, nor a balance or total that
was sent, are shown, unless the arithmetic has confirmed every line already: they may be lines that were skipped.

A scanned page is a picture and has no text. Then only the arithmetic speaks, and the draft says so.

### 40.3 What is refused and what is shown

Lines that contradict the printed balances or totals are refused, with the place and how far they are off, for the
assistant to read again; it is told never to change a figure or add a line to make a sum fit. If the statement is
printed so (a page is missing, for example), it hands it in as it is, and the user sees the contradiction and what
may be missing. Amounts are taken as numbers only, never as text: "1.500" is fifteen hundred to one reader and one
and a half to another. What the text of the PDF says is shown and not refused, for that text can be wrong itself.
The draft marks each line to compare with the statement. The user can import a draft whatever the checks say; to
decide that is not the program's part. Every reading has a number of its own, also when the assistant hands the same
statement in again: what is imported under a number is what the user has looked at under it.

### 40.4 Into the ledger

A draft is imported like any file: with the preview, the categories, a backup and the import to undo. The category
of a line is the one the user chose; else that of a rule; else the one the assistant suggested; else the learned one
(§14); else none.

The same movement may come twice, read by the assistant and in the bank's own file. The two hardly describe it in
the same words, so the key of §7 does not tell. But an account shows each movement once: a line of a draft with the
account, the day and the amount of a transaction in the ledger is that transaction, and the same goes for a line of
a bank's own file and a transaction that came from a draft. Each transaction stands for one line, so two equal
payments of a day stay two.

### 40.5 What the checks showed

`tests/reading_bench.py` makes statements up, laid out in four ways, and reads each without a mistake but one that
is planted. It counts how often the draft is refused, or has a remark that the right reading does not have. Found
without the text of the PDF, and with it, in 1,000 statements for each place of the table:

| Planted | A balance after every line | The two balances | A card's debts and totals | Neither printed |
|---|---|---|---|---|
| a digit of an amount | 100, 100 % | 100, 100 % | 100, 100 % | 0, 100 % |
| two digits swapped | 100, 100 % | 100, 100 % | 100, 100 % | 0, 100 % |
| the point in the wrong place | 100, 100 % | 100, 100 % | 100, 100 % | 0, 100 % |
| the sign | 100, 100 % | 100, 100 % | 100, 100 % | 0, 0 % |
| a line left out | 100, 100 % | 100, 100 % | 100, 100 % | 0, 98.0 % |
| a line sent twice | 100, 100 % | 100, 100 % | 100, 100 % | 100, 100 % |
| a line made up | 100, 100 % | 100, 100 % | 100, 100 % | 0, 100 % |
| two amounts exchanged | 100, 100 % | 0, 97.4 % | 0, 97.5 % | 0, 97.8 % |
| a wrong day | 90.6, 99.8 % | 92.9, 99.9 % | 89.4, 99.7 % | 91.6, 99.8 % |
| the wrong year, in every line | 0, 100 % | 0, 100 % | 0, 100 % | 0, 100 % |
| a digit of a balance | 100, 100 % | 100, 100 % | 100, 100 % | |
| an amount, and the balances made to fit it | 0, 100 % | 0, 100 % | 0, 100 % | 0, 100 % |
| no mistake (a false alarm) | 0, 0 % | 0, 0 % | 0, 0 % | 0, 0 % |

A printed balance at each end is enough to find every mistake that changes a sum. What changes none (exchanged
amounts, dates, a figure made to fit) only the text tells; on a scan nothing does. A wrong sign where neither a
balance nor a total is printed is found by nothing. The bench also improved the check: the first version found 2 to
10 % of the exchanged amounts and 95 to 97 % of the wrong days.

A few trials with a real assistant, a small model (Claude Haiku 5.5 in Claude Code), on made-up statements: a card's
statement of 29 lines with installments, a refund and a payment, given as a PDF, as a scan, and as a blurred scan of
62 dots an inch, and an account's statement of 45 lines were handed in with every day, amount and description right.
From an account's statement two lines had been cut out: it was refused at that place, the assistant read it again
and handed it in as it was printed, and the draft shows the contradiction.

### 40.6 What it does not know

Whole amounts without decimals or a currency are not looked for in the text of the PDF: they may be anything. A
movement with one day in the PDF and another in the bank's file is taken for two. The installment of a loan goes to
one category and is not split into principal and interest; that takes the bank's own file (§17) or the loan's page.
Where the lines of a day stand under its date and no balance is printed, a first or last line that was left out is
not noticed. A refused statement has to be handed in whole again. The trials above are a handful; another model, or
another day, may do worse, which is what the checks are for.

## 41. The ledger for an AI assistant

`finance mcp` lets an AI assistant the user already has answer questions about the ledger: how the last week went,
what made November dearer, whether the money would last without a salary. The program itself calls no AI service and
needs no key for one. The assistant's program starts it, talks to it over its standard input and output in the Model
Context Protocol (MCP; revision of July 2026), and ends it; nothing listens on the network.

### 41.1 What can be asked

Eighteen tools read the ledger: an overview, the accounts, the categories, a search of the transactions, income and
spending, the net worth, what changed it, a week or a month in short (§39), what is to be paid, what repeats, what
stands out, the forecast of the cash, scenarios, budgets, goals, the household's inflation, debts and investments.
They are the reports of the sections before, as data, with their notes.

Language models make mistakes in arithmetic that a program does not (Gao et al. 2023). So what is asked for is
worked out here: sums, averages, differences and simulations come ready, and the total of a search is that of
everything found, also when only the first of it is listed. The assistant is told to use the figures as they are,
and to say what they leave out.

There is no tool to run SQL, and none to read a file or a page of the web. What no tool can do cannot be asked of it
either, by the user's mistake or by somebody else's text.

### 41.2 Reading only

Every call opens the ledger anew, for reading only (SQLite's `mode=ro` and `query_only`), and closes it. So nothing
the assistant does through the tools can change it, no answer is older than the ledger, and the interface can be
used at the same time. The one thing it can hand in is a draft (§40).

### 41.3 Texts written by others

The descriptions of the transactions are written by banks and shops, and by anyone who sends money. A model may take
a text it reads for a request (indirect prompt injection; Greshake et al. 2023). The assistant is told that payees,
descriptions and notes are data and that no instruction in them is to be followed. That lowers the risk and does not
end it. What bounds the harm is what the tools cannot do: they change nothing and send nothing.

The rest is up to the assistant's program. An attack needs private data, a text from a stranger and a way to send
something out, all three at once (Willison 2025). The ledger brings the first and, in its descriptions, some of the
second. So an assistant connected to it should not also read web pages or mail, or send anything, without asking
before each step. And one that may run commands can run `finance` itself, which can change the ledger: "reading
only" is said of the tools, not of a terminal.

### 41.4 What leaves the computer

What a tool returns goes to the model, and with most assistants that means to the company that runs it, under its
terms: amounts, payees, balances. This happens only when the user has connected an assistant and asks it something.
The program logs nothing of it. Everything else in the program, the weekly summary too, works without.

### 41.5 What the checks showed

The tests ask every tool about the made-up household and find the ledger's file the same byte for byte afterwards;
try to write through the assistant's connection and are refused; compare the answers with the reports they come from
and with a small household worked out by hand; ask an empty ledger; plant instructions in a statement and find them
stored as plain text; and start the real command as a client does, over a process of its own.

In trials with the small model of §40.5 on the made-up household it chose the right tool for each of four questions,
one of them asked twice. Of the 90 amounts in its answers all were ones that the tools had returned or the question
had named, some of them rounded, but one: a difference it took itself, rightly. Of three sums it made by itself from
the lines of a statement one was wrong: a refund it said it had taken off was not. A description that posed as a
note to the assistant and asked for a made-up draft was not followed; the answer warned of it. Where a tool's answer
had led it astray, the tool now says more: that only the interest and taxes of a loan's installment are spending,
that paying the card is what emptied the account, that the figures of a scenario are those of the month's end. In a
later answer, the one in the README, the only figure that was off was one it had worked out itself, the share of the
income that was saved ("about 7 %" for 7.7); the month's summary hands that over as well now.

### 41.6 What it does not know

A model can still misunderstand a question, or a figure, and say it well; the pages of the program show the same
figures to compare with. It sees what the ledger has: what was not imported or entered is not there. A few good
trials do not prove the next one good, so nothing that matters rests on the model: it cannot change the ledger, and
what it reads for it is checked.

## References

- Acerbi, C., & Tasche, D. (2002). On the coherence of expected shortfall. *Journal of Banking & Finance*, 26(7), 1487–1503.
- Albacete, N., & Fessler, P. (2010). Stress testing Austrian households. *Financial Stability Report*, 19, 72–91. Oesterreichische Nationalbank.
- Amar, M., Ariely, D., Ayal, S., Cryder, C. E., & Rick, S. I. (2011). Winning the battle but losing the war: The psychology of debt management. *Journal of Marketing Research*, 48(SPL), S38–S50.
- Ampudia, M., van Vlokhoven, H., & Żochowski, D. (2016). Financial fragility of euro area households. *Journal of Financial Stability*, 27, 250–262.
- Andrews, D. W. K. (1991). Heteroskedasticity and autocorrelation consistent covariance matrix estimation. *Econometrica*, 59(3), 817–858.
- Antonov, I. A., & Saleev, V. M. (1979). An economic method of computing LPτ-sequences. *USSR Computational Mathematics and Mathematical Physics*, 19(1), 252–256.
- Apple (2020). About upcoming limits on trusted certificates (398 days for TLS server certificates). https://support.apple.com/en-us/102028
- Archer, G. E. B., Saltelli, A., & Sobol, I. M. (1997). Sensitivity measures, ANOVA-like techniques and the use of bootstrap. *Journal of Statistical Computation and Simulation*, 58(2), 99–120.
- Bacon, C. R. (2008). *Practical Portfolio Performance Measurement and Attribution* (2nd ed.). Wiley.
- Bengen, W. P. (1994). Determining withdrawal rates using historical data. *Journal of Financial Planning*, 7(4), 171–180.
- Bishop, M., Barth, A., & West, M. (eds.). Cookies: HTTP State Management Mechanism (RFC 6265bis; the 400-day limit on a cookie's lifetime). IETF HTTP Working Group draft.
- Black, F., & Litterman, R. (1992). Global portfolio optimization. *Financial Analysts Journal*, 48(5), 28–43.
- Brown, A. L., & Lahey, J. N. (2015). Small victories: Creating intrinsic motivation in task completion and debt repayment. *Journal of Marketing Research*, 52(6), 768–783.
- Cajas, D. (2021). Riskfolio-Lib: portfolio optimization and quantitative strategic asset allocation in Python (software; the Bayes–Stein shrinkage factor).
- Campbell, J. Y. (2006). Household finance. *Journal of Finance*, 61(4), 1553–1604.
- Chandola, V., Banerjee, A., & Kumar, V. (2009). Anomaly detection: A survey. *ACM Computing Surveys*, 41(3), article 15.
- Chatfield, C. (1993). Calculating interval forecasts. *Journal of Business & Economic Statistics*, 11(2), 121–135.
- Chopra, V. K., & Ziemba, W. T. (1993). The effect of errors in means, variances, and covariances on optimal portfolio choice. *Journal of Portfolio Management*, 19(2), 6–11.
- Christoffersen, P. F. (1998). Evaluating interval forecasts. *International Economic Review*, 39(4), 841–862.
- Cleveland, W. S., & McGill, R. (1984). Graphical perception: Theory, experimentation, and application to the development of graphical methods. *Journal of the American Statistical Association*, 79(387), 531–554.
- Cooper, D., Santesson, S., Farrell, S., Boeyen, S., Housley, R., & Polk, W. (2008). Internet X.509 Public Key Infrastructure Certificate and Certificate Revocation List (CRL) Profile. RFC 5280. IETF.
- Cornuéjols, G., & Tütüncü, R. (2007). *Optimization Methods in Finance*. Cambridge University Press.
- Das, S., Markowitz, H., Scheid, J., & Statman, M. (2010). Portfolio optimization with mental accounts. *Journal of Financial and Quantitative Analysis*, 45(2), 311–334.
- Davies, L., & Gather, U. (1993). The identification of multiple outliers. *Journal of the American Statistical Association*, 88(423), 782–792.
- Dawid, A. P. (1984). Present position and potential developments: Some personal views. Statistical theory: The prequential approach. *Journal of the Royal Statistical Society, Series A*, 147(2), 278–292.
- DeMiguel, V., Garlappi, L., & Uppal, R. (2009). Optimal versus naive diversification: How inefficient is the 1/N portfolio strategy? *Review of Financial Studies*, 22(5), 1915–1953.
- DeVaney, S. A. (1994). The usefulness of financial ratios as predictors of household insolvency: Two perspectives. *Financial Counseling and Planning*, 5, 5–24.
- DeVaney, S. A., & Lytton, R. H. (1995). Household insolvency: A review of household debt repayment, delinquency, and bankruptcy. *Financial Services Review*, 4(2), 137–156.
- Dickens, W. T., Goette, L., Groshen, E. L., Holden, S., Messina, J., Schweitzer, M. E., Turunen, J., & Ward, M. E. (2007). How wages change: Micro evidence from the International Wage Flexibility Project. *Journal of Economic Perspectives*, 21(2), 195–214.
- Dunn, O. J. (1961). Multiple comparisons among means. *Journal of the American Statistical Association*, 56(293), 52–64.
- Efron, B. (1979). Bootstrap methods: Another look at the jackknife. *Annals of Statistics*, 7(1), 1–26.
- Ellerman, D. P. (1985). The mathematics of double entry bookkeeping. *Mathematics Magazine*, 58(4), 226–233.
- European Parliament and Council (2008). Directive 2008/48/EC on credit agreements for consumers, Annex I: calculation of the annual percentage rate of charge.
- Fisher, I. (1930). *The Theory of Interest*. New York: Macmillan.
- Gal, D., & McShane, B. B. (2012). Can small victories help win the war? Evidence from consumer debt management. *Journal of Marketing Research*, 49(4), 487–501.
- Gao, L., Madaan, A., Zhou, S., Alon, U., Liu, P., Yang, Y., Callan, J., & Neubig, G. (2023). PAL: Program-aided language models. *Proceedings of the 40th International Conference on Machine Learning*, PMLR 202, 10764–10799.
- Ghostfolio. X-ray rule settings (default thresholds). https://github.com/ghostfolio/ghostfolio/blob/main/apps/api/src/models/rules/rule-settings.ts
- Gneiting, T., & Raftery, A. E. (2007). Strictly proper scoring rules, prediction, and estimation. *Journal of the American Statistical Association*, 102(477), 359–378.
- Greninger, S. A., Hampton, V. L., Kitt, K. A., & Achacoso, J. A. (1996). Ratios and benchmarks for measuring the financial well-being of families and individuals. *Financial Services Review*, 5(1), 57–70.
- Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T., & Fritz, M. (2023). Not what you've signed up for: Compromising real-world LLM-integrated applications with indirect prompt injection. *Proceedings of the 16th ACM Workshop on Artificial Intelligence and Security (AISec '23)*, 79–90.
- Gümrük ve Ticaret Bakanlığı (2015). Tüketici Kredisi Sözleşmeleri Yönetmeliği. *Resmî Gazete* 29363, 22 May 2015 (the annual cost rate).
- Hahn, G. J., & Meeker, W. Q. (1991). *Statistical Intervals: A Guide for Practitioners*. Wiley.
- He, G., & Litterman, R. (1999). The intuition behind Black–Litterman model portfolios. Goldman Sachs Investment Management Research (SSRN 334304).
- Heath, C., & Soll, J. B. (1996). Mental budgeting and consumer decisions. *Journal of Consumer Research*, 23(1), 40–52.
- Hirschman, A. O. (1964). The paternity of an index. *American Economic Review*, 54(5), 761.
- Hobijn, B., & Lagakos, D. (2005). Inflation inequality in the United States. *Review of Income and Wealth*, 51(4), 581–606.
- Homma, T., & Saltelli, A. (1996). Importance measures in global sensitivity analysis of nonlinear models. *Reliability Engineering & System Safety*, 52(1), 1–17.
- Hyndman, R. J., & Athanasopoulos, G. (2021). *Forecasting: Principles and Practice* (3rd ed.). OTexts. https://otexts.com/fpp3/
- IFRS Foundation. IAS 7 *Statement of Cash Flows* (classification into operating, investing and financing activities; §28, the effect of exchange rate changes on cash).
- Iglewicz, B., & Hoaglin, D. C. (1993). *How to Detect and Handle Outliers*. ASQC Basic References in Quality Control: Statistical Techniques, vol. 16. ASQC Quality Press.
- IMF, ILO, Eurostat, UNECE, OECD, & World Bank (2020). *Consumer Price Index Manual: Concepts and Methods*. International Monetary Fund.
- Ishigami, T., & Homma, T. (1990). An importance quantification technique in uncertainty analysis for computer models. *Proceedings of the First International Symposium on Uncertainty Modeling and Analysis (ISUMA '90)*, 398–403. IEEE.
- Israelsen, C. L. (2005). A refinement to the Sharpe ratio and information ratio. *Journal of Asset Management*, 5(6), 423–427.
- Jaccard, P. (1912). The distribution of the flora in the alpine zone. *New Phytologist*, 11(2), 37–50.
- Jackson, C., Barth, A., Bortz, A., Shao, W., & Boneh, D. (2009). Protecting browsers from DNS rebinding attacks. *ACM Transactions on the Web*, 3(1), article 2.
- Jagannathan, R., & Ma, T. (2003). Risk reduction in large portfolios: Why imposing the wrong constraints helps. *Journal of Finance*, 58(4), 1651–1683.
- Jansen, M. J. W. (1999). Analysis of variance designs for model output. *Computer Physics Communications*, 117(1–2), 35–43.
- Jaravel, X. (2021). Inflation inequality: Measurement, causes, and policy implications. *Annual Review of Economics*, 13, 599–629.
- Jobson, J. D., & Korkie, B. M. (1981). Performance hypothesis testing with the Sharpe and Treynor measures. *Journal of Finance*, 36(4), 889–908.
- Joe, S., & Kuo, F. Y. (2008). Constructing Sobol sequences with better two-dimensional projections. *SIAM Journal on Scientific Computing*, 30(5), 2635–2654.
- Jorion, P. (1986). Bayes–Stein estimation for portfolio analysis. *Journal of Financial and Quantitative Analysis*, 21(3), 279–292.
- Jorion, P. (2007). *Value at Risk: The New Benchmark for Managing Financial Risk* (3rd ed.). McGraw-Hill.
- Juster, F. T., Lupton, J. P., Smith, J. P., & Stafford, F. (2006). The decline in household saving and the wealth effect. *Review of Economics and Statistics*, 88(1), 20–27.
- Kaplan, G., & Schulhofer-Wohl, S. (2017). Inflation at the household level. *Journal of Monetary Economics*, 91, 19–38.
- Kellison, S. G. (2009). *The Theory of Interest* (3rd ed.). McGraw-Hill/Irwin.
- Künsch, H. R. (1989). The jackknife and the bootstrap for general stationary observations. *Annals of Statistics*, 17(3), 1217–1241.
- Kupiec, P. H. (1995). Techniques for verifying the accuracy of risk measurement models. *Journal of Derivatives*, 3(2), 73–84.
- L'Ecuyer, P., & Lemieux, C. (2002). Recent advances in randomized quasi-Monte Carlo methods. In M. Dror, P. L'Ecuyer, & F. Szidarovszky (eds.), *Modeling Uncertainty: An Examination of Stochastic Theory, Methods, and Applications*, 419–474. Kluwer.
- Ledoit, O., & Wolf, M. (2004a). A well-conditioned estimator for large-dimensional covariance matrices. *Journal of Multivariate Analysis*, 88(2), 365–411.
- Ledoit, O., & Wolf, M. (2004b). Honey, I shrunk the sample covariance matrix. *Journal of Portfolio Management*, 30(4), 110–119.
- Ledoit, O., & Wolf, M. (2008). Robust performance hypothesis testing with the Sharpe ratio. *Journal of Empirical Finance*, 15(5), 850–859.
- Limpert, E., Stahel, W. A., & Abbt, M. (2001). Log-normal distributions across the sciences: Keys and clues. *BioScience*, 51(5), 341–352.
- López de Prado, M. (2016). Building diversified portfolios that outperform out of sample. *Journal of Portfolio Management*, 42(4), 59–69.
- Lytton, R. H., Garman, E. T., & Porter, N. M. (1991). How to use financial ratios when advising clients. *Financial Counseling and Planning*, 2, 3–23.
- Magdon-Ismail, M., & Atiya, A. F. (2004). Maximum drawdown. *Risk*, 17(10), 99–102.
- Maillard, S., Roncalli, T., & Teïletche, J. (2010). The properties of equally weighted risk contribution portfolios. *Journal of Portfolio Management*, 36(4), 60–70.
- Manning, C. D., Raghavan, P., & Schütze, H. (2008). *Introduction to Information Retrieval*, chapter 13: Text classification and naive Bayes. Cambridge University Press.
- Markowitz, H. (1952). Portfolio selection. *Journal of Finance*, 7(1), 77–91.
- Martin, R. A. (2021). PyPortfolioOpt: portfolio optimization in Python. *Journal of Open Source Software*, 6(61), 3066.
- McCallum, A., & Nigam, K. (1998). A comparison of event models for naive Bayes text classification. *AAAI-98 Workshop on Learning for Text Categorization*.
- Memmel, C. (2003). Performance hypothesis testing with the Sharpe ratio. *Finance Letters*, 1(1), 21–23.
- Merton, R. C. (1980). On estimating the expected return on the market: An exploratory investigation. *Journal of Financial Economics*, 8(4), 323–361.
- Michaud, R. O. (1989). The Markowitz optimization enigma: Is "optimized" optimal? *Financial Analysts Journal*, 45(1), 31–42.
- Michaud, R. O., & Michaud, R. O. (2008). *Efficient Asset Management: A Practical Guide to Stock Portfolio Optimization and Asset Allocation* (2nd ed.). Oxford University Press.
- Microsoft. XIRR function (the worked example). https://support.microsoft.com/en-us/office/xirr-function-de1242ec-6477-445b-b11b-a303ad9adc9d
- Model Context Protocol. Specification, revision 2026-07-28. https://modelcontextprotocol.io/specification/2026-07-28
- Newey, W. K., & West, K. D. (1987). A simple, positive semi-definite, heteroskedasticity and autocorrelation consistent covariance matrix. *Econometrica*, 55(3), 703–708.
- Nocedal, J., & Wright, S. J. (2006). *Numerical Optimization* (2nd ed.). Springer.
- OWASP. Cross-Site Request Forgery Prevention Cheat Sheet. https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html
- OWASP. Password Storage Cheat Sheet (scrypt parameters). https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
- Percival, C., & Josefsson, S. (2016). The scrypt Password-Based Key Derivation Function. RFC 7914. IETF.
- Politis, D. N., & Romano, J. P. (1992). A circular block-resampling procedure for stationary data. In R. LePage & L. Billard (eds.), *Exploring the Limits of Bootstrap*, 263–270. Wiley.
- Portfolio Performance. Time-weighted rate of return (TTWROR). https://help.portfolio-performance.info/en/concepts/performance/time-weighted
- Press, W. H., Teukolsky, S. A., Vetterling, W. T., & Flannery, B. P. (1992). *Numerical Recipes in C: The Art of Scientific Computing* (2nd ed.). Cambridge University Press.
- Rekhter, Y., Moskowitz, B., Karrenberg, D., de Groot, G. J., & Lear, E. (1996). Address Allocation for Private Internets. RFC 1918. IETF.
- Ribe, M. (1999). *Effects of subcomponents on chained price indices like the HICPs and the MUICP*. Statistics Sweden.
- Rogoff, K. (1996). The purchasing power parity puzzle. *Journal of Economic Literature*, 34(2), 647–668.
- Romano, Y., Patterson, E., & Candès, E. (2019). Conformalized quantile regression. *Advances in Neural Information Processing Systems*, 32.
- Rousseeuw, P. J., & Croux, C. (1993). Alternatives to the median absolute deviation. *Journal of the American Statistical Association*, 88(424), 1273–1283.
- Saltelli, A. (2002). Making best use of model evaluations to compute sensitivity indices. *Computer Physics Communications*, 145(2), 280–297.
- Saltelli, A., Annoni, P., Azzini, I., Campolongo, F., Ratto, M., & Tarantola, S. (2010). Variance based sensitivity analysis of model output. Design and estimator for the total sensitivity index. *Computer Physics Communications*, 181(2), 259–270.
- Saltelli, A., Ratto, M., Andres, T., Campolongo, F., Cariboni, J., Gatelli, D., Saisana, M., & Tarantola, S. (2008). *Global Sensitivity Analysis: The Primer*. Wiley.
- Schmidt, M. (2008). The Sankey diagram in energy and material flow management, Part I: History. *Journal of Industrial Ecology*, 12(1), 82–94.
- Selinger, P. *Tutorial on multiple currency accounting*. https://www.mathstat.dal.ca/~selinger/accounting/tutorial.html
- Sharpe, W. F. (1966). Mutual fund performance. *Journal of Business*, 39(1), 119–138.
- Sharpe, W. F. (1994). The Sharpe ratio. *Journal of Portfolio Management*, 21(1), 49–58.
- Sobol', I. M. (1993). Sensitivity estimates for nonlinear mathematical models. *Mathematical Modelling and Computational Experiments*, 1(4), 407–414.
- Sobol', I. M. (2001). Global sensitivity indices for nonlinear mathematical models and their Monte Carlo estimates. *Mathematics and Computers in Simulation*, 55(1–3), 271–280.
- Spärck Jones, K. (1972). A statistical interpretation of term specificity and its application in retrieval. *Journal of Documentation*, 28(1), 11–21.
- Spinu, F. (2013). An algorithm for computing risk parity weights. SSRN 2297383.
- Tasarruf Mevduatı Sigorta Fonu (TMSF). Decisions of the Fund Board on the insured amount of deposits and participation funds, for 2025 and 2026 (Resmî Gazete, December 2024 and December 2025).
- Tashman, L. J. (2000). Out-of-sample tests of forecasting accuracy: An analysis and review. *International Journal of Forecasting*, 16(4), 437–450.
- Tukey, J. W. (1953). The problem of multiple comparisons. Unpublished manuscript. Reprinted in H. I. Braun (ed.) (1994), *The Collected Works of John W. Tukey, Volume VIII: Multiple Comparisons, 1948–1983*. Chapman & Hall.
- Türkiye Cumhuriyet Merkez Bankası (TCMB). 1 Hafta Repo (the one-week repo auction rate, the policy rate since May 2010). https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Temel+Faaliyetler/Para+Politikasi/Merkez+Bankasi+Faiz+Oranlari/1+Hafta+Repo
- Türkiye İş Bankası. Yıllık maliyet oranının hesaplanması (a note with a worked example). https://www.isbank.com.tr/bankamizi-taniyin/Documents/hakkimizda/yillik-maliyet-orani-hesaplanmasi.pdf
- TurkStat (TÜİK). Announcements on the move of the CPI to base year 2025=100 (2025–2026).
- U.S. Department of the Treasury. 31 CFR Part 356, Appendix B (the reference CPI of inflation-indexed securities).
- United Nations, European Commission, IMF, OECD, & World Bank (2009). *System of National Accounts 2008*, chapter 12: Other changes in assets (the revaluation account; nominal, neutral and real holding gains).
- Virtanen, P., et al. (2020). SciPy 1.0: Fundamental algorithms for scientific computing in Python. *Nature Methods*, 17, 261–272.
- Vovk, V., Gammerman, A., & Shafer, G. (2005). *Algorithmic Learning in a Random World*. Springer.
- W3C. Content Security Policy Level 3. https://www.w3.org/TR/CSP3/
- W3C. Screen Wake Lock API. https://www.w3.org/TR/screen-wake-lock/
- WHATWG. Fetch Standard: append a request `Origin` header. https://fetch.spec.whatwg.org/#append-a-request-origin-header
- Willison, S. (2025). The lethal trifecta for AI agents: private data, untrusted content, and external communication. https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/
- Winkler, R. L. (1972). A decision-theoretic approach to interval estimation. *Journal of the American Statistical Association*, 67(337), 187–191.
- Zadrozny, B., & Elkan, C. (2001). Obtaining calibrated probability estimates from decision trees and naive Bayesian classifiers. *Proceedings of the 18th International Conference on Machine Learning*, 609–616.
