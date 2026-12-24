"""A period next to the ones before it: how it ranks among them, and what made it differ from their average.

``x`` is what a period spent and ``x_1 … x_n`` what the ``n`` periods before it did. Two figures are given, for they
answer different questions:

- the **rank**, the number of earlier periods that spent less (an equal one counts half). It says how unusual the
  period is whatever the spread and the shape of the spending are; if the period is like the others, every rank is as
  likely as any other;
- the **difference from the average**, which is the only "usual" amount whose difference splits into categories
  without a rest: ``x − mean(x_k) = Σ_c (x_c − mean(x_k,c))``. A median has no such parts.

Methods and references: docs/METHOD.md §39.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Part:
    """What a category spent, and what it spends in an average period."""

    key: str
    now: float
    average: float

    @property
    def difference(self) -> float:
        return self.now - self.average


@dataclass(frozen=True)
class Comparison:
    now: float
    past: tuple[float, ...]
    """What each earlier period spent, the latest first."""
    parts: tuple[Part, ...]
    """The categories, the largest difference first (either way); their differences add up to the whole one."""

    @property
    def count(self) -> int:
        return len(self.past)

    @property
    def average(self) -> float:
        return sum(self.past) / len(self.past)

    @property
    def difference(self) -> float:
        return self.now - self.average

    @property
    def rank(self) -> float:
        """How many of the earlier periods spent less; one that spent the same counts half."""
        return rank(self.now, self.past)

    @property
    def beyond(self) -> int:
        """How many of the earlier periods are on the far side: that spent less when this one is above the average, more
        when it is below (whole ones: of two that spent the same, one)."""
        return int(self.rank if self.difference >= 0 else self.count - self.rank)


def rank(value: float, past: Sequence[float]) -> float:
    return sum(1.0 if x < value else 0.5 if x == value else 0.0 for x in past)


def compare(now: Mapping[str, float], past: Sequence[Mapping[str, float]]) -> Comparison:
    """A period's spending by category against that of the periods before it (at least one)."""
    if not past:
        raise ValueError("There is no earlier period to compare with.")
    keys = set(now).union(*past)
    parts = [Part(k, now.get(k, 0.0), sum(p.get(k, 0.0) for p in past) / len(past)) for k in keys]
    parts.sort(key=lambda p: (-abs(p.difference), p.key))
    return Comparison(sum(now.values()), tuple(sum(p.values()) for p in past), tuple(parts))
