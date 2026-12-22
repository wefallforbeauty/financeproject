"""The CPI's thirteen groups: the copy shipped with the package, the ministry's workbook, and the index of a basket."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from importlib import resources
from xml.sax.saxutils import escape

import httpx
import pytest

from financeproject.core import coicop
from financeproject.core.dates import add_months
from financeproject.errors import SourceError
from financeproject.prices import hmb, update
from financeproject.prices.http import make_client
from financeproject.prices.store import (
    CPI_GROUP,
    bundled_group_prices,
    index_sources,
    load_group_prices,
    load_index,
)

HEADS = ["", "TÜFE", "Gıda", "Tütün", "Giyim", "Konut", "Ev Eşyası", "Sağlık", "Ulaştırma", "Bilgi ve İletişim",
         "Eğlence", "Eğitim", "Lokanta", "Sigorta ve Fin. Hiz.", "Çeşitli"]
WEIGHT_ROWS = ["Genel", "Gıda ve Alkolsüz İçecekler", "Alkollü İçecekler ve Tütün", "Giyim ve Ayakkabı", "Konut",
               "Ev Eşyası", "Sağlık", "Ulaştırma", "Bilgi ve İletişim", "Eğlence ve Kültür", "Eğitim",
               "Lokanta ve Oteller", "Sigorta ve Finansal hizmetler", "Çeşitli Mal ve Hizmetler"]


def bundled_rows(name: str) -> list[dict[str, str]]:
    text = resources.files("financeproject.data").joinpath(name).read_text(encoding="utf-8")
    return list(csv.DictReader(text.splitlines()))


def _cell(value) -> str:
    if isinstance(value, int | float):
        return f'<c t="n"><v>{value}</v></c>'
    if value == "":
        return "<c/>"
    return f'<c t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'


def workbook(sheets: dict[str, list[list]]) -> bytes:
    """A small .xlsx with the given sheets (inline strings, no styles)."""
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    names = list(sheets)
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for i in range(len(names))
            )
            + "</Types>"
        ),
        "_rels/.rels": (
            f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{pkg}">'
            f'<Relationship Id="R1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{main}" xmlns:r="{rel}"><sheets>'
            + "".join(f'<sheet name="{escape(n)}" sheetId="{i + 1}" r:id="S{i + 1}"/>' for i, n in enumerate(names))
            + "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{pkg}">'
            + "".join(
                f'<Relationship Id="S{i + 1}" Type="{rel}/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                for i in range(len(names))
            )
            + "</Relationships>"
        ),
    }
    for i, name in enumerate(names):
        rows = "".join("<row>" + "".join(_cell(v) for v in r) + "</row>" for r in sheets[name])
        parts[f"xl/worksheets/sheet{i + 1}.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{main}"><sheetData>{rows}</sheetData></worksheet>'
        )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text.encode("utf-8"))
    return out.getvalue()


def sample_workbook(first: str = "2024-01", swap: bool = False) -> bytes:
    """Tables V.2.1 and V.1.1 laid out as the ministry's workbook, with the months from ``first`` of the copy shipped
    with the package; ``swap`` exchanges the columns of food and housing."""
    changes = [r for r in bundled_rows("cpi_groups_monthly.csv") if r["month"] >= first]
    keys = ["cpi", *coicop.CODES]
    if swap:
        keys[1], keys[4] = keys[4], keys[1]
    table = [["TABLO V.2.1. ANA HARCAMA GRUPLARINA GÖRE TÜFE"], ["TABLE V.2.1."], [""], [""], HEADS,
             ["", "CPI", "Food", "Tobacco"], ["2002-1"], ["2.0"]]
    for r in changes:
        year, month = int(r["month"][:4]), int(r["month"][5:])
        table.append([f"{year}-{month}" if month == 1 else float(month), *(float(r[k]) for k in keys)])
    table += [[""], ["Kaynak: TÜİK"], ["(*) 2026 yılı itibarıyla 2025=100 bazlı yeni seri"], ["Source: TURKSTAT"]]
    weights = {int(r["year"]): r for r in bundled_rows("cpi_group_weights.csv")}
    head = [["TABLO V.1.1."], ["TABLE V.1.1."], ["(Yüzde Değişim)"], ["(Percentage Change)"],
            ["KASIM", "Ağırlık", "", "Aylık", "", "Yıl Sonuna Göre"], ["", "Weight", "", "Monthly"],
            ["", 2025.0, 2026.0, 2025.0, 2026.0], ["Genel", 100.0, 100.0, 1.12, 1.11]]
    for name, code in zip(WEIGHT_ROWS[1:], coicop.CODES, strict=True):
        head.append([name, float(weights[2025][code]), float(weights[2026][code]), 0.5, 0.4])
    head += [[""], ["Kaynak: TÜİK"]]
    return workbook({"KAPAK-COVER": [["T.C."]], "V.1.1.": head, "V.2.1": table})


LINK = "https://ms.hmb.gov.tr/uploads/2026/12/fiyatlar-0000000000000000.xls"


def sample_page(link: str = LINK, title: str = "V. Fiyatlar") -> list[dict]:
    rows = (
        '<li class="row"><span><a href="https://ms.hmb.gov.tr/uploads/2026/12/IV-KAMU.pdf" class="statistic-link">'
        'IV. Kamu Finansmanı</a></span><span>15/12/2026 11:00</span><span><a href="https://ms.hmb.gov.tr/uploads/'
        '2026/12/kamu-1.xls" class="statistic-file"></a></span></li>'
        f'<li class="row"><span><a href="https://ms.hmb.gov.tr/uploads/2026/12/V-FIYATLAR.pdf" class="statistic-link">'
        f'{title}</a></span><span class="col-12">16/12/2026 11:00</span><span><a href="https://ms.hmb.gov.tr/'
        f'uploads/2026/12/V-FIYATLAR.pdf" class="statistic-file"></a><a href="{link}" class="statistic-file"></a>'
        "</span></li>"
    )
    return [{"id": 1, "slug": "ekonomik-gostergeler", "content": {"rendered": f"<ul>{rows}</ul>"}}]


def ministry(page=None, content: bytes | None = None, seen: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        if request.url.path == "/portal/v2/pages":
            return httpx.Response(200, json=sample_page() if page is None else page)
        if request.url.host == "ms.hmb.gov.tr":
            return httpx.Response(200, content=sample_workbook() if content is None else content)
        return httpx.Response(404)

    return make_client(transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------- the copy shipped with the package


def test_the_copy_shipped_rebuilds_the_cpi():
    prices = bundled_group_prices()
    assert prices.source == "bundled" and set(prices.levels) == {"cpi", *coicop.CODES}
    assert prices.first == date(2005, 1, 1) and prices.last == date(2026, 11, 1)
    for key, levels in prices.levels.items():
        assert len(levels) == 263, key
        assert sum(v for m, v in levels.items() if m.year == 2025) / 12 == pytest.approx(100.0)
    assert set(prices.weights) == {2025, 2026}
    assert all(sum(w.values()) == pytest.approx(1.0) for w in prices.weights.values())
    assert prices.weights[2026]["01"] == pytest.approx(0.244444)
    # TÜİK's CPI is its groups chained with the year's weights: to the digit in 2025, to the rounding of the
    # published changes (two decimals) in 2026
    assert prices.rebuild_gap() < 0.02
    only_2025 = coicop.GroupPrices(prices.levels, {2025: prices.weights[2025]}, "bundled")
    assert only_2025.rebuild_gap() < 1e-4
    # the CPI of the table is the CPI the rest of the program uses
    tcmb = {r["month"]: float(r["monthly_change_pct"]) for r in bundled_rows("cpi_tcmb_monthly.csv")}
    groups = {r["month"]: float(r["cpi"]) for r in bundled_rows("cpi_groups_monthly.csv")}
    common = set(tcmb) & set(groups)
    assert len(common) == 260 and max(abs(tcmb[m] - groups[m]) for m in common) < 0.006


def test_a_chained_index_and_its_contributions():
    prices = bundled_group_prices()
    levels, weights = prices.levels, prices.weights
    index = coicop.chained(levels, weights, date(2024, 12, 1), date(2026, 11, 1))
    assert len(index) == 24 and index[date(2024, 12, 1)] == 100.0
    for m, v in index.items():
        published = levels["cpi"][m] / levels["cpi"][date(2024, 12, 1)] * 100
        assert v == pytest.approx(published, abs=0.03), m
    # the contributions of the groups add up to the change over twelve months, across the December link too
    for month in (date(2025, 12, 1), date(2026, 1, 1), date(2026, 6, 1), date(2026, 11, 1)):
        parts = coicop.contributions(levels, weights, month)
        assert sum(parts.values()) == pytest.approx(coicop.annual_change(index, month), abs=1e-12)
    parts = coicop.contributions(levels, weights, date(2026, 11, 1))
    published = coicop.annual_change(levels["cpi"], date(2026, 11, 1))
    assert sum(parts.values()) == pytest.approx(published, abs=3e-4)
    assert max(parts, key=parts.get) in ("01", "04", "07", "11")
    # a basket of food alone moves with food; one that moves with the CPI with the CPI
    food = coicop.chained(levels, {2025: {"01": 1.0}, 2026: {"01": 1.0}}, date(2024, 12, 1), date(2026, 11, 1))
    assert coicop.annual_change(food, date(2026, 11, 1)) == pytest.approx(coicop.annual_change(levels["01"], date(2026, 11, 1)))
    whole = coicop.chained(levels, {2025: {"cpi": 1.0}, 2026: {"cpi": 1.0}}, date(2024, 12, 1), date(2026, 11, 1))
    assert coicop.annual_change(whole, date(2026, 11, 1)) == pytest.approx(published)
    # a year without weights ends the index
    assert max(coicop.chained(levels, {2025: weights[2025]}, date(2024, 12, 1), date(2026, 11, 1))) == date(2025, 12, 1)
    with pytest.raises(ValueError):
        coicop.chained(levels, weights, date(2025, 1, 1), date(2025, 6, 1))


def test_price_updated_shares():
    levels = {"a": {date(2025, m, 1): 100.0 + 10 * m for m in range(1, 13)}, "b": {date(2025, m, 1): 100.0 for m in range(1, 13)}}
    months = [date(2025, m, 1) for m in range(1, 13)]
    # the same spending on both: a's prices at the link are above their average over the months, so its weight grows
    w = coicop.price_updated({"a": 0.5, "b": 0.5}, levels, months, date(2025, 12, 1))
    mean_a = sum(levels["a"].values()) / 12
    assert w["a"] / w["b"] == pytest.approx(levels["a"][date(2025, 12, 1)] / mean_a) and sum(w.values()) == pytest.approx(1)
    assert coicop.price_updated({"a": 0.5, "c": 0.5}, levels, months, date(2025, 12, 1)) == {"a": 1.0}  # c has no index


def test_levels_from_changes():
    changes = {date(2025, 2, 1): 10.0, date(2025, 3, 1): -10.0}
    assert coicop.levels_from_changes(changes) == pytest.approx({date(2025, 1, 1): 100.0, date(2025, 2, 1): 110.0, date(2025, 3, 1): 99.0})
    with pytest.raises(ValueError, match="Gap"):
        coicop.levels_from_changes({date(2025, 2, 1): 1.0, date(2025, 4, 1): 1.0})


# --------------------------------------------------------------------------- the groups of categories


@pytest.mark.parametrize(
    ("path", "group"),
    [
        ("Expenses:Food:Groceries", "01"),
        ("Expenses:Food:Restaurants", "11"),
        ("Expenses:Rent", "04"),
        ("Expenses:Bills:Electricity", "04"),
        ("Expenses:Bills:Natural Gas", "04"),
        ("Expenses:Bills:Phone", "08"),
        ("Expenses:Bills:Internet", "08"),
        ("Expenses:Subscriptions", "09"),
        ("Expenses:Transport", "07"),
        ("Expenses:Transport:Gas station", "07"),
        ("Expenses:Clothing", "03"),
        ("Expenses:Health", "06"),
        ("Expenses:Home", "05"),
        ("Expenses:Electronics", "08"),
        ("Expenses:Interest and Fees", "none"),
        ("Expenses:Uncategorized", "cpi"),
        ("Giderler:Gıda:Market", "01"),
        ("Giderler:Ulaşım:Akaryakıt", "07"),
        ("Giderler:Faturalar:Doğalgaz", "04"),
        ("Giderler:Kira", "04"),
        ("Giderler:Eğitim", "10"),
        ("Giderler:Sigara", "02"),
        ("Giderler:Vergiler", "none"),
        ("Giderler:Bağış", "none"),
        ("Expenses:Gifts", "cpi"),
        ("Expenses:Kids:School", "10"),
        ("Expenses:Car:Insurance", "12"),
        ("Expenses:Hairdresser", "13"),
        ("Expenses:Holiday:Hotel", "11"),
    ],
)
def test_guessing_the_group_of_a_category(path, group):
    assert coicop.guess(path) == group


def test_chosen_groups_and_typed_choices():
    chosen = {"Expenses:Food": "11", "Expenses:Food:Groceries": "01"}
    assert coicop.group_of("Expenses:Food:Restaurants", chosen) == ("11", True)  # from the category above it
    assert coicop.group_of("Expenses:Food:Groceries:Bulk", chosen) == ("01", True)
    assert coicop.group_of("Expenses:Rent", chosen) == ("04", False)
    assert [coicop.parse_choice(t) for t in ("04", "4", " 13 ", "health", "Ulaştırma", "CPI", "none")] == [
        "04", "04", "13", "06", "07", "cpi", "none",
    ]
    # the short names of the command line can be typed too
    assert [coicop.parse_choice(coicop.SHORT_NAMES[code]) for code in coicop.CODES] == list(coicop.CODES)
    for text in ("14", "0", "e", "x"):
        with pytest.raises(ValueError, match="Unknown group"):
            coicop.parse_choice(text)
    assert set(coicop.CHOICES) == {*coicop.CODES, "cpi", "none"} and len(coicop.CHOICE_NAMES) == 15


# --------------------------------------------------------------------------- the ministry's workbook


def test_reading_the_ministrys_workbook():
    tables = hmb.parse_workbook(sample_workbook())
    assert set(tables.changes) == {"cpi", *coicop.CODES} and set(tables.weights) == {2025, 2026}
    months = sorted(tables.changes["cpi"])
    assert months[0] == date(2024, 1, 1) and months[-1] == date(2026, 11, 1) and len(months) == 35
    assert tables.changes["10"][date(2026, 11, 1)] == 0.01 and tables.weights[2026]["01"] == pytest.approx(24.4444)
    assert hmb.workbook_link(sample_page()) == (LINK, "16/12/2026 11:00")
    with pytest.raises(SourceError, match="No price workbook"):
        hmb.workbook_link(sample_page(title="V. Dış Ticaret"))
    with pytest.raises(SourceError, match="did not answer"):
        hmb.workbook_link({"message": "no"})
    with pytest.raises(SourceError, match="cannot be read"):
        hmb.parse_workbook(b"not a workbook")
    with pytest.raises(SourceError, match="no table V.2.1"):
        hmb.parse_workbook(workbook({"V.1.1.": [["x"]]}))


def test_updating_the_groups(session):
    seen: list[str] = []
    assert load_group_prices(session).source == "bundled"
    with ministry(seen=seen) as client:
        report = update.update_groups(session, client)
    assert report.warnings == [] and seen[0].startswith("https://www.hmb.gov.tr/portal/v2/pages?slug=ekonomik-gostergeler")
    assert seen[1] == LINK
    assert report.messages == ["CPI groups (Ministry of Treasury and Finance): 2023-12 – 2026-11, weights of 2025, 2026"]
    assert report.added == 14 * 36 + 26 and index_sources(session, CPI_GROUP + "07") == {"hmb": 36}
    prices = load_group_prices(session)
    bundled = bundled_group_prices()
    assert prices.source == "hmb" and prices.last == date(2026, 11, 1) and prices.first == date(2023, 12, 1)
    for key in prices.levels:
        for m, v in prices.levels[key].items():
            assert v == pytest.approx(bundled.levels[key][m], abs=1e-4)  # chained from 2024 on, rebased to 2025 alike
    with ministry() as client:
        assert update.update_groups(session, client).added == 0


def test_a_workbook_that_does_not_add_up_is_not_stored(session):
    with ministry(content=sample_workbook(swap=True)) as client:
        report = update.update_groups(session, client)
    assert "do not add up to the CPI" in report.warnings[0] and report.added == 0
    assert load_index(session, CPI_GROUP + "01") == {} and load_group_prices(session).source == "bundled"
    with ministry(page=sample_page(title="V. Başka")) as client:
        report = update.update_groups(session, client)
    assert report.warnings == [
        "Could not get the CPI groups (No price workbook on the ministry's page (the page layout may have changed).); "
        "the copy shipped with the program is used."
    ]
    down = make_client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    with down as client:
        assert "returned 503" in update.update_groups(session, client).warnings[0]


def test_a_stored_copy_older_than_the_shipped_one_is_not_used(session):
    with ministry(content=sample_workbook()) as client:
        update.update_groups(session, client)
    old = add_months(date(2026, 11, 1), 0)
    from financeproject.ledger.models import IndexValue

    session.query(IndexValue).filter(IndexValue.series.like(CPI_GROUP + "%"), IndexValue.period == old).delete(
        synchronize_session=False
    )
    assert load_group_prices(session).source == "bundled"
    assert "groups" in update.SOURCES
