"""Detect, report and clean hidden, unusual and untypeable characters.

`scan` reports every problem with its position. `clean` applies the fixes for
the selected categories. Flag-only findings (lookalikes without a mapping,
mixed indentation) are never changed.
"""

from __future__ import annotations

import bisect
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass
from enum import Enum

CanType = Callable[[str], bool]

_MAX_CLEAN_PASSES = 5


class Category(Enum):
    """Kinds of problem characters."""

    INVISIBLE = "invisible"
    BIDI = "bidi"
    UNUSUAL_SPACE = "unusual_space"
    CONTROL = "control"
    TYPOGRAPHIC = "typographic"
    LOOKALIKE = "lookalike"
    TRAILING_WHITESPACE = "trailing_whitespace"
    MIXED_INDENT = "mixed_indent"
    UNTYPEABLE = "untypeable"

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS: dict[Category, str] = {
    Category.INVISIBLE: "Zero-width and invisible characters",
    Category.BIDI: "Bidirectional control characters",
    Category.UNUSUAL_SPACE: "Unusual spaces",
    Category.CONTROL: "Control characters and stray carriage returns",
    Category.TYPOGRAPHIC: "Smart quotes, dashes and ellipses",
    Category.LOOKALIKE: "Cyrillic or Greek lookalike letters",
    Category.TRAILING_WHITESPACE: "Trailing whitespace",
    Category.MIXED_INDENT: "Indentation mixing tabs and spaces",
    Category.UNTYPEABLE: "Characters the keyboard layout can't type",
}

_INVISIBLE = frozenset("\u200b\u200c\u200d\u2060\ufeff\u180e\u00ad")
_BIDI = frozenset(
    ["\u200e", "\u200f"]
    + [chr(code) for code in range(0x202A, 0x202F)]
    + [chr(code) for code in range(0x2066, 0x206A)]
)
_LINE_SEPARATORS: dict[str, str] = {"\u2028": "\n", "\u2029": "\n"}

_TYPOGRAPHIC: dict[str, str] = {
    "\u2018": "'",  # left single quotation mark
    "\u2019": "'",  # right single quotation mark
    "\u201a": "'",  # single low-9 quotation mark
    "\u201b": "'",  # single high-reversed-9 quotation mark
    "\u2032": "'",  # prime
    "\u201c": '"',  # left double quotation mark
    "\u201d": '"',  # right double quotation mark
    "\u201e": '"',  # double low-9 quotation mark
    "\u201f": '"',  # double high-reversed-9 quotation mark
    "\u2033": '"',  # double prime
    "\u2010": "-",  # hyphen
    "\u2011": "-",  # non-breaking hyphen
    "\u2012": "-",  # figure dash
    "\u2013": "-",  # en dash
    "\u2212": "-",  # minus sign
    "\u2014": "--",  # em dash
    "\u2015": "--",  # horizontal bar
    "\u2026": "...",  # horizontal ellipsis
}

_LOOKALIKES: dict[str, str] = {
    # Cyrillic
    "\u0430": "a",
    "\u0435": "e",
    "\u043e": "o",
    "\u0440": "p",
    "\u0441": "c",
    "\u0443": "y",
    "\u0445": "x",
    "\u0456": "i",
    "\u0458": "j",
    "\u0455": "s",
    "\u0501": "d",
    "\u051b": "q",
    "\u051d": "w",
    "\u04bb": "h",
    "\u0410": "A",
    "\u0412": "B",
    "\u0415": "E",
    "\u041a": "K",
    "\u041c": "M",
    "\u041d": "H",
    "\u041e": "O",
    "\u0420": "P",
    "\u0421": "C",
    "\u0422": "T",
    "\u0425": "X",
    "\u0406": "I",
    "\u0408": "J",
    "\u0405": "S",
    # Greek
    "\u0391": "A",
    "\u0392": "B",
    "\u0395": "E",
    "\u0396": "Z",
    "\u0397": "H",
    "\u0399": "I",
    "\u039a": "K",
    "\u039c": "M",
    "\u039d": "N",
    "\u039f": "O",
    "\u03a1": "P",
    "\u03a4": "T",
    "\u03a5": "Y",
    "\u03a7": "X",
    "\u03bf": "o",
    "\u03bd": "v",
}


@dataclass(frozen=True)
class Finding:
    """One problem: a span of the text, where it is, and how `clean` would fix it.

    `replacement` is None for flag-only findings. `blocks` is true when the
    keyboard layout can't type the span, so typing can't start while it remains.
    """

    category: Category
    start: int
    end: int
    line: int
    column: int
    text: str
    replacement: str | None
    blocks: bool = False

    @property
    def description(self) -> str:
        if len(self.text) == 1:
            code = ord(self.text)
            name = unicodedata.name(self.text, "UNNAMED CHARACTER")
            return f"U+{code:04X} {name}"
        return f"{len(self.text)} characters"


@dataclass(frozen=True)
class Report:
    """All findings of one scan, ordered by position."""

    findings: tuple[Finding, ...]

    @property
    def is_clean(self) -> bool:
        return not self.findings

    @property
    def blocking(self) -> bool:
        """True while characters remain that the keyboard can't type."""
        return any(f.blocks for f in self.findings)

    def counts(self) -> Counter[Category]:
        return Counter(f.category for f in self.findings)

    def of(self, category: Category) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.category is category)


@dataclass(frozen=True)
class CleanResult:
    """Cleaned text and how many fixes were applied per category."""

    text: str
    changes: Counter[Category]


def default_fixes(*, code: bool) -> frozenset[Category]:
    """Categories `clean` fixes by default."""
    fixes = {
        Category.INVISIBLE,
        Category.BIDI,
        Category.UNUSUAL_SPACE,
        Category.CONTROL,
        Category.TYPOGRAPHIC,
    }
    if code:
        fixes.add(Category.TRAILING_WHITESPACE)
    return frozenset(fixes)


def scan(text: str, *, code: bool, can_type: CanType | None = None) -> Report:
    """Find every problem character in `text`.

    Trailing whitespace and mixed indentation are only checked when `code` is
    true. Untypeable characters are only checked when `can_type` is given.
    """
    locate = _Locator(text)
    findings: list[Finding] = []
    lookalike_indexes = _lookalike_indexes(text)

    for index, char in enumerate(text):
        blocks = can_type is not None and char not in "\n\t" and not can_type(char)
        result: tuple[Category, str | None] | None = _classify(char)
        if result is None and index in lookalike_indexes:
            result = (Category.LOOKALIKE, _LOOKALIKES.get(char))
        if result is None and blocks and can_type is not None:
            result = (Category.UNTYPEABLE, _ascii_fold(char, can_type))
        if result is not None:
            category, replacement = result
            findings.append(locate.finding(category, index, index + 1, replacement, blocks=blocks))

    if code:
        findings.extend(_line_findings(text, locate))

    findings.sort(key=lambda f: (f.start, f.end))
    return Report(tuple(findings))


def clean(
    text: str,
    categories: Collection[Category],
    *,
    code: bool,
    can_type: CanType | None = None,
) -> CleanResult:
    """Apply the fixes for `categories` until the text no longer changes."""
    changes: Counter[Category] = Counter()
    for _ in range(_MAX_CLEAN_PASSES):
        report = scan(text, code=code, can_type=can_type)
        fixes = [
            f for f in report.findings if f.category in categories and f.replacement is not None
        ]
        if not fixes:
            break
        pieces: list[str] = []
        last = 0
        for finding in fixes:
            if finding.start < last:
                continue
            pieces.append(text[last : finding.start])
            pieces.append(finding.replacement or "")
            last = finding.end
            changes[finding.category] += 1
        pieces.append(text[last:])
        text = "".join(pieces)
    return CleanResult(text, changes)


def resolve_blocking(text: str, *, code: bool, can_type: CanType, replace: bool) -> CleanResult:
    """Remove every character that blocks Start, or replace it with typeable text.

    With `replace`, a character takes its finding's own fix when that is
    typeable (a normal space for a no-break space, "a" for a Cyrillic "a",
    "e" for "e" with an accent) and is removed otherwise.
    """
    changes: Counter[Category] = Counter()
    pieces: list[str] = []
    last = 0
    for finding in scan(text, code=code, can_type=can_type).findings:
        if not finding.blocks:
            continue
        replacement = finding.replacement or ""
        if not replace or not all(can_type(c) or c in "\n\t" for c in replacement):
            replacement = ""
        pieces.append(text[last : finding.start])
        pieces.append(replacement)
        last = finding.end
        changes[finding.category] += 1
    pieces.append(text[last:])
    return CleanResult("".join(pieces), changes)


def _classify(char: str) -> tuple[Category, str] | None:
    """Context-free classification of one character."""
    if char in "\n\t ":
        return None
    if char in _BIDI:
        return Category.BIDI, ""
    kind = unicodedata.category(char)
    if char in _INVISIBLE or kind == "Cf":
        return Category.INVISIBLE, ""
    if kind == "Zs":
        return Category.UNUSUAL_SPACE, " "
    if char in _LINE_SEPARATORS:
        return Category.CONTROL, _LINE_SEPARATORS[char]
    if kind == "Cc":
        return Category.CONTROL, ""
    if char in _TYPOGRAPHIC:
        return Category.TYPOGRAPHIC, _TYPOGRAPHIC[char]
    return None


def _is_cyrillic_or_greek(char: str) -> bool:
    name = unicodedata.name(char, "")
    return name.startswith(("CYRILLIC", "GREEK"))


def _lookalike_indexes(text: str) -> set[int]:
    """Indexes of Cyrillic or Greek letters inside words that also have ASCII letters."""
    indexes: set[int] = set()
    index = 0
    while index < len(text):
        if not text[index].isalpha():
            index += 1
            continue
        end = index
        while end < len(text) and text[end].isalpha():
            end += 1
        word = text[index:end]
        if any(c.isascii() for c in word):
            indexes.update(index + i for i, c in enumerate(word) if _is_cyrillic_or_greek(c))
        index = end
    return indexes


def _ascii_fold(char: str, can_type: CanType) -> str:
    """Closest typeable ASCII text for `char` ("\u00e9" -> "e"), or "" to remove it."""
    folded = unicodedata.normalize("NFKD", char).encode("ascii", "ignore").decode("ascii")
    if folded and all(can_type(c) for c in folded):
        return folded
    return ""


def _line_findings(text: str, locate: _Locator) -> list[Finding]:
    """Trailing whitespace and mixed indentation, line by line.

    Indentation is mixed when one line holds both tabs and spaces, or when a
    line starts with the file's less common indent character (tabs on a tie).
    """
    lines = text.split("\n")
    indents = [
        line[: len(line) - len(line.lstrip(" \t"))] if line.strip() else "" for line in lines
    ]
    pure = [indent for indent in indents if indent and not (" " in indent and "\t" in indent)]
    tab_lines = sum(1 for indent in pure if indent[0] == "\t")
    space_lines = len(pure) - tab_lines
    odd_start = None
    if tab_lines and space_lines:
        odd_start = " " if space_lines < tab_lines else "\t"

    findings: list[Finding] = []
    start = 0
    for line, indent in zip(lines, indents, strict=True):
        end = start + len(line)
        content = line.rstrip(" \t")
        if len(content) < len(line):
            findings.append(
                locate.finding(Category.TRAILING_WHITESPACE, start + len(content), end, "")
            )
        mixed_here = " " in indent and "\t" in indent
        if indent and (mixed_here or indent[0] == odd_start):
            findings.append(locate.finding(Category.MIXED_INDENT, start, start + len(indent), None))
        start = end + 1
    return findings


class _Locator:
    """Converts text offsets to 1-based line and column numbers."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._line_starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]

    def finding(
        self,
        category: Category,
        start: int,
        end: int,
        replacement: str | None,
        *,
        blocks: bool = False,
    ) -> Finding:
        line = bisect.bisect_right(self._line_starts, start)
        column = start - self._line_starts[line - 1] + 1
        text = self._text[start:end]
        return Finding(category, start, end, line, column, text, replacement, blocks)
