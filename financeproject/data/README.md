# Data shipped with the package

Public reference data only. Personal data never goes into this folder.

## cpi_tcmb_monthly.csv

Annual and monthly percentage changes of the Turkish consumer price index (CPI,
in Turkish TÜFE), 261 months from 2005-01 to 2026-09.

- **Source:** TurkStat (TÜİK) data as listed on the "Tüketici Fiyatları"
  (consumer prices) page of the Central Bank of the Republic of Türkiye (TCMB):
  https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Istatistikler/Enflasyon+Verileri/Tuketici+Fiyatlari
- **Retrieved:** 2026-10-09.
- **Columns:**
  - `month`: YYYY-MM
  - `annual_change_pct`: % change from the same month of the previous year
  - `monthly_change_pct`: % change from the previous month
- **Use:** the index levels are rebuilt by chaining the monthly changes and
  scaled so that the 2025 average is 100 (TurkStat's 2025=100 base). Details
  in [docs/METHOD.md](../../docs/METHOD.md).
- **When it is used:** only offline, or after `finance init` before the CPI
  has been updated. `finance price update` fetches newer data from TCMB or EVDS
  and replaces this copy.

## policy_rate_tcmb.csv

The policy rate of the Central Bank of the Republic of Türkiye (TCMB), 94 rows
from 2004-12-20 to 2026-10-23, one for every day the rate changed: the
overnight borrowing rate until 2010-05-19 (the policy rate of the time), the
one-week repo auction rate from 2010-05-20 on.

- **Source:** the "1 Hafta Repo" page of the TCMB, from 2010-05-20:
  https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Temel+Faaliyetler/Para+Politikasi/Merkez+Bankasi+Faiz+Oranlari/1+Hafta+Repo
  and before it the borrowing ("Borç Alma") column of its "Gecelik (O/N)"
  (overnight) page, a row kept only where the rate changed:
  https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Temel+Faaliyetler/Para+Politikasi/Merkez+Bankasi+Faiz+Oranlari/faiz-oranlari
- **Retrieved:** 2026-11-10 (one-week repo) and 2026-12-21 (overnight).
- **Columns:**
  - `from`: the day the rate took effect, YYYY-MM-DD
  - `rate_pct`: the rate from that day on, in per cent a year (simple)
- **Use:** what Turkish lira cash earns in the investment reports: the
  benchmark next to the returns, and the rate returns are measured above in
  the portfolio reports; in the scenarios, what deposits earn and how the
  rate moved in the past. Details in [docs/METHOD.md](../../docs/METHOD.md)
  §29 and §35.
- **When it is used:** always, as the base; `finance price update` adds the
  rate changes published since.

## market_monthly.csv

The lira price of a dollar and of a euro, and the dollar price of a troy
ounce of gold, at the end of every month: 263 rows from 2005-01 to 2026-11.

- **Source:** the exchange rates are the TCMB's indicative forex buying rates
  of the last bulletin of each month (the same bulletins as
  `prices/tcmb.py`): https://www.tcmb.gov.tr/kurlar/ (the archive, one XML
  file a day). Gold is the Frankfurter v2 blend of central banks' gold
  prices (`base=XAU&quotes=USD`) on the last day of each month that has one:
  https://api.frankfurter.dev/v2/rates
- **Retrieved:** 2026-12-21. The bulletins of 2004 are in the old lira, so
  the file starts in 2005.
- **Columns:**
  - `month`: YYYY-MM
  - `usd_try`, `eur_try`: lira per dollar and per euro, forex buying
  - `xau_usd`: dollars per troy ounce (31.1034768 g) of fine gold
- **Use:** the history of the markets that the scenarios draw from and the
  past crises they replay. Details in
  [docs/METHOD.md](../../docs/METHOD.md) §35.
- **When it is used:** always, as the base; for the months after it, the
  month-end prices that `finance price update` stores in the ledger.

## cpi_groups_monthly.csv

Monthly percentage changes of the Turkish CPI (2025=100) and of its thirteen
groups of spending (COICOP 2018), 262 months from 2005-02 to 2026-11.

- **Source:** TurkStat (TÜİK) data in table V.2.1 of the "V. Fiyatlar"
  (prices) workbook of the Ministry of Treasury and Finance, listed on its
  "Ekonomik Göstergeler" page (the December 2026 issue):
  https://www.hmb.gov.tr/portal/v2/pages?slug=ekonomik-gostergeler
- **Retrieved:** 2026-12-22.
- **Columns:**
  - `month`: YYYY-MM
  - `cpi`: the CPI as a whole
  - `01` … `13`: the groups: food and non-alcoholic beverages; alcoholic
    beverages and tobacco; clothing and footwear; housing, water,
    electricity, gas and other fuels; furnishings and household equipment;
    health; transport; information and communication; recreation, sport and
    culture; education; restaurants and accommodation; insurance and
    financial services; personal care and miscellaneous
- **Precision:** up to 2025 the changes are rounded here to six decimals,
  from 2026 they have the two decimals TurkStat publishes.
- **Use:** the index levels are rebuilt by chaining the changes and scaled so
  that the 2025 average is 100, as for the CPI. They price the household's
  own spending (personal inflation) and the budgets that follow their prices.
  Details in [docs/METHOD.md](../../docs/METHOD.md) §36 and §37.
- **When it is used:** always, as the base; `finance price update` stores
  the newer months of the ministry's workbook, which are then used instead.

## cpi_group_weights.csv

The weights of the CPI's thirteen groups in 2025 and in 2026, in per cent.

- **Source:** table V.1.1 of the same workbook.
- **Retrieved:** 2026-12-22.
- **Columns:**
  - `year`: the year the weights are for
  - `01` … `13`: the groups, as above; each row adds up to 100
- **Use:** the CPI's own shares next to the household's (METHOD §36): the CPI
  of a year is its groups weighed so, chained from the December before.
- **When it is used:** always; `finance price update` adds the weights of
  the years after 2026.
