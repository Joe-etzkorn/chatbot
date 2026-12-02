"""An in-memory editor driven by key events, used to verify what the engine types.

It understands a US keyboard layout and can imitate the editor features that
break code typing: auto-indent, auto-closed brackets and quotes with
overtyping, smart Home, Tab inserting spaces, an autocomplete popup that Enter
or Tab accepts, and inline ghost-text suggestions on blank lines that Tab
accepts.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from autotyper.engine.keyboard import (
    MODIFIER_KEYS,
    VK_BACK,
    VK_CONTROL,
    VK_DELETE,
    VK_END,
    VK_ESCAPE,
    VK_HOME,
    VK_MENU,
    VK_RETURN,
    VK_SHIFT,
    VK_SPACE,
    VK_TAB,
    Chord,
)

_SHIFTED_DIGITS = ")!@#$%^&*("
_OEM_KEYS: tuple[tuple[int, str, str], ...] = (
    (0xBA, ";", ":"),
    (0xBB, "=", "+"),
    (0xBC, ",", "<"),
    (0xBD, "-", "_"),
    (0xBE, ".", ">"),
    (0xBF, "/", "?"),
    (0xC0, "`", "~"),
    (0xDB, "[", "{"),
    (0xDC, "\\", "|"),
    (0xDD, "]", "}"),
    (0xDE, "'", '"'),
)


def _build_us_layout() -> dict[str, Chord]:
    layout = {" ": Chord(VK_SPACE)}
    for offset in range(26):
        vk = 0x41 + offset
        layout[chr(ord("a") + offset)] = Chord(vk)
        layout[chr(ord("A") + offset)] = Chord(vk, (VK_SHIFT,))
    for digit in range(10):
        vk = 0x30 + digit
        layout[str(digit)] = Chord(vk)
        layout[_SHIFTED_DIGITS[digit]] = Chord(vk, (VK_SHIFT,))
    for vk, plain, shifted in _OEM_KEYS:
        layout[plain] = Chord(vk)
        layout[shifted] = Chord(vk, (VK_SHIFT,))
    return layout


US_LAYOUT = MappingProxyType(_build_us_layout())
_TYPED_BY_KEY = {(chord.vk, chord.uses_shift): char for char, chord in US_LAYOUT.items()}
_TYPED_BY_KEY[(VK_SPACE, True)] = " "

_PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
_CLOSERS = frozenset(_PAIRS.values())
# Like real editors, only auto-close before whitespace, the end, or a closing bracket.
_AUTO_CLOSE_BEFORE = frozenset(")]}")
_BLOCK_OPENERS = (":", "{", "(", "[")

# Text an accepted autocomplete suggestion inserts.
COMPLETION = "_completion"


@dataclass(frozen=True)
class EditorBehavior:
    auto_indent: bool = False
    indent_unit: int = 4
    auto_close: bool = False
    overtype: bool = True
    smart_home: bool = False
    autocomplete: bool = False
    tab_inserts_spaces: bool = False
    tab_size: int = 4
    inline_suggestions: bool = False


PLAIN_EDITOR = EditorBehavior()
CODE_EDITOR = EditorBehavior(
    auto_indent=True,
    auto_close=True,
    overtype=True,
    smart_home=True,
    autocomplete=True,
    tab_inserts_spaces=True,
)


class KeyProtocolError(AssertionError):
    """A key was pressed twice without a release, released unpressed, or unknown."""


class SimulatedEditor:
    """A text buffer with a cursor and selection that reacts to key events."""

    def __init__(self, behavior: EditorBehavior = PLAIN_EDITOR) -> None:
        self.behavior = behavior
        self.text = ""
        self.cursor = 0
        self.key_downs = 0
        self._anchor: int | None = None
        self._held: set[int] = set()
        self._suggesting = False
        self._ghost = False

    @property
    def held(self) -> frozenset[int]:
        """Keys currently held down."""
        return frozenset(self._held)

    @property
    def suggesting(self) -> bool:
        """True while the autocomplete popup is open."""
        return self._suggesting

    def chord_for(self, char: str) -> Chord | None:
        return US_LAYOUT.get(char)

    @property
    def ghost_visible(self) -> bool:
        """True while an inline suggestion is shown."""
        return self._ghost

    def key_down(self, vk: int) -> None:
        if vk in self._held:
            raise KeyProtocolError(f"Key 0x{vk:02X} pressed twice without a release.")
        self._held.add(vk)
        self.key_downs += 1
        if vk not in MODIFIER_KEYS:
            ghost = self._ghost
            self._ghost = False
            self._apply(vk, ghost=ghost)
            if vk in (VK_RETURN, VK_TAB, VK_BACK, VK_DELETE):
                self._offer_ghost()

    def key_up(self, vk: int) -> None:
        if vk not in self._held:
            raise KeyProtocolError(f"Key 0x{vk:02X} released without a press.")
        self._held.discard(vk)

    def _apply(self, vk: int, *, ghost: bool) -> None:
        shift = VK_SHIFT in self._held
        if VK_CONTROL in self._held or VK_MENU in self._held:
            self._apply_shortcut(vk, shift=shift)
        elif vk == VK_RETURN:
            self._enter()
        elif vk == VK_TAB and ghost:
            self._insert(COMPLETION)
        elif vk == VK_TAB:
            self._tab()
        elif vk == VK_BACK:
            self._backspace()
        elif vk == VK_DELETE:
            self._delete()
        elif vk == VK_ESCAPE:
            # Like VS Code: close the popup and collapse any selection to the cursor.
            self._suggesting = False
            self._anchor = None
        elif vk == VK_HOME:
            self._home(select=shift)
        elif vk == VK_END:
            self._move(self._line_end(), select=shift)
        else:
            char = _TYPED_BY_KEY.get((vk, shift))
            if char is None:
                raise KeyProtocolError(f"Unknown key 0x{vk:02X}.")
            self._type(char)

    def _apply_shortcut(self, vk: int, *, shift: bool) -> None:
        if VK_MENU in self._held:
            raise KeyProtocolError("Alt shortcuts are not simulated.")
        if vk == VK_END:
            self._move(len(self.text), select=shift)
        elif vk == VK_HOME:
            self._move(0, select=shift)
        else:
            raise KeyProtocolError(f"Unsupported shortcut Ctrl+0x{vk:02X}.")

    def _line_start(self, position: int | None = None) -> int:
        at = self.cursor if position is None else position
        return self.text.rfind("\n", 0, at) + 1

    def _line_end(self, position: int | None = None) -> int:
        at = self.cursor if position is None else position
        end = self.text.find("\n", at)
        return len(self.text) if end == -1 else end

    def _insert(self, value: str) -> None:
        self.text = self.text[: self.cursor] + value + self.text[self.cursor :]
        self.cursor += len(value)

    def _insert_after_cursor(self, value: str) -> None:
        self.text = self.text[: self.cursor] + value + self.text[self.cursor :]

    def _delete_selection(self) -> bool:
        if self._anchor is None:
            return False
        low, high = sorted((self._anchor, self.cursor))
        self.text = self.text[:low] + self.text[high:]
        self.cursor = low
        self._anchor = None
        return True

    def _move(self, position: int, *, select: bool) -> None:
        if select:
            if self._anchor is None:
                self._anchor = self.cursor
        else:
            self._anchor = None
        self.cursor = position
        if self._anchor == self.cursor:
            self._anchor = None

    def _offer_ghost(self) -> None:
        """After an edit, suggest code when the cursor ends a whitespace-only line."""
        if not self.behavior.inline_suggestions or self._anchor is not None:
            return
        at_line_end = self.cursor == self._line_end()
        blank = not self.text[self._line_start() : self.cursor].strip(" \t")
        self._ghost = at_line_end and blank

    def _accept_suggestion(self) -> bool:
        if not (self.behavior.autocomplete and self._suggesting):
            return False
        self._insert(COMPLETION)
        self._suggesting = False
        return True

    def _type(self, char: str) -> None:
        self._delete_selection()
        behavior = self.behavior
        following = self.text[self.cursor : self.cursor + 1]
        if behavior.autocomplete:
            self._suggesting = char.isalnum() or char == "_"
        if behavior.auto_close and behavior.overtype and char in _CLOSERS and following == char:
            self.cursor += 1
            return
        self._insert(char)
        if (
            behavior.auto_close
            and char in _PAIRS
            and (not following or following.isspace() or following in _AUTO_CLOSE_BEFORE)
        ):
            self._insert_after_cursor(_PAIRS[char])

    def _enter(self) -> None:
        if self._accept_suggestion():
            return
        self._delete_selection()
        behavior = self.behavior
        start = self._line_start()
        line = self.text[start : self._line_end(start)]
        indent = line[: len(line) - len(line.lstrip(" \t"))] if behavior.auto_indent else ""
        before = self.text[start : self.cursor].rstrip()
        following = self.text[self.cursor : self.cursor + 1]
        extra = ""
        if behavior.auto_indent and before.endswith(_BLOCK_OPENERS):
            extra = " " * behavior.indent_unit
        self._insert("\n" + indent + extra)
        opener = before[-1:]
        if behavior.auto_indent and opener in _PAIRS and following == _PAIRS[opener]:
            self._insert_after_cursor("\n" + indent)

    def _tab(self) -> None:
        if self._accept_suggestion():
            return
        self._delete_selection()
        behavior = self.behavior
        if behavior.tab_inserts_spaces:
            column = 0
            for char in self.text[self._line_start() : self.cursor]:
                column += behavior.tab_size - column % behavior.tab_size if char == "\t" else 1
            self._insert(" " * (behavior.tab_size - column % behavior.tab_size))
        else:
            self._insert("\t")

    def _backspace(self) -> None:
        if self._delete_selection() or self.cursor == 0:
            return
        previous = self.text[self.cursor - 1]
        following = self.text[self.cursor : self.cursor + 1]
        end = self.cursor
        if self.behavior.auto_close and previous in _PAIRS and following == _PAIRS[previous]:
            end += 1
        self.text = self.text[: self.cursor - 1] + self.text[end:]
        self.cursor -= 1

    def _delete(self) -> None:
        if self._delete_selection() or self.cursor >= len(self.text):
            return
        self.text = self.text[: self.cursor] + self.text[self.cursor + 1 :]

    def _home(self, *, select: bool) -> None:
        start = self._line_start()
        target = start
        if self.behavior.smart_home:
            line = self.text[start : self._line_end(start)]
            stripped = line.lstrip(" \t")
            first = start + len(line) - len(stripped) if stripped else start
            target = start if self.cursor == first else first
        self._move(target, select=select)
