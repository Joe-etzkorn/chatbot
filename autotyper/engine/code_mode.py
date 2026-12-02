"""Code typing: indentation detection, indentation keys and editor compensation.

Compensation relies on one assumption: typing starts in an empty document, so
anything right of or below the cursor was inserted by the editor (auto-closed
brackets and quotes, braces pushed down by Enter).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import Enum
from functools import reduce
from math import gcd

from autotyper.engine.keyboard import VK_CONTROL, VK_DELETE, VK_END, VK_HOME, VK_SHIFT, Chord


class EditorStrategy(Enum):
    """How the target editor is treated."""

    RAW = "raw"
    COMPENSATE = "compensate"


class IndentKeys(Enum):
    """How leading whitespace is typed."""

    SPACES = "spaces"
    TAB_PER_LEVEL = "tab_per_level"


class IndentKind(Enum):
    NONE = "none"
    SPACES = "spaces"
    TABS = "tabs"
    MIXED = "mixed"


@dataclass(frozen=True)
class IndentStyle:
    """Detected indentation. `unit` is the spaces per level, or 0 if unknown."""

    kind: IndentKind
    unit: int


@dataclass(frozen=True)
class CodeOptions:
    strategy: EditorStrategy = EditorStrategy.COMPENSATE
    indent_keys: IndentKeys = IndentKeys.SPACES
    tab_width: int = 4
    dismiss_autocomplete: bool = True


@dataclass(frozen=True)
class IndentKey:
    """One key press of indentation and how many source characters it produces."""

    char: str
    covers: int


# Select from the cursor to the end of the document and delete it. With
# nothing selected, Delete at the end of the document does nothing.
CLEAR_AFTER_CURSOR: tuple[Chord, ...] = (
    Chord(VK_END, (VK_CONTROL, VK_SHIFT)),
    Chord(VK_DELETE),
)

# On a line holding only auto-indent, Shift+Home selects it and Delete removes
# it. The second pass covers editors whose smart Home stops at the indent
# first. It is only sent after CLEAR_AFTER_CURSOR, so an empty selection
# never makes Delete join the next line.
CLEAR_LINE_INDENT: tuple[Chord, ...] = (
    Chord(VK_HOME, (VK_SHIFT,)),
    Chord(VK_DELETE),
) * 2

# Sent after every Enter in Compensate mode, before the line's indentation.
LINE_RESET: tuple[Chord, ...] = CLEAR_AFTER_CURSOR + CLEAR_LINE_INDENT

_SPACE_UNITS = (8, 4, 2)
_UNIT_SHARE = 0.9


def line_start(text: str, index: int) -> int:
    """Index of the first character of the line containing `index`."""
    return text.rfind("\n", 0, index) + 1


def in_indentation(text: str, index: int) -> bool:
    """True if `text[index]` is part of its line's leading whitespace."""
    if index >= len(text) or text[index] not in " \t":
        return False
    return not text[line_start(text, index) : index].strip(" \t")


def indentation_end(text: str, index: int) -> int:
    """Index just past the run of spaces and tabs starting at `index`."""
    end = index
    while end < len(text) and text[end] in " \t":
        end += 1
    return end


def visual_width(whitespace: str, tab_width: int, start: int = 0) -> int:
    """Column reached after `whitespace`, starting at column `start`."""
    column = start
    for char in whitespace:
        column += tab_width - column % tab_width if char == "\t" else 1
    return column


def indentation_keys(
    whitespace: str, mode: IndentKeys, tab_width: int, start_column: int = 0
) -> list[IndentKey]:
    """Keys that type `whitespace`, starting at `start_column`.

    In TAB_PER_LEVEL mode a run of spaces reaching the next tab stop is one Tab
    press, which is exact in editors that insert spaces for Tab with the same
    tab width. Tabs in the source are always Tab presses.
    """
    keys: list[IndentKey] = []
    column = start_column
    index = 0
    while index < len(whitespace):
        char = whitespace[index]
        if char == "\t":
            keys.append(IndentKey("\t", 1))
            column += tab_width - column % tab_width
            index += 1
            continue
        if mode is IndentKeys.TAB_PER_LEVEL:
            to_stop = tab_width - column % tab_width
            run = len(whitespace[index:]) - len(whitespace[index:].lstrip(" "))
            if run >= to_stop:
                keys.append(IndentKey("\t", to_stop))
                column += to_stop
                index += to_stop
                continue
        keys.append(IndentKey(" ", 1))
        column += 1
        index += 1
    return keys


def detect_indent(text: str) -> IndentStyle:
    """Work out whether `text` is indented with tabs or spaces, and the unit."""
    tab_lines = 0
    mixed_lines = 0
    widths: Counter[int] = Counter()
    for line in text.split("\n"):
        if not line.strip():
            continue
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        if not indent:
            continue
        if " " in indent and "\t" in indent:
            mixed_lines += 1
        elif indent[0] == "\t":
            tab_lines += 1
        else:
            widths[len(indent)] += 1

    unit = _space_unit(widths)
    if mixed_lines or (tab_lines and widths):
        return IndentStyle(IndentKind.MIXED, unit)
    if tab_lines:
        return IndentStyle(IndentKind.TABS, 0)
    if widths:
        return IndentStyle(IndentKind.SPACES, unit)
    return IndentStyle(IndentKind.NONE, 0)


def _space_unit(widths: Counter[int]) -> int:
    total = sum(widths.values())
    if not total:
        return 0
    for unit in _SPACE_UNITS:
        matching = sum(count for width, count in widths.items() if width % unit == 0)
        if matching >= _UNIT_SHARE * total:
            return unit
    return reduce(gcd, widths)
