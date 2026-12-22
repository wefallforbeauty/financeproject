"""The CPI's thirteen groups of spending, and prices as a household's own spending weighs them.

Since 2026 TurkStat (TÜİK) publishes the consumer price index (2025=100) by the thirteen divisions of COICOP 2018,
recomputed back to 2005. The index is a chained Laspeyres-type (Lowe) index linked every December: within a year,

    I_t = I_Dec · Σ_g w_g · I_g,t / I_g,Dec,

with the year's weights ``w_g`` (shares of spending, price-updated to the December before). The same formula with a
household's own shares instead of TÜİK's gives that household's index. Months are the first day of the month; index
levels and shares are floats. Methods and references: docs/METHOD.md §36.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from financeproject.core.dates import add_months
from financeproject.core.text import fold


@dataclass(frozen=True, slots=True)
class Group:
    code: str
    name: str
    short: str
    """For narrow tables (the command line)."""


GROUPS: tuple[Group, ...] = (
    Group("01", "Food and non-alcoholic beverages", "Food"),
    Group("02", "Alcoholic beverages and tobacco", "Alcohol and tobacco"),
    Group("03", "Clothing and footwear", "Clothing"),
    Group("04", "Housing, water, electricity, gas and other fuels", "Housing and utilities"),
    Group("05", "Furnishings and household equipment", "Furnishings"),
    Group("06", "Health", "Health"),
    Group("07", "Transport", "Transport"),
    Group("08", "Information and communication", "Communication"),
    Group("09", "Recreation, sport and culture", "Recreation"),
    Group("10", "Education", "Education"),
    Group("11", "Restaurants and accommodation", "Restaurants and hotels"),
    Group("12", "Insurance and financial services", "Insurance and finance"),
    Group("13", "Personal care and miscellaneous", "Personal care and other"),
)
CODES: tuple[str, ...] = tuple(g.code for g in GROUPS)
_TURKISH = {
    "01": "gida ve alkolsuz icecekler", "02": "alkollu icecekler ve tutun", "03": "giyim ve ayakkabi",
    "04": "konut su elektrik gaz", "05": "mobilya ev esyasi", "06": "saglik", "07": "ulastirma ulasim",
    "08": "bilgi ve iletisim", "09": "eglence spor ve kultur", "10": "egitim", "11": "lokanta ve konaklama",
    "12": "sigorta ve finansal hizmetler", "13": "kisisel bakim ve cesitli",
}
"""TÜİK's names of the groups, folded, so that a group can be typed in Turkish too."""
NAMES: dict[str, str] = {g.code: g.name for g in GROUPS}

CPI = "cpi"
"""The CPI as a whole: the key of its index next to the groups', and the group of a category that moves with it
(what it buys is not known)."""
NONE = "none"
"""A category that is not in the basket: interest, taxes, money given away."""
CHOICES: tuple[str, ...] = (*CODES, CPI, NONE)
CHOICE_NAMES: dict[str, str] = {**NAMES, CPI: "Moves with the CPI as a whole", NONE: "Not in the basket"}
SHORT_NAMES: dict[str, str] = {**{g.code: g.short for g in GROUPS}, CPI: "With the CPI", NONE: "Not in the basket"}

# Words of category names (folded: lower case, no Turkish letters), checked in this order on the last part of the
# name first, then on the parts above it. A word ending in "*" also matches longer words (plurals, suffixes).
_PHRASES: tuple[tuple[str, str], ...] = (
    ("natural gas", "04"), ("dogal gaz", "04"), ("gas station", "07"), ("fuel station", "07"),
    ("toplu tasima", "07"), ("public transport", "07"), ("beyaz esya", "05"), ("ev esyasi", "05"),
    ("personal care", "13"), ("kisisel bakim", "13"), ("kart aidati", "12"), ("bank fee*", "12"),
    ("fast food", "11"), ("dis hekimi", "06"), ("kuru temizleme", "13"), ("araba kiralama", "07"),
    ("arac kiralama", "07"), ("car rental", "07"),
)
_WORDS: tuple[tuple[str, str], ...] = (
    # not consumption first: "Interest and fees" is interest
    ("interest", NONE), ("faiz*", NONE), ("tax*", NONE), ("vergi*", NONE), ("donation*", NONE), ("charity", NONE),
    ("bagis*", NONE), ("zekat", NONE), ("ceza*", NONE), ("fine", NONE), ("fines", NONE), ("kredi*", NONE),
    ("loan*", NONE),
    ("grocer*", "01"), ("food", "01"), ("gida", "01"), ("market*", "01"), ("supermarket*", "01"), ("bakkal*", "01"),
    ("manav*", "01"), ("kasap*", "01"), ("sarkuteri*", "01"), ("firin*", "01"), ("bakery", "01"), ("meyve*", "01"),
    ("sebze*", "01"), ("fruit*", "01"), ("vegetable*", "01"), ("meat", "01"),
    ("tobacco", "02"), ("cigarett*", "02"), ("sigara*", "02"), ("tutun*", "02"), ("alcohol*", "02"), ("alkol*", "02"),
    ("icki*", "02"), ("beer", "02"), ("bira*", "02"), ("wine*", "02"), ("sarap*", "02"),
    ("clothing", "03"), ("clothes", "03"), ("apparel", "03"), ("shoe*", "03"), ("giyim*", "03"), ("kiyafet*", "03"),
    ("ayakkabi*", "03"),
    ("rent", "04"), ("kira*", "04"), ("electric*", "04"), ("elektrik*", "04"), ("dogalgaz*", "04"), ("gas", "04"),
    ("water", "04"), ("su", "04"), ("heating", "04"), ("isinma*", "04"), ("utilit*", "04"), ("aidat*", "04"),
    ("housing", "04"), ("konut*", "04"), ("komur*", "04"),
    ("mobilya*", "05"), ("furnish*", "05"), ("furniture", "05"), ("appliance*", "05"), ("household", "05"),
    ("home", "05"), ("ev", "05"), ("cleaning", "05"), ("temizlik*", "05"), ("deterjan*", "05"), ("hirdavat*", "05"),
    ("hardware", "05"), ("decor*", "05"), ("dekor*", "05"),
    ("health*", "06"), ("saglik*", "06"), ("pharmac*", "06"), ("eczane*", "06"), ("ilac*", "06"), ("medic*", "06"),
    ("doctor*", "06"), ("doktor*", "06"), ("hospital*", "06"), ("hastane*", "06"), ("dentist*", "06"),
    ("optic*", "06"), ("optik*", "06"), ("gozluk*", "06"),
    ("transport*", "07"), ("ulasim*", "07"), ("ulastirma*", "07"), ("fuel", "07"), ("petrol", "07"), ("benzin*", "07"),
    ("gasoline", "07"), ("mazot*", "07"), ("motorin*", "07"), ("akaryakit*", "07"), ("car", "07"), ("cars", "07"),
    ("araba*", "07"), ("arac*", "07"), ("otomobil*", "07"), ("auto", "07"), ("vehicle*", "07"), ("parking", "07"), ("otopark*", "07"),
    ("taxi", "07"), ("taksi*", "07"), ("transit", "07"), ("bus", "07"), ("otobus*", "07"), ("metro", "07"),
    ("train*", "07"), ("tren*", "07"), ("flight*", "07"), ("ucak*", "07"), ("toll*", "07"), ("otoyol*", "07"),
    ("kopru*", "07"), ("hgs", "07"), ("ogs", "07"), ("lastik*", "07"),
    ("phone*", "08"), ("telefon*", "08"), ("mobile", "08"), ("mobil", "08"), ("internet*", "08"), ("telecom*", "08"),
    ("telekom*", "08"), ("gsm", "08"), ("electronic*", "08"), ("elektronik*", "08"), ("computer*", "08"),
    ("bilgisayar*", "08"), ("laptop*", "08"), ("tablet*", "08"), ("software", "08"), ("yazilim*", "08"),
    ("postage", "08"), ("kargo*", "08"), ("cargo", "08"),
    ("subscription*", "09"), ("abonelik*", "09"), ("streaming", "09"), ("entertainment", "09"), ("eglence*", "09"),
    ("recreation", "09"), ("culture", "09"), ("kultur*", "09"), ("sport*", "09"), ("spor*", "09"), ("gym", "09"),
    ("fitness", "09"), ("cinema", "09"), ("sinema*", "09"), ("theat*", "09"), ("tiyatro*", "09"), ("concert*", "09"),
    ("konser*", "09"), ("museum*", "09"), ("muze*", "09"), ("book*", "09"), ("kitap*", "09"), ("newspaper*", "09"),
    ("gazete*", "09"), ("magazine*", "09"), ("dergi*", "09"), ("hobby", "09"), ("hobi*", "09"), ("toy*", "09"),
    ("oyuncak*", "09"), ("game*", "09"), ("oyun", "09"), ("pet", "09"), ("pets", "09"), ("evcil*", "09"),
    ("veteriner*", "09"), ("garden*", "09"), ("bahce*", "09"), ("flower*", "09"), ("cicek*", "09"),
    ("holiday*", "09"), ("vacation*", "09"), ("travel*", "09"), ("tatil*", "09"), ("stationery", "09"),
    ("kirtasiye*", "09"),
    ("education", "10"), ("egitim*", "10"), ("school*", "10"), ("okul*", "10"), ("tuition", "10"),
    ("universit*", "10"), ("course*", "10"), ("kurs*", "10"), ("dershane*", "10"),
    ("restaurant*", "11"), ("restoran*", "11"), ("lokanta*", "11"), ("cafe*", "11"), ("kafe*", "11"),
    ("dining", "11"), ("takeaway", "11"), ("yemek*", "11"), ("hotel*", "11"), ("otel*", "11"),
    ("accommodation", "11"), ("konaklama*", "11"), ("pansiyon*", "11"), ("canteen", "11"), ("kantin*", "11"),
    ("insurance", "12"), ("sigorta*", "12"), ("fee", "12"), ("fees", "12"), ("commission*", "12"),
    ("komisyon*", "12"), ("masraf*", "12"), ("banka*", "12"), ("bank", "12"),
    ("hair*", "13"), ("kuafor*", "13"), ("berber*", "13"), ("barber*", "13"), ("cosmetic*", "13"),
    ("kozmetik*", "13"), ("jewel*", "13"), ("laundry", "13"),
)


def _matches(keyword: str, tokens: Sequence[str]) -> bool:
    if keyword.endswith("*"):
        stem = keyword[:-1]
        return any(t.startswith(stem) for t in tokens)
    return keyword in tokens


def _phrase_in(phrase: str, text: str) -> bool:
    if phrase.endswith("*"):
        return re.search(rf"(?:^| ){re.escape(phrase[:-1])}", text) is not None
    return f" {phrase} " in f" {text} "


def guess(path: str) -> str:
    """The group of an expense category, guessed from the words of its name: the last part first (``Food:Restaurants``
    is a restaurant), then the parts above it. :data:`CPI` when no word is known."""
    parts = path.split(":")
    if parts and fold(parts[0]) in ("expenses", "expense", "giderler", "gider"):
        parts = parts[1:]
    for part in reversed(parts):
        tokens = re.findall(r"[a-z0-9]+", fold(part))
        text = " ".join(tokens)
        for phrase, code in _PHRASES:
            if _phrase_in(phrase, text):
                return code
        for keyword, code in _WORDS:
            if _matches(keyword, tokens):
                return code
    return CPI


def group_of(path: str, chosen: Mapping[str, str]) -> tuple[str, bool]:
    """The group of a category and whether it was chosen (by itself or by a category above it) rather than guessed."""
    parts = path.split(":")
    for depth in range(len(parts), 0, -1):
        prefix = ":".join(parts[:depth])
        if prefix in chosen:
            return chosen[prefix], True
    return guess(path), False


def parse_choice(text: str) -> str:
    """A group typed by its code (``04``, ``4``), by :data:`CPI` or :data:`NONE`, or by a word of its name (``food``,
    ``gıda``)."""
    t = fold(text).strip()
    if t in (CPI, NONE):
        return t
    if t.isdigit() and 1 <= int(t) <= len(GROUPS):
        return f"{int(t):02d}"
    found = [g.code for g in GROUPS if t and (t in fold(g.name) or t in fold(g.short) or t in _TURKISH[g.code])]
    if len(found) == 1:
        return found[0]
    choices = ", ".join(f"{g.code} {g.name}" for g in GROUPS)
    raise ValueError(
        f"Unknown group {text!r}. Use one of: {choices}; '{CPI}' (moves with the CPI) or '{NONE}' (not in the basket)."
    )


# --------------------------------------------------------------------------- the index


def december(year: int) -> date:
    return date(year, 12, 1)


def price_updated(shares: Mapping[str, float], levels: Mapping[str, Mapping[date, float]], months: Iterable[date],
                  link: date) -> dict[str, float]:
    """Shares of spending over ``months``, carried to the prices of the ``link`` month (a Lowe index's weights):
    w_g ∝ s_g · I_g,link / mean(I_g over the months). Months after an index's last are at its last level (prices
    not published yet are held, as everywhere in the program); shares of groups without an index are left out."""
    months = list(months)
    out = {}
    for g, s in shares.items():
        index = levels.get(g)
        if s <= 0 or not index or link not in index:
            continue
        last = max(index)
        seen = [index[min(m, last)] for m in months if min(m, last) in index]
        if not seen:
            continue
        out[g] = s * index[link] / (sum(seen) / len(seen))
    total = sum(out.values())
    return {g: v / total for g, v in out.items()} if total > 0 else {}


def chained(levels: Mapping[str, Mapping[date, float]], weights: Mapping[int, Mapping[str, float]], first: date,
            last: date, base: float = 100.0) -> dict[date, float]:
    """The index of ``weights`` (year → group → share, summing to 1) from ``first`` (a December, where it is ``base``)
    to ``last``: within each year I_t = I_Dec · Σ_g w_g · I_g,t / I_g,Dec. A year without weights ends it."""
    if first.month != 12:
        raise ValueError("A chained index starts in a December.")
    out = {first: base}
    link, level = first, base
    m = add_months(first, 1)
    while m <= last:
        w = weights.get(m.year)
        if not w:
            break
        try:
            relative = sum(share * levels[g][m] / levels[g][link] for g, share in w.items())
        except KeyError:
            break
        out[m] = level * relative
        if m.month == 12:
            link, level = m, out[m]
        m = add_months(m, 1)
    return out


def annual_change(index: Mapping[date, float], month: date) -> float | None:
    """The change over the twelve months to ``month``, as a fraction."""
    before = add_months(month, -12)
    if month not in index or before not in index:
        return None
    return index[month] / index[before] - 1.0


def contributions(levels: Mapping[str, Mapping[date, float]], weights: Mapping[int, Mapping[str, float]],
                  month: date) -> dict[str, float]:
    """Each group's part of the change over the twelve months to ``month`` of the index of ``weights`` (fractions that
    add up to that change). Across the December link (Ribe 1999): with A the change from twelve months back to the
    December and B the one from there, 1 + R = A·B, and R = Σ_g (a_g + A·b_g)."""
    before = add_months(month, -12)
    link = december(month.year - 1)
    w_now = weights.get(month.year, {})
    b = {g: s * (levels[g][month] / levels[g][link] - 1.0) for g, s in w_now.items()}
    a: dict[str, float] = {}
    big_a = 1.0
    if before != link:
        w_then = weights.get(before.year, {})
        prior = december(before.year - 1)
        denominator = sum(s * levels[g][before] / levels[g][prior] for g, s in w_then.items())
        a = {g: s * (levels[g][link] - levels[g][before]) / levels[g][prior] / denominator for g, s in w_then.items()}
        big_a = 1.0 + sum(a.values())
    return {g: a.get(g, 0.0) + big_a * b.get(g, 0.0) for g in {*a, *b}}


def levels_from_changes(changes: Mapping[date, float], first: date | None = None) -> dict[date, float]:
    """Index levels from monthly % changes: the month before the first change is 100."""
    months = sorted(changes)
    if not months:
        return {}
    start = add_months(months[0], -1) if first is None else first
    out = {start: 100.0}
    level = 100.0
    previous = start
    for m in months:
        if m <= start:
            continue
        if add_months(previous, 1) != m:
            raise ValueError(f"Gap in the monthly changes: {previous:%Y-%m} → {m:%Y-%m}")
        level *= 1.0 + changes[m] / 100.0
        out[m] = level
        previous = m
    return out


def rebased(index: Mapping[date, float], year: int = 2025) -> dict[date, float]:
    """Scaled so that the mean of ``year`` is 100 (TÜİK's 2025=100)."""
    base = [v for m, v in index.items() if m.year == year]
    if len(base) != 12:
        return dict(index)
    scale = 100.0 / (sum(base) / 12.0)
    return {m: v * scale for m, v in sorted(index.items())}


@dataclass(frozen=True)
class GroupPrices:
    """The CPI and its groups: index levels (2025=100) by month, and TÜİK's weights by year."""

    levels: dict[str, dict[date, float]]
    """:data:`CPI` and the groups' codes → month → level."""
    weights: dict[int, dict[str, float]]
    """Year → group → share of spending (adding up to 1), price-updated to the December before."""
    source: str
    """``bundled`` (the copy shipped with the program) or ``hmb`` (fetched by ``finance price update``)."""

    @classmethod
    def of(cls, changes: Mapping[str, Mapping[date, float]], weights: Mapping[int, Mapping[str, float]], source: str,
           base_year: int = 2025) -> GroupPrices:
        """From monthly % changes and weights in per cent."""
        levels = {key: rebased(levels_from_changes(c), base_year) for key, c in changes.items()}
        shares = {}
        for year, w in weights.items():
            total = sum(w.values())
            if total > 0:
                shares[year] = {g: v / total for g, v in w.items()}
        return cls(levels, shares, source)

    @property
    def first(self) -> date:
        return min(self.levels[CPI])

    @property
    def last(self) -> date:
        return max(self.levels[CPI])

    def rebuild_gap(self) -> float:
        """The largest gap, in points of the index of the December before (= 100), between the CPI and the CPI
        rebuilt from its groups with the weights of each year: a check that the columns are what they say."""
        gap = 0.0
        for year, w in self.weights.items():
            link = december(year - 1)
            for month in range(1, 13):
                m = date(year, month, 1)
                if m not in self.levels[CPI] or link not in self.levels[CPI]:
                    continue
                rebuilt = sum(s * self.levels[g][m] / self.levels[g][link] for g, s in w.items())
                gap = max(gap, abs(rebuilt - self.levels[CPI][m] / self.levels[CPI][link]) * 100.0)
        return gap
