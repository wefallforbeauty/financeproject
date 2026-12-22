"""The CPI by its thirteen groups of spending, from the Ministry of Treasury and Finance (no key needed).

The ministry's "Ekonomik Göstergeler" (economic indicators) page lists a workbook of prices, "V. Fiyatlar", renewed
every month: its table V.2.1 holds the monthly % changes of TurkStat's CPI (2025=100) and of its thirteen groups
(COICOP 2018, recomputed back to 2005), table V.1.1 the groups' weights of this year and the last. The page is read
through the site's WordPress API, which answers in JSON; the workbook's file name changes every month:
https://www.hmb.gov.tr/ekonomik-gostergeler
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date

import httpx

from financeproject.core import coicop
from financeproject.core.text import fold
from financeproject.errors import SourceError

PAGE = "https://www.hmb.gov.tr/portal/v2/pages"
SLUG = "ekonomik-gostergeler"
CHANGES_SHEET = "V.2.1"
WEIGHTS_SHEET = "V.1.1."
ROW_TITLE = "fiyatlar"
"""The folded text of the page's row that links the workbook ("V. Fiyatlar")."""

# the first words of the columns of table V.2.1 and of the rows of table V.1.1, folded
_HEADS = (
    ("tufe", coicop.CPI), ("genel", coicop.CPI), ("gida", "01"), ("tutun", "02"), ("alkollu", "02"), ("giyim", "03"),
    ("konut", "04"), ("ev esya", "05"), ("saglik", "06"), ("ulastirma", "07"), ("bilgi", "08"), ("eglence", "09"),
    ("egitim", "10"), ("lokanta", "11"), ("sigorta", "12"), ("cesitli", "13"),
)
_MONTH = re.compile(r"(\d{4})-(\d{1,2})")


@dataclass(frozen=True)
class GroupTables:
    changes: dict[str, dict[date, float]]
    """``cpi`` and the groups' codes → month → % change from the month before."""
    weights: dict[int, dict[str, float]]
    """Year → group → weight in per cent (adding up to 100)."""
    link: str = ""
    published: str = ""
    """As the page writes it: ``DD/MM/YYYY HH:MM``."""


def _head(text: str) -> str | None:
    t = fold(text)
    for start, code in _HEADS:
        if t.startswith(start):
            return code
    return None


def workbook_link(pages: object) -> tuple[str, str]:
    """The link of the "V. Fiyatlar" workbook on the page (the API's answer), and the day it was published."""
    try:
        html = pages[0]["content"]["rendered"]  # type: ignore[index]
    except (TypeError, KeyError, IndexError) as exc:
        raise SourceError("The ministry's page did not answer as expected.") from exc
    for row in re.split(r"<li\b", html):
        texts = [fold(re.sub(r"<[^>]+>", "", t)) for t in re.findall(r"<a\b[^>]*>(.*?)</a>", row, re.S)]
        if not any(t.endswith(ROW_TITLE) and "fiyat" in t for t in texts):
            continue
        link = re.search(r'href="([^"]+\.xlsx?)"', row)
        if link:
            when = re.search(r"\d{2}/\d{2}/\d{4}(?: \d{2}:\d{2})?", row)
            return link.group(1), when.group(0) if when else ""
    raise SourceError("No price workbook on the ministry's page (the page layout may have changed).")


def _sheet(workbook, name: str) -> list[list]:
    wanted = re.sub(r"[^a-z0-9]", "", name.lower())
    for sheet in workbook.sheet_names:
        if re.sub(r"[^a-z0-9]", "", sheet.lower()) == wanted:
            return workbook.get_sheet_by_name(sheet).to_python()
    raise SourceError(f"The price workbook has no table {name} (the layout may have changed).")


def _number(cell) -> float | None:
    if isinstance(cell, int | float) and not isinstance(cell, bool):
        return float(cell)
    text = str(cell).strip().replace(",", ".")
    try:
        return float(text) if text else None
    except ValueError:
        return None


def parse_changes(rows: list[list]) -> dict[str, dict[date, float]]:
    """Table V.2.1: a row of column heads (``TÜFE``, ``Gıda`` …), then a row a month, labelled ``2005-1`` in a
    year's first month and ``2`` … ``12`` after it."""
    columns: dict[int, str] = {}
    start = 0
    for i, row in enumerate(rows):
        found = {j: _head(str(c)) for j, c in enumerate(row) if str(c).strip()}
        found = {j: code for j, code in found.items() if code}
        if len(set(found.values())) == len(coicop.CODES) + 1:
            columns, start = found, i + 1
            break
    if not columns:
        raise SourceError("Table V.2.1 has no row of the thirteen groups (the layout may have changed).")
    out: dict[str, dict[date, float]] = {code: {} for code in columns.values()}
    year = None
    for row in rows[start:]:
        label = str(row[0]).strip() if row else ""
        if hit := _MONTH.fullmatch(label):
            year, month = int(hit[1]), int(hit[2])
        else:
            number = _number(label)
            if year is None or number is None or number != int(number) or not 1 <= number <= 12:
                continue
            month = int(number)
        values = {code: _number(row[j]) if j < len(row) else None for j, code in columns.items()}
        if all(v is None for v in values.values()):
            continue
        if any(v is None for v in values.values()):
            raise SourceError(f"Table V.2.1 misses a group in {year}-{month:02d}.")
        for code, v in values.items():
            out[code][date(year, month, 1)] = v  # type: ignore[assignment]
    if not out[coicop.CPI]:
        raise SourceError("Table V.2.1 has no months.")
    return out


def parse_weights(rows: list[list]) -> dict[int, dict[str, float]]:
    """Table V.1.1: under the head ``Ağırlık`` (weight) two columns, the years over them, and a row a group."""
    column = None
    for row in rows:
        for j, c in enumerate(row):
            if fold(str(c)).startswith("agirlik"):
                column = j
                break
        if column is not None:
            break
    if column is None:
        raise SourceError("Table V.1.1 has no weights (the layout may have changed).")
    years: dict[int, int] = {}
    out: dict[int, dict[str, float]] = {}
    for row in rows:
        label = str(row[0]).strip() if row else ""
        if not years:
            cells = [_number(row[j]) if j < len(row) else None for j in (column, column + 1)]
            if all(c is not None and 2000 <= c <= 2100 and c == int(c) for c in cells):
                years = {column + k: int(c) for k, c in enumerate(cells)}  # type: ignore[arg-type]
                out = {y: {} for y in years.values()}
            continue
        code = _head(label)
        if code is None or code == coicop.CPI:
            continue
        for j, year in years.items():
            value = _number(row[j]) if j < len(row) else None
            if value is not None:
                out[year].setdefault(code, value)
    out = {y: w for y, w in out.items() if len(w) == len(coicop.CODES)}
    for year, w in out.items():
        if abs(sum(w.values()) - 100.0) > 0.1:
            raise SourceError(f"The weights of {year} do not add up to 100.")
    if not out:
        raise SourceError("Table V.1.1 has no weights of the thirteen groups.")
    return out


def parse_workbook(content: bytes) -> GroupTables:
    from python_calamine import CalamineError, CalamineWorkbook

    try:
        workbook = CalamineWorkbook.from_filelike(io.BytesIO(content))
        changes = parse_changes(_sheet(workbook, CHANGES_SHEET))
        weights = parse_weights(_sheet(workbook, WEIGHTS_SHEET))
    except (CalamineError, ValueError, IndexError) as exc:
        raise SourceError(f"The price workbook cannot be read: {exc}") from exc
    return GroupTables(changes, weights)


def fetch_groups(client: httpx.Client) -> GroupTables:
    try:
        page = client.get(PAGE, params={"slug": SLUG})
        if page.status_code != 200:
            raise SourceError(f"The ministry's page returned {page.status_code}.")
        try:
            answer = page.json()
        except ValueError as exc:
            raise SourceError("The ministry's page did not answer in JSON.") from exc
        link, published = workbook_link(answer)
        response = client.get(link)
    except httpx.HTTPError as exc:
        raise SourceError(f"The ministry's page cannot be reached: {exc}") from exc
    if response.status_code != 200:
        raise SourceError(f"The price workbook returned {response.status_code}.")
    tables = parse_workbook(response.content)
    return GroupTables(tables.changes, tables.weights, link, published)
