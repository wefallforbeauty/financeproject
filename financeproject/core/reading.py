"""What a statement's own figures say about how it was read (docs/METHOD.md §40).

Lines copied from a statement, by a person or by a model, may be misread. The balances and totals the bank printed
next to them tell:

- **Balances.** From one printed balance to the next, the amounts between the two must lead: the balance before the
  first line, the balance after any line and the balance after the last one are all printed balances. Lines between two
  that agree are *confirmed*; a stretch of one line pins its amount, a longer one only the sum of its amounts.
- **Totals.** The lines out, and the lines in, must add up to the totals printed for them.

A stretch that does not add up is a *gap*. Two gaps in a row that cancel out point at the balance between them; a gap
alone points at the amounts in it, or at a line that is missing there.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Stretch:
    """The lines from ``first`` to ``last`` (places, from 0) between two printed balances. With ``last`` before
    ``first`` there is no line between them: the same balance was printed twice."""

    first: int
    last: int
    start: Decimal
    """The balance printed before ``first``."""
    end: Decimal
    """The balance printed after ``last``."""
    lines: Decimal
    """What the amounts of the lines add up to."""

    @property
    def difference(self) -> Decimal:
        """How far the lines miss the second balance (positive: they lead too high)."""
        return self.start + self.lines - self.end


@dataclass(frozen=True, slots=True)
class Reading:
    stretches: tuple[Stretch, ...]
    out_total: Decimal | None
    """The total printed for the lines out, negative; ``None``: none was."""
    out_lines: Decimal
    in_total: Decimal | None
    in_lines: Decimal
    confirmed: frozenset[int]
    """The lines whose amounts the printed figures confirm, alone or together with others."""

    @property
    def pinned(self) -> frozenset[int]:
        """The lines whose amounts two printed balances confirm each by itself, so that they cannot be exchanged."""
        return frozenset(s.first for s in self.stretches if s.first == s.last and s.difference == 0)

    @property
    def gaps(self) -> tuple[Stretch, ...]:
        return tuple(s for s in self.stretches if s.difference != 0)

    @property
    def out_agrees(self) -> bool:
        return self.out_total is None or self.out_total == self.out_lines

    @property
    def in_agrees(self) -> bool:
        return self.in_total is None or self.in_total == self.in_lines

    @property
    def ok(self) -> bool:
        """Nothing printed contradicts the lines (or nothing was printed)."""
        return not self.gaps and self.out_agrees and self.in_agrees

    def misread_balance(self, gap: Stretch) -> int | None:
        """The line whose *balance* explains ``gap`` and the next one, or the one before: they cancel out."""
        gaps = {s.first: s for s in self.gaps if s.last >= s.first}
        after = gaps.get(gap.last + 1)
        if after is not None and after.difference == -gap.difference:
            return gap.last
        before = next((s for s in gaps.values() if s.last + 1 == gap.first), None)
        if before is not None and before.difference == -gap.difference:
            return before.last
        return None


def read(
    amounts: Sequence[Decimal],
    balances: Sequence[Decimal | None],
    opening: Decimal | None = None,
    closing: Decimal | None = None,
    out_total: Decimal | None = None,
    in_total: Decimal | None = None,
) -> Reading:
    """Compare the lines, oldest first, with what was printed: the ``balances`` after them (``None`` where there is
    none), the balances before the first and after the last, and the totals of the lines out (negative) and in."""
    n = len(amounts)
    marks = [(0, opening), *((k + 1, b) for k, b in enumerate(balances)), (n, closing)]
    marks = [(k, b) for k, b in marks if b is not None]
    stretches = tuple(
        Stretch(a, b - 1, before, after, sum(amounts[a:b], ZERO)) for (a, before), (b, after) in zip(marks, marks[1:])
    )
    out_lines = sum((a for a in amounts if a < 0), ZERO)
    in_lines = sum((a for a in amounts if a > 0), ZERO)
    confirmed = {k for s in stretches if s.difference == 0 for k in range(s.first, s.last + 1)}
    if out_total is not None and out_total == out_lines:
        confirmed |= {k for k, a in enumerate(amounts) if a < 0}
    if in_total is not None and in_total == in_lines:
        confirmed |= {k for k, a in enumerate(amounts) if a > 0}
    return Reading(stretches, out_total, out_lines, in_total, in_lines, frozenset(confirmed))


def out_of_order(days: Sequence) -> list[int]:
    """The fewest places without which ``days`` never go back: those of a date misread, most likely (or of a list in
    several parts, when they are many)."""
    best: list[int] = []  # the last place of the longest run of each length found so far
    before: list[int | None] = []
    for k, day in enumerate(days):
        lo, hi = 0, len(best)
        while lo < hi:
            mid = (lo + hi) // 2
            if days[best[mid]] <= day:
                lo = mid + 1
            else:
                hi = mid
        before.append(best[lo - 1] if lo else None)
        best[lo:lo + 1] = [k]
    kept, k = set(), best[-1] if best else None
    while k is not None:
        kept.add(k)
        k = before[k]
    return [k for k in range(len(days)) if k not in kept]
