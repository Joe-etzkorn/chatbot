"""Helpers that drive a SimulatedEditor directly, without the engine."""

from autotyper.engine.keyboard import VK_RETURN, VK_TAB, Chord
from autotyper.engine.simulated import SimulatedEditor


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
