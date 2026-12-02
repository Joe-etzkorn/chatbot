import pytest

from autotyper.engine.code_mode import (
    CLEAR_AFTER_CURSOR,
    LINE_RESET,
    IndentKey,
    IndentKeys,
    IndentKind,
    IndentStyle,
    detect_indent,
    in_indentation,
    indentation_end,
    indentation_keys,
    line_start,
    visual_width,
)
from autotyper.engine.keyboard import VK_ESCAPE, VK_RETURN, VK_TAB, Chord
from autotyper.engine.simulated import (
    CODE_EDITOR,
    PLAIN_EDITOR,
    EditorBehavior,
    SimulatedEditor,
)
from tests.helpers import press, type_text


def test_line_helpers() -> None:
    text = "ab\n  \tcd\n"
    assert line_start(text, 0) == 0
    assert line_start(text, 5) == 3
    assert [in_indentation(text, i) for i in range(len(text))] == [
        False,
        False,
        False,
        True,
        True,
        True,
        False,
        False,
        False,
    ]
    assert indentation_end(text, 3) == 6
    assert visual_width("  \t ", 4) == 5
    assert visual_width("\t", 4, start=2) == 4


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("def f():\n    if x:\n        y()\n    return 1\n", IndentStyle(IndentKind.SPACES, 4)),
        ("f() {\n  if (x) {\n    y();\n  }\n}\n", IndentStyle(IndentKind.SPACES, 2)),
        ("f() {\n\tif (x) {\n\t\ty();\n\t}\n}\n", IndentStyle(IndentKind.TABS, 0)),
        ("a:\n\tb\n    c\n", IndentStyle(IndentKind.MIXED, 4)),
        ("a:\n \tb\n", IndentStyle(IndentKind.MIXED, 0)),
        ("no indentation\n\n", IndentStyle(IndentKind.NONE, 0)),
        (
            "x = f(a,\n      b)\ndef g():\n" + "    pass\n" * 10,
            IndentStyle(IndentKind.SPACES, 4),
        ),
        ("a\n   b\n      c\n", IndentStyle(IndentKind.SPACES, 3)),
    ],
)
def test_detect_indent(text: str, expected: IndentStyle) -> None:
    assert detect_indent(text) == expected


def test_indentation_keys_spaces_mode_is_literal() -> None:
    keys = indentation_keys("  \t", IndentKeys.SPACES, 4)
    assert keys == [IndentKey(" ", 1), IndentKey(" ", 1), IndentKey("\t", 1)]


def test_indentation_keys_tab_per_level() -> None:
    assert indentation_keys(" " * 8, IndentKeys.TAB_PER_LEVEL, 4) == [IndentKey("\t", 4)] * 2
    assert indentation_keys(" " * 6, IndentKeys.TAB_PER_LEVEL, 4) == [
        IndentKey("\t", 4),
        IndentKey(" ", 1),
        IndentKey(" ", 1),
    ]
    assert indentation_keys(" " * 6, IndentKeys.TAB_PER_LEVEL, 4, start_column=2) == [
        IndentKey("\t", 2),
        IndentKey("\t", 4),
    ]
    assert indentation_keys("\t\t", IndentKeys.TAB_PER_LEVEL, 4) == [IndentKey("\t", 1)] * 2


@pytest.mark.parametrize("whitespace", ["", " ", "    ", "      ", " " * 12, "  " * 7])
@pytest.mark.parametrize("tab_width", [2, 4, 8])
def test_tab_per_level_reproduces_spaces_in_space_inserting_editor(
    whitespace: str, tab_width: int
) -> None:
    editor = SimulatedEditor(EditorBehavior(tab_inserts_spaces=True, tab_size=tab_width))
    for key in indentation_keys(whitespace, IndentKeys.TAB_PER_LEVEL, tab_width):
        type_text(editor, key.char)
    assert editor.text == whitespace
    keys = indentation_keys(whitespace, IndentKeys.TAB_PER_LEVEL, tab_width)
    assert sum(k.covers for k in keys) == len(whitespace)


def test_line_reset_clears_auto_indent_and_pushed_braces() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "if (x) {")
    press(editor, Chord(VK_RETURN))
    assert editor.text == "if (x) {\n    \n}"
    for chord in LINE_RESET:
        press(editor, chord)
    assert (editor.text, editor.cursor) == ("if (x) {\n", 9)


@pytest.mark.parametrize(
    "behavior",
    [
        PLAIN_EDITOR,
        CODE_EDITOR,
        EditorBehavior(smart_home=True),
        EditorBehavior(auto_indent=True),
    ],
)
def test_line_reset_never_joins_lines_or_deletes_text(behavior: EditorBehavior) -> None:
    editor = SimulatedEditor(behavior)
    type_text(editor, "first")
    press(editor, Chord(VK_ESCAPE))
    press(editor, Chord(VK_RETURN))
    for _ in range(3):
        for chord in LINE_RESET:
            press(editor, chord)
    assert (editor.text, editor.cursor) == ("first\n", 6)


def test_line_reset_removes_partially_typed_indentation() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "a:")
    press(editor, Chord(VK_RETURN))
    press(editor, Chord(VK_TAB))
    assert editor.text == "a:\n        "
    for chord in LINE_RESET:
        press(editor, chord)
    assert editor.text == "a:\n"


def test_clear_after_cursor_removes_auto_closers() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, 'x = ["a')
    assert editor.text == 'x = ["a"]'
    for chord in CLEAR_AFTER_CURSOR:
        press(editor, chord)
    assert editor.text == 'x = ["a'
