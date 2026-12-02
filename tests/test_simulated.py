import pytest

from autotyper.engine.keyboard import (
    VK_BACK,
    VK_CONTROL,
    VK_DELETE,
    VK_END,
    VK_ESCAPE,
    VK_HOME,
    VK_RETURN,
    VK_SHIFT,
    VK_TAB,
    Chord,
)
from autotyper.engine.simulated import (
    CODE_EDITOR,
    COMPLETION,
    PLAIN_EDITOR,
    EditorBehavior,
    KeyProtocolError,
    SimulatedEditor,
)


def press(editor: SimulatedEditor, chord: Chord) -> None:
    for modifier in chord.modifiers:
        editor.key_down(modifier)
    editor.key_down(chord.vk)
    editor.key_up(chord.vk)
    for modifier in reversed(chord.modifiers):
        editor.key_up(modifier)


def type_text(editor: SimulatedEditor, text: str) -> None:
    for char in text:
        if char == "\n":
            press(editor, Chord(VK_RETURN))
        elif char == "\t":
            press(editor, Chord(VK_TAB))
        else:
            chord = editor.chord_for(char)
            assert chord is not None, char
            press(editor, chord)


def test_us_layout_round_trips_printable_ascii() -> None:
    editor = SimulatedEditor(PLAIN_EDITOR)
    printable = "".join(chr(code) for code in range(32, 127))
    type_text(editor, printable)
    assert editor.text == printable
    assert editor.held == frozenset()


def test_plain_editor_types_newlines_and_tabs_literally() -> None:
    editor = SimulatedEditor(PLAIN_EDITOR)
    type_text(editor, "if x:\n\ty = (1)\n")
    assert editor.text == "if x:\n\ty = (1)\n"


def test_key_protocol_violations_are_reported() -> None:
    editor = SimulatedEditor()
    editor.key_down(0x41)
    with pytest.raises(KeyProtocolError):
        editor.key_down(0x41)
    with pytest.raises(KeyProtocolError):
        editor.key_up(0x42)
    with pytest.raises(KeyProtocolError):
        press(editor, Chord(0x07))


def test_auto_indent_keeps_and_increases_indentation() -> None:
    editor = SimulatedEditor(EditorBehavior(auto_indent=True))
    type_text(editor, "    x = 1\n")
    assert editor.text == "    x = 1\n    "
    type_text(editor, "if y:\n")
    assert editor.text.endswith("    if y:\n        ")


def test_auto_indent_without_compensation_staircases() -> None:
    editor = SimulatedEditor(EditorBehavior(auto_indent=True))
    type_text(editor, "def f():\n    return 1\n")
    assert editor.text != "def f():\n    return 1\n"
    assert "        return 1" in editor.text


def test_auto_close_overtype_and_brace_split() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "f(")
    assert (editor.text, editor.cursor) == ("f()", 2)
    type_text(editor, "x)")
    assert (editor.text, editor.cursor) == ("f(x)", 4)
    type_text(editor, " {")
    press(editor, Chord(VK_RETURN))
    assert editor.text == "f(x) {\n    \n}"


def test_no_overtype_leaves_auto_closer_behind() -> None:
    editor = SimulatedEditor(EditorBehavior(auto_close=True, overtype=False))
    type_text(editor, '"a"')
    assert editor.text == '"a""'
    assert editor.cursor == 3


def test_backspace_deletes_auto_closed_pair() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "(")
    press(editor, Chord(VK_BACK))
    assert editor.text == ""


def test_ctrl_shift_end_selects_to_document_end() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "x = [")
    press(editor, Chord(VK_END, (VK_CONTROL, VK_SHIFT)))
    press(editor, Chord(VK_DELETE))
    assert editor.text == "x = ["


def test_smart_home_toggles_between_indent_and_column_one() -> None:
    editor = SimulatedEditor(EditorBehavior(smart_home=True))
    type_text(editor, "    abc")
    press(editor, Chord(VK_HOME))
    assert editor.cursor == 4
    press(editor, Chord(VK_HOME))
    assert editor.cursor == 0


def test_shift_home_on_whitespace_only_line_selects_it() -> None:
    for behavior in (PLAIN_EDITOR, EditorBehavior(smart_home=True)):
        editor = SimulatedEditor(behavior)
        type_text(editor, "a\n    ")
        press(editor, Chord(VK_HOME, (VK_SHIFT,)))
        press(editor, Chord(VK_DELETE))
        assert editor.text == "a\n"


def test_tab_inserts_spaces_to_next_stop() -> None:
    editor = SimulatedEditor(EditorBehavior(tab_inserts_spaces=True, tab_size=4))
    type_text(editor, "ab\t")
    assert editor.text == "ab  "


def test_autocomplete_is_accepted_by_enter_unless_dismissed() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "pri")
    assert editor.suggesting
    press(editor, Chord(VK_RETURN))
    assert editor.text == "pri" + COMPLETION

    editor = SimulatedEditor(CODE_EDITOR)
    type_text(editor, "pri")
    press(editor, Chord(VK_ESCAPE))
    press(editor, Chord(VK_RETURN))
    assert editor.text == "pri\n"


def test_typing_over_a_selection_replaces_it() -> None:
    editor = SimulatedEditor()
    type_text(editor, "abc")
    press(editor, Chord(VK_HOME, (VK_SHIFT,)))
    type_text(editor, "x")
    assert editor.text == "x"
