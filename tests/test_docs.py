"""The formulas of the documents, as GitHub shows them.

GitHub reads a page as Markdown before it looks for formulas, and Markdown takes a backslash before a punctuation
mark for an escape: ``\\,`` (a thin space) comes out as a comma in the middle of a product, ``\\{`` as a group and
``\\%`` as a comment that hides the rest. A formula broken over two lines may be read as a list, or not at all. And
``\\operatorname`` is not allowed: an error is shown in place of the formula (write ``\\mathrm``)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCS = sorted((Path(__file__).parents[1] / "docs").glob("*.md")) + [Path(__file__).parents[1] / "README.md"]
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
DISPLAY = re.compile(r"\$\$.+?\$\$", re.DOTALL)
SWALLOWED = re.compile(r"\\[,;:!{}|%#_]|\*")
REFUSED = r"\operatorname"


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_formulas_are_shown_as_they_are_written(path):
    text = CODE.sub("", path.read_text(encoding="utf-8"))
    assert REFUSED not in text
    for formula in DISPLAY.findall(text):
        assert not SWALLOWED.search(formula), formula
        assert not re.search(r"\n\s*[-+] ", formula), formula  # the start of a list
    for line in DISPLAY.sub("", text).splitlines():
        pieces = line.split("$")
        assert len(pieces) % 2 == 1, f"a formula that does not end on its line: {line}"
        for formula in pieces[1::2]:
            assert formula == formula.strip() and not SWALLOWED.search(formula), line
        for after in pieces[2::2]:
            assert not re.match(r"\w", after), f"a letter or digit right after a formula: {line}"
