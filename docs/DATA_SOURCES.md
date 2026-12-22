# Data sources

Which data come from where, why that source was chosen, and what to watch
out for. Prices and the CPI as of 2026-10-09, bank statements as of
2026-10-12, fund and share prices and card lists as of 2026-10-17, the policy
rate as of 2026-11-10, the month-end history of the markets as of 2026-12-21,
the CPI's groups as of 2026-12-22.

## In use

| Data | Source | Key | Frequency | Module |
|---|---|---|---|---|
| Exchange rates (USD, EUR, …) | TCMB indicative rates, XML | not needed | business days, ~15:30 | `prices/tcmb.py` |
| Exchange rates (a range) | TCMB EVDS3 `TP.DK.USD.A.YTL`, `TP.DK.EUR.A.YTL` | needed (free) | daily | `prices/evds.py` |
| Gold (XAU/USD) | Frankfurter v2, gold prices of central banks | not needed | daily | `prices/frankfurter.py` |
| CPI (index) | TCMB EVDS3 `TP.TUKFIY2025.GENEL` (2025=100) | needed (free) | monthly | `prices/evds.py` |
| CPI (changes) | TCMB "Tüketici Fiyatları" (consumer prices) page | not needed | monthly | `prices/tcmb_cpi.py` |
| CPI (copy) | The same table, shipped with the package | — | up to 2026-09 | `financeproject/data/` |
| Policy rate | TCMB "1 Hafta Repo" (one-week repo) page | not needed | when the rate changes | `prices/tcmb_rates.py` |
| Policy rate (copy) | The same table, and before May 2010 the overnight borrowing rate, shipped with the package | — | 2004-12-20 to 2026-10-23 | `financeproject/data/` |
| CPI by group (changes, weights) | Ministry of Treasury and Finance, the "V. Fiyatlar" (prices) workbook, tables V.2.1 and V.1.1 | not needed | monthly | `prices/hmb.py` |
| CPI by group (copy) | The same tables, shipped with the package | — | 2005-01 to 2026-11, weights of 2025 and 2026 | `financeproject/data/` |
| Markets, month-end (copy) | TCMB bulletins (USD, EUR) and Frankfurter (gold), the last day of each month, shipped with the package | — | 2005-01 to 2026-11 | `financeproject/data/` |
| Fund prices | TEFAS, the site's JSON API | not needed | business days | `prices/tefas.py` |
| Share prices (BIST) | Yahoo Finance chart API (unofficial) | not needed | trading days | `prices/yahoo.py` |

TCMB is the Central Bank of the Republic of Türkiye (CBRT); EVDS is its
electronic data delivery system. The CPI (TÜFE in Turkish) is published by
TurkStat (TÜİK).

`finance price update` asks each source on its own. One that does not answer, or
answers with an error, does not stop the others: what came from it before is
kept, a warning names it, and the next update gets the rest. The update fails
only when the one source asked for with `--only` does, or the exchange rates,
gold and the CPI all do.

### TCMB exchange rate bulletin

- **Addresses:**
  - Today: `https://www.tcmb.gov.tr/kurlar/today.xml`
  - A past day: `https://www.tcmb.gov.tr/kurlar/YYYYMM/DDMMYYYY.xml`
  - Weekends and holidays return 404. The program does not ask for weekends. A
    weekday without a bulletin is asked for again at the next updates; once it is
    a week old, and the days around it have bulletins, it is taken for a holiday
    and remembered as one.
- **Contents:** for each currency a `Unit` (100 for JPY) and four rates: forex
  buying and selling, banknote buying and selling. The program stores **forex
  buying / Unit**.
- **Date:** the bulletin's own date (`Tarih="08.10.2026"`). The rate announced
  at 15:30 that day counts as that day's closing value.
- **Speed:** the past needs one request per day. A year is about 250 requests
  and 1.5 minutes. With an EVDS key one request is enough.

### TCMB EVDS3

- **Address:** EVDS moved to `evds3.tcmb.gov.tr` in 2025. The API root is
  `https://evds3.tcmb.gov.tr/igmevdsms-dis/`. The old
  `evds2.tcmb.gov.tr/service/evds` address now redirects to the web interface.
- **Request:** `series=CODE1-CODE2&startDate=DD-MM-YYYY&endDate=DD-MM-YYYY&type=json`.
- **Key:** it must be sent **in the `key` HTTP header**. A request without it
  returns `403 Required request header 'key' is not present` (tried on
  2026-10-09).
- **Answer:** `{"totalCount": n, "items": [{"Tarih": "08-10-2026",
  "TP_DK_USD_A_YTL": "49.12670000"}, …]}`.
  - Dots in series codes become underscores.
  - Values come as text or `null` (holidays).
  - Monthly dates may look like `2026-09` or `2026-9`.
- **Archived series:**
  - `TP.FG.J0`: CPI 2003=100, ended 2026-01.
  - `TP.MK.KUL.YTL`: Grand Bazaar gold bullion, monthly average.
- **Getting a key:** sign up at evds3.tcmb.gov.tr; the key is on the profile
  page. Save it with `finance config evds-key KEY`.
- **When it does not answer,** or refuses the key, the exchange rates come from
  the bulletins above, and the CPI from the TCMB page below.
- **Not tried live yet:** the client has not been tried with a key; it follows
  the documentation, the error a request without a key returns, and real
  answers others have published.

### Frankfurter v2 (gold)

- **Address:** `https://api.frankfurter.dev/v2/rates?base=XAU&quotes=USD&from=…&to=…`.
- **License and cost:** no key needed; MIT-licensed open source, and it can be
  run on your own server with Docker.
- **Gold data:** about fourteen central banks publish a gold price, among them
  the central banks of Russia, Poland, Ukraine, Romania, Moldova, Azerbaijan and
  Armenia. Without `providers` the API returns the average of their latest
  values. Daily data since 1999.
- **Why the average:** banks publish at different times of the day, so a
  single bank can lag by a day or catch one moment of the day.
  - On calm days the banks differ by less than ±1 %.
  - On very volatile days the spread grows. On 2026-01-30, for example, single
    banks gave between 4,994 and 5,586 USD/oz; the average was 5,328.
  - The average is therefore steadier than any single bank.
- **Grams of gold:** the TRY price is the international parity: XAU/USD ÷
  31.1034768 × TCMB USD/TRY.
  - It is not the Grand Bazaar or a bank's price; the domestic premium and the
    bank spread are not included.
  - There is no conversion for jewelry gold or 22 carat yet.

### TEFAS (funds)

- **Address:** `POST https://www.tefas.gov.tr/api/funds/fonFiyatBilgiGetir`
  with the JSON body `{"fonKodu": "AFT", "dil": "TR", "periyod": 3}`. The site
  moved to this API in 2026; the older `/api/DB/BindHistoryInfo` endpoints now
  answer 404.
- **Look-back:** `periyod` is 1, 3, 6, 12, 36 or 60 months back from today, for
  one fund at a time. Nothing older than five years.
- **Answer:** `{"errorCode": null, "errorMessage": null, "resultList":
  [{"fonKodu": "AFT", "fonUnvan": "…", "tarih": "2026-05-04", "fiyat":
  1.234567, …}]}`. An unknown code returns an empty list.
- **Price:** TRY per share, with up to six decimals, for the day in `tarih`.
  Orders are executed at the price of a later day (the fund's rules), so a
  purchase booked on its order day is valued with that day's price.
- **Spacing:** requests are spaced 0.3 s apart; TEFAS has answered bursts with
  short-lived `429`s.
- **Codes:** a fund is the commodity `TEFAS.<code>` with the price source
  `tefas` (`finance commodity add TEFAS.AFT "…" --kind fund --price-source tefas`).

### Yahoo Finance (shares)

- **Address:** `GET https://query1.finance.yahoo.com/v8/finance/chart/THYAO.IS?period1=…&period2=…&interval=1d&events=split`.
  Free, no key, but not an official or documented service: it may change or
  refuse requests.
- **Answer:** the currency and the time zone offset (`meta`), the trading days
  (`timestamp`), the closes (`indicators.quote[0].close`) and the splits
  (`events.splits`, numerator and denominator).
- **Splits:** the closes are adjusted for every later split, so the program
  undoes the adjustment (METHOD §23); the request always runs to today, and
  from the first stored price, so that every split since then is reported.
  They are kept in the ledger's file (`stock_splits`), also for shares that
  were not held on the day: the portfolio reports follow a share's price
  through them (METHOD §30). On
  FROTO.IS, for example, the close of 2025-05-06 comes as 87.75 and is stored
  as 877.50, the price of that day, because of the 10-for-1 split of
  2025-05-07.
- **Dividends** are not fetched: they are booked as income when they are paid.
- **Codes:** a Borsa İstanbul share is `BIST.<ticker>` with the price source
  `yahoo`; its Yahoo symbol is `<ticker>.IS`. Another code is taken as a Yahoo
  symbol as it is, and its prices are stored in the currency Yahoo gives.

### TCMB CPI page

The annual and monthly changes of TurkStat's CPI, from 2005-01 to today, are
published as an HTML table. The program reads the table and chains the
monthly changes (see [METHOD.md](METHOD.md) §5.2). If the page layout changes,
the program stops with a clear error.

### TCMB policy rate page

- **Address:** `https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Temel+Faaliyetler/Para+Politikasi/Merkez+Bankasi+Faiz+Oranlari/1+Hafta+Repo`,
  an HTML page, no key.
- **Contents:** one table, a row for every day the one-week repo auction rate
  changed since 2010-05-20: `Tarih | Borç Alma | Borç Verme` (date, borrowing,
  lending), `DD.MM.YYYY`, the rate in per cent a year with a decimal point.
  Only the lending column is filled; that is the rate stored (series
  `POLICY_RATE`, each rate from its day on).
- **Use:** what lira cash earns in the investment reports (METHOD §29) and
  in the scenarios (§35). A copy of the table ships with the package, so the
  reports work before the first update and offline; an update adds the
  changes since.
- **Before May 2010** the policy rate was the overnight borrowing rate. Its
  page ("Gecelik (O/N)", `…/Merkez+Bankasi+Faiz+Oranlari/faiz-oranlari`) has
  the columns `Tarih | Borç Alma | Borç Verme` with dates `DD.MM.YY`; the
  copy keeps the borrowing column from 2004-12-20 to 2010-05-19, a row where
  it changed. The program does not fetch this page: the past does not change.
- **If the page changes** so that no row can be read, the update says so and
  the copy is used.

### Ministry of Treasury and Finance price workbook

- **Address:** `https://www.hmb.gov.tr/portal/v2/pages?slug=ekonomik-gostergeler`,
  the WordPress API of the ministry's "Ekonomik Göstergeler" (economic
  indicators) page, JSON, no key. Its `content.rendered` lists the monthly
  issues; the row "V. Fiyatlar" links a PDF and an Excel workbook whose file
  name changes every month (`…/uploads/YYYY/MM/fiyatlar-<hash>.xls`), so the
  program finds the link on the page first.
- **Contents:** an old-format Excel file (.xls), which python-calamine reads.
  Table V.2.1 holds the monthly % changes of TurkStat's CPI (2025=100) and of
  its thirteen groups (COICOP 2018) from 2005-02 on, a row a month labelled
  `2005-1` in a year's first month and `2` … `12` after it; the columns are
  headed `TÜFE, Gıda, Tütün, Giyim, Konut, Ev Eşyası, Sağlık, Ulaştırma,
  Bilgi ve İletişim, Eğlence, Eğitim, Lokanta, Sigorta ve Fin. Hiz., Çeşitli`.
  Up to 2025 the changes have full precision, from 2026 two decimals. Table
  V.1.1 holds the groups' weights of this year and the last, in per cent.
- **Check:** within a year, TurkStat's CPI is its groups chained with the
  year's weights from the December before (METHOD §36.1). The program rebuilds
  the CPI so before it stores anything: in the copy shipped the rebuilt CPI
  is the CPI to 0.00001 points in 2025 and to 0.016 points in 2026, where the
  rounding of the published changes shows. An update whose groups miss it by
  more than 0.1 points (a column moved) is not stored, and the update says so.
- **Use:** the personal inflation of the household (METHOD §36) and budgets
  that follow their prices (§37). A copy of both tables ships with the
  package; an update stores the newer months and weights (series
  `CPI_GROUP:01` … `CPI_GROUP:13`, `CPI_GROUP:cpi` and `CPI_WEIGHT:01` …).
- **If the page or the workbook changes** so that the link or a table cannot
  be read, the update says so and the copy is used.

### Month-end history of the markets

The scenarios (METHOD §35) draw from what prices, the dollar, the euro, gold
and the policy rate did month by month since 2005. A copy ships with the
package (`market_monthly.csv`): the forex buying rates of the last TCMB
bulletin of each month, and the Frankfurter gold price of the last day of each
month that has one. It was built from the same sources the program updates
from, asked for once: the bulletins one a day, gold in five-year requests with
a pause between them (Frankfurter answers 429, too many requests, to quick
yearly ones). After the copy's last month the ledger's own month-end prices
extend it, when one was stored within five days of the month's end.

## Bank statements

### Ziraat Bankası account statements

Internet banking offers the account movements ("Hesap Hareketleri") of a
period as Excel (.xlsx) or HTML. Both hold the same table. The template
follows the layout of the bank's downloads and is tested on made-up
statements with the same layout (`tests/fixtures/make_ziraat_samples.py`).

| | Excel (.xlsx) | HTML |
|---|---|---|
| Columns | Tarih, Fiş No, Açıklama, İşlem Tutarı, Bakiye | Tarih, Fiş No, Açıklama, Tutar, Bakiye |
| Order | newest first | newest first |
| Dates | text, `DD.MM.YYYY` | text, `DD.MM.YYYY` |
| Amounts | numbers (`-389.9`) | Turkish text (`-1.234,56`) |
| Period | "`01.09.2026 - 30.09.2026` tarihleri arasındaki…" | `Dönem : 01.09.2026-30.09.2026` |
| Currency | last word of the account number line (`TL`) | `Döviz Cinsi : TRY` |
| Totals | `Borç:-30.413,68` and `Alacak:53.000` in one cell each | `Borç:` and `Alacak:` with the amount in the amount column |
| Other | logo, account holder, IBAN, legal footer | account holder, branch, address, IBAN; a bot-protection script before the page |

- **Receipt number (Fiş No):** the bank's number for each line. It makes the
  import key independent of the description, so the Excel and HTML downloads
  of the same period give the same keys.
- **Descriptions** tell the kind of most lines (the made-up statements in
  the tests have one of each):

  | Kind | Description | Payee |
  |---|---|---|
  | card | `POS ALIŞVERİŞ KART NO: … İŞYERİ: <merchant> MUTABAKAT: <number>` (online: `SANAL POS ALIŞVERİŞ …`) | the merchant |
  | transfer | `<name> Ziraat Mobil Havale`; lines with the word `FAST` | the name (mobile transfers) |
  | fee | `MESAJ ÜCRETİ TUTARI`, `KOMİSYON TUTARI`, and `BSMV TUTARI` for the tax on them | Ziraat Bankası |
  | cash | starts with `ATM` | ATM |
  | bill | `<company>/ Abone no: … / Fatura no: …` | the company |
  | loan | `<loan number> hesap <n>. taksit ödeme tutarı` | Loan \<number\> |

  Other lines are imported with their description as it is. A loan line whose
  number belongs to a loan defined in the ledger is split into principal,
  interest and taxes (METHOD §17).
- **The Excel file** is written by a generator that leaves out the cell
  references and puts an empty `<fill/>` into the style sheet. openpyxl refuses
  the file; python-calamine (a reader written in Rust, also used by pandas)
  opens it, and the cells are placed in order.
- **Personal data** in the header (name, address, IBAN, account number) is not
  read; only the table, the period, the currency and the totals are.

### Ziraat Bankası card lists

Internet banking shows a credit card's transactions ("Kart Hareketleri") as a
web page that can be saved as PDF. The PDF is one tall drawing; every page
shows a slice of it, so the same text is on every page. The template is tested
on a made-up PDF built the same way (`tests/fixtures/make_ziraat_card_sample.py`).

| | |
|---|---|
| Block of a transaction | amount and `TL` at the right; the description below it; the day and short month (`17 Eki`) and the year at the left |
| Order | newest first |
| Amounts | `1.234,56`; spending without a sign, payments and refunds with `+` |
| Installments | the month's installment; the purchase day before the description (`15/07 …`); a note `(9.450,00 TL İşlemin 1/3 Taksidi)` |
| Other | the holder's name above the list, buttons (`TAKSİTLENDİR`, `ERTELE`) beside some lines, the bank's address below |
| Not there | balances, totals, the period, the card number |

| Kind | Description | Payee |
|---|---|---|
| card | the shop, then the place (province, sometimes a plate-code abbreviation before it) | the shop |
| installment | `<dd/mm> <shop> <place>` with the note | the shop |
| bill | `<subscriber number> [<company>] FATURA ÖDEME` | the company |
| payment | `Ödeme - Teşekkür Ederiz -` | — |
| refund | any other line with `+` | the shop |

- Lines in another currency than TL are refused for now.
- The list carries no balances or totals, so its lines cannot be checked
  against them; re-importing an overlapping list adds nothing twice (the
  import key is the date, amount and description).
- **Personal data:** only the transaction blocks are read; the holder's name
  is not stored.

## Tried and not chosen for now

| Source | For | Why not for now |
|---|---|---|
| Yahoo Finance (`GC=F`, `TRY=X`) | gold, rates | Unofficial, and for gold it gives the futures price. Used since 03 for BIST shares only (its chart API answered well in October 2026). |
| TEFAS's old endpoints (`/api/DB/BindHistoryInfo`) | fund prices | Retired in 2026: `404 Method not found or disabled`. The site's own pages also reject automated requests. |
| pdftotext (Poppler) | reading PDFs | A separate program to install on each system; pypdf is pure Python and gives the positions the template needs. |
| Stooq (`xauusd`) | gold | The CSV download now asks for a JavaScript check. |
| LBMA (`prices.lbma.org.uk`) | gold | Cloudflare 403. The prices are licensed by ICE. |
| EVDS `TP.MK.KUL.YTL` | grams of gold | Archived, monthly average. |
| Frankfurter's TCMB provider | past rates in one request | It gives the middle rate, not forex buying, and shifts dates by one day from the bulletin date. Could be an option for a fast first load. |
| `borsapy`, `borsa-mcp`, `tefas-crawler` | BIST, TEFAS, gold, currencies | Broad, but they use unofficial endpoints and are for personal and educational use. `tefas-crawler` showed where TEFAS's new API is; the program calls it directly. |
| `evdspy` | EVDS | A heavy package. A thin client does the same (`prices/evds.py`). |
| openpyxl | reading bank Excel files | Refuses Ziraat Bankası's export (an empty fill in its style sheet); python-calamine reads it. |
| TurkStat data portal (`veriportali.tuik.gov.tr`) | the CPI's groups | The page is built by JavaScript, and its SDMX service (`nsiws.tuik.gov.tr`) answers 401 without a login. The ministry's workbook has the same TurkStat series. |
| EVDS, the CPI's groups | the CPI's groups | Needs a key, and the series codes of the 2025=100 groups were not checked. |
| Presidency of Strategy and Budget, "Temel Ekonomik Göstergeler" | the CPI's groups | Its tables are images. |
| Open banking (ÖHVPS, HBHS) | bank transactions | Access is only for service providers licensed by TCMB; individuals get no API keys. That is why statements are imported. |

## Sources for later versions

- **05, interest rates:** the policy rate and deposit rates from EVDS, as the
  risk-free rate for the portfolio models and for comparing returns.
- **Dividends:** Yahoo's dividend events could suggest the income to book.
- **The CPI's groups from EVDS:** with a key, EVDS could give the same groups
  and replace the ministry's workbook, which needs no key but may change its
  layout.
