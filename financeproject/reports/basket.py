"""Prices as the household's own spending weighs them: its inflation next to the CPI's (docs/METHOD.md §36).

The household's basket of a year is its spending by the CPI's groups in the calendar year before, when the ledger
holds all of it, otherwise in its first twelve whole months (or all of them, when it has fewer). Its index is the
CPI's formula with those shares instead of TÜİK's: chained every December, each year's shares carried to the prices
of the December before. Before the ledger's first month, the same basket is priced back over the months before.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from financeproject.core import coicop
from financeproject.core.dates import add_months, month_start
from financeproject.core.kinds import EXPENSE
from financeproject.core.text import fold
from financeproject.errors import AccountNotFound, AmbiguousAccount, FinanceError
from financeproject.ledger.models import Account, BasketGroup
from financeproject.ledger.queries import transaction_date_range
from financeproject.prices.store import load_group_prices
from financeproject.reports.income import income_statement

MIN_MONTHS = 3
"""The fewest whole months of spending a basket is made of."""
SHOWN = 60
"""The most months whose change over twelve months is shown."""
OLD = 2
"""Months after the last of the groups' prices when they are called old: TÜİK publishes a month's in the next one."""
AT_LEAST = 24
"""The fewest months shown when the groups' prices reach that far back: before the ledger, the basket is priced back."""


# --------------------------------------------------------------------------- the groups of the categories


def chosen_groups(session: Session) -> dict[str, str]:
    """Category → the group chosen for it (``finance basket set``)."""
    return dict(session.execute(select(BasketGroup.path, BasketGroup.group)).all())


def categories(session: Session) -> list[str]:
    """The expense categories, and the names above them that hold more than one (``Expenses:Food``)."""
    paths = set(session.scalars(select(Account.path).where(Account.type == EXPENSE)))
    out = set(paths)
    for path in paths:
        parts = path.split(":")
        out.update(":".join(parts[:k]) for k in range(2, len(parts)))
    return sorted(out)


def expense_category(session: Session, query: str) -> str:
    """An expense category, or a name above some, by its full name or an unambiguous part of it, as
    :func:`ledger.accounts.find_account` finds accounts."""
    q = fold(query)
    if not q:
        raise AccountNotFound("The category name is empty.")
    keyed = [(fold(path), path) for path in categories(session)]
    for k, path in keyed:
        if k == q:
            return path
    for matcher in (lambda k: k.endswith(":" + q), lambda k: q in k):
        hits = [path for k, path in keyed if matcher(k)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise AmbiguousAccount(query, hits)
    if session.scalar(select(Account.path).where(Account.path == query.strip())) or any(
        fold(a) == q for a in session.scalars(select(Account.path))
    ):
        raise FinanceError(f"{query.strip()} is not an expense category: only spending is in the basket.")
    raise AccountNotFound(f"No expense category matches {query!r}. List them with: finance basket")


def choose_group(session: Session, category: str, group: str | None) -> tuple[str, str | None]:
    """Price a category's spending (and its subcategories') by ``group``, typed as :func:`core.coicop.parse_choice`
    reads it; ``None``: by the group its name suggests again. Returns the category and the group stored."""
    path = expense_category(session, category)
    code = None
    if group is not None:
        try:
            code = coicop.parse_choice(group)
        except ValueError as exc:
            raise FinanceError(str(exc)) from exc
    row = session.scalar(select(BasketGroup).where(BasketGroup.path == path))
    if code is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(BasketGroup(path=path, group=code))
    else:
        row.group = code
    session.flush()
    return path, code


# --------------------------------------------------------------------------- the basket and its index


@dataclass(frozen=True)
class Basket:
    """The shares of the household's spending that weigh one year of its index."""

    year: int
    months: tuple[date, ...]
    """The months the shares come from."""
    own_year: bool
    """They are the calendar year before ``year``; otherwise the ledger's first whole months."""
    shares: dict[str, float]
    """Group (a code or ``cpi``) → share of the spending priced, adding up to 1."""
    weights: dict[str, float]
    """The shares carried to the prices of the December before ``year``."""


@dataclass(frozen=True)
class CategoryShare:
    path: str
    group: str
    """A code, ``cpi`` or ``none``."""
    chosen: bool
    """Chosen for it or for a category above it; otherwise guessed from its name."""
    spent: Decimal
    """In the months of the basket of the month shown."""
    share: float
    """Of all the spending in those months."""


@dataclass(frozen=True)
class GroupRow:
    group: str
    """A code, or ``cpi``: the spending that moves with the CPI as a whole."""
    yours: float
    """Its weight in the household's basket of the month's year."""
    cpi: float | None
    """Its weight in the CPI of that year (``None`` for ``cpi``, or when TÜİK's weights of the year are not known)."""
    change: float
    """The change of its prices over the twelve months to the month."""
    yours_part: float
    """Its part of the household's change, in fractions that add up to it."""
    cpi_part: float | None


@dataclass
class PersonalInflation:
    month: date
    """The month shown: the last the groups' prices reach, or the one asked for."""
    months: list[date]
    """The months whose change over twelve months is shown."""
    yours: dict[date, float]
    cpi: dict[date, float]
    """The changes over twelve months to each month, as fractions."""
    first: date
    """The ledger's first whole month: the months before it price the basket back."""
    basket: Basket
    """The basket of the month's year."""
    rows: list[GroupRow]
    categories: list[CategoryShare]
    spent: Decimal
    """All the spending in the months of the basket."""
    left_out: Decimal
    """Of it, in categories that are not in the basket."""
    unknown: Decimal
    """Of it, in categories whose group is not known: they move with the CPI as a whole."""
    source: str
    """Where the groups' prices come from: ``bundled`` or ``hmb``."""
    last: date
    """The last month of the groups' prices."""
    notes: list[tuple[str, dict]] = field(default_factory=list)

    @property
    def change(self) -> float:
        return self.yours[self.month]

    @property
    def cpi_change(self) -> float:
        return self.cpi[self.month]


def _months(first: date, last: date) -> list[date]:
    out = []
    m = first
    while m <= last:
        out.append(m)
        m = add_months(m, 1)
    return out


def whole_months(session: Session, today: date) -> list[date]:
    """The months the ledger holds all of: from the first transaction's (when it is on the 1st, else the next) to the
    last one's, and before this month."""
    first, last = transaction_date_range(session)
    if first is None or last is None:
        return []
    start = month_start(first) if first.day == 1 else add_months(month_start(first), 1)
    end = min(add_months(month_start(today), -1), month_start(last))
    return _months(start, end)


def _shares(spent: dict[str, Decimal]) -> dict[str, float]:
    kept = {g: float(v) for g, v in spent.items() if g != coicop.NONE and v > 0}
    total = sum(kept.values())
    return {g: v / total for g, v in kept.items()} if total > 0 else {}


def personal_inflation(session: Session, month: date | None = None, today: date | None = None) -> PersonalInflation:
    """The household's inflation over twelve months, month by month, and its parts by group in ``month`` (default: the
    last month the groups' prices reach)."""
    today = today or date.today()
    prices = load_group_prices(session)
    levels = prices.levels
    whole = whole_months(session, today)
    if len(whole) < MIN_MONTHS:
        raise FinanceError(
            f"Your inflation needs at least {MIN_MONTHS} whole months of spending in the ledger; it has {len(whole)}."
        )
    shown_last = min(month_start(month), prices.last) if month else prices.last
    # the index is chained from a December, and a change over twelve months needs the index a year before
    earliest = add_months(coicop.december(prices.first.year), 12)
    if shown_last < earliest:
        raise FinanceError(f"The groups' prices start in {prices.first:%Y-%m}: choose a month from {earliest:%Y-%m} on.")
    shown_first = max(
        min(whole[0], add_months(shown_last, -(AT_LEAST - 1))),
        add_months(shown_last, -(SHOWN - 1)),
        earliest,
    )
    statement = income_statement(session, whole[0], whole[-1], depth=None)
    chosen = chosen_groups(session)
    group_of = {path: coicop.group_of(path, chosen) for path in statement.expenses}
    by_month: dict[date, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for path, months in statement.expenses.items():
        group = group_of[path][0]
        for m, v in months.items():
            by_month[m][group] += v

    whole_set = set(whole)
    first_basket = tuple(whole[:12])

    def basket_of(year: int) -> Basket:
        before = tuple(date(year - 1, k, 1) for k in range(1, 13))
        own = all(m in whole_set for m in before)
        months = before if own else first_basket
        spent: dict[str, Decimal] = defaultdict(Decimal)
        for m in months:
            for g, v in by_month.get(m, {}).items():
                spent[g] += v
        shares = _shares(spent)
        if not shares:
            raise FinanceError("No spending to weigh prices by: categorize some of it, or set the groups of the categories.")
        weights = coicop.price_updated(shares, levels, months, coicop.december(year - 1))
        if not weights:
            raise FinanceError("No spending to weigh prices by in the groups whose prices are known.")
        return Basket(year, months, own, shares, weights)

    before = add_months(shown_first, -12)
    chain_from = before if before.month == 12 else coicop.december(before.year - 1)
    baskets = {year: basket_of(year) for year in range(chain_from.year + 1, shown_last.year + 1)}
    index = coicop.chained(levels, {y: b.weights for y, b in baskets.items()}, chain_from, shown_last)
    months = [m for m in _months(shown_first, shown_last) if m in index]
    yours = {m: v for m in months if (v := coicop.annual_change(index, m)) is not None}
    cpi = {m: v for m in months if (v := coicop.annual_change(levels[coicop.CPI], m)) is not None}
    months = [m for m in months if m in yours and m in cpi]
    if shown_last not in yours:
        raise FinanceError(f"No change over twelve months to {shown_last:%Y-%m}.")

    basket = baskets[shown_last.year]
    parts = coicop.contributions(levels, {y: b.weights for y, b in baskets.items()}, shown_last)
    year_before = add_months(shown_last, -12).year
    tuik = prices.weights
    known = shown_last.year in tuik and (shown_last.month == 12 or year_before in tuik)
    cpi_parts = coicop.contributions(levels, tuik, shown_last) if known else {}
    rows = []
    for g in (*coicop.CODES, coicop.CPI):
        mine = basket.weights.get(g, 0.0)
        theirs = tuik.get(shown_last.year, {}).get(g) if g != coicop.CPI else None
        if mine <= 0 and not theirs:
            continue
        change = coicop.annual_change(levels[g], shown_last)
        rows.append(
            GroupRow(g, mine, theirs, change or 0.0, parts.get(g, 0.0), cpi_parts.get(g) if known and g != coicop.CPI else None)
        )

    spent_by_path: dict[str, Decimal] = defaultdict(Decimal)
    for path, by in statement.expenses.items():
        for m in basket.months:
            spent_by_path[path] += by.get(m, Decimal(0))
    total = sum((v for v in spent_by_path.values() if v > 0), Decimal(0))
    categories = sorted(
        (
            CategoryShare(path, group_of[path][0], group_of[path][1], v, float(v / total) if total else 0.0)
            for path, v in spent_by_path.items()
            if v
        ),
        key=lambda c: (-c.spent, c.path),
    )
    left_out = sum((c.spent for c in categories if c.group == coicop.NONE and c.spent > 0), Decimal(0))
    unknown = sum((c.spent for c in categories if c.group == coicop.CPI and not c.chosen and c.spent > 0), Decimal(0))

    notes: list[tuple[str, dict]] = []
    if basket.own_year:
        notes.append(("basket_year", {"year": basket.year, "before": basket.year - 1}))
    else:
        notes.append(("basket_first", {"first": basket.months[0], "last": basket.months[-1], "n": len(basket.months)}))
    if months and months[0] < add_months(whole[0], 12):
        notes.append(("priced_back", {"first": whole[0]}))
    if total and left_out:
        notes.append(("left_out", {"share": float(left_out / total)}))
    if total and unknown:
        notes.append(("unknown", {"share": float(unknown / total)}))
    if not known:
        notes.append(("no_cpi_weights", {"year": year_before if shown_last.year in tuik else shown_last.year}))
    if add_months(prices.last, OLD) < month_start(today):
        notes.append(("old_prices", {"last": prices.last}))
    return PersonalInflation(
        shown_last, months, {m: yours[m] for m in months}, {m: cpi[m] for m in months}, whole[0], basket, rows,
        categories, total, left_out, unknown, prices.source, prices.last, notes,
    )


# --------------------------------------------------------------------------- texts

NOTES = {
    "basket_year": "Your weights of {year} are your spending of {before}.",
    "basket_first": "Your weights are your spending of {first} – {last} ({n} months): the ledger does not hold all of "
    "the year before.",
    "priced_back": "Before {first} the ledger has no spending: there your basket is priced back over the months before "
    "it.",
    "left_out": "{share} of the spending is left out of the basket: interest, taxes, money given away (the categories "
    "whose group is 'Not in the basket').",
    "unknown": "{share} of the spending is in categories whose group could not be told from their names, spending "
    "without a category included: it moves with the CPI as a whole. Choose their groups to price it better.",
    "no_cpi_weights": "TÜİK's weights of {year} are not known here: the CPI's parts by group are not shown.",
    "old_prices": "The prices of the groups here reach {last}: finance price update gets the newer months.",
}
"""What the notes of :class:`PersonalInflation` say, with their fields (``{share}`` a percentage, months as YYYY-MM)."""


def note_fields(args: dict, percent) -> dict[str, str]:
    """The fields of a note as text: shares through ``percent``, months as ``YYYY-MM``."""
    out = {}
    for key, value in args.items():
        if isinstance(value, date):
            out[key] = f"{value:%Y-%m}"
        elif isinstance(value, float):
            out[key] = percent(value)
        else:
            out[key] = str(value)
    return out
