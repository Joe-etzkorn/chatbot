import ctypes
import threading
import time

import pytest

from autotyper.engine import keyboard
from autotyper.engine.clock import RealClock, VirtualClock
from autotyper.engine.focus import StaticDesktop, WindowInfo
from autotyper.engine.keyboard import VK_SHIFT, Chord, SilentKeyboard
from autotyper.engine.simulated import SimulatedEditor


def test_input_struct_matches_win32_size() -> None:
    pointer_size = ctypes.sizeof(ctypes.c_void_p)
    expected = 40 if pointer_size == 8 else 28
    assert ctypes.sizeof(keyboard._Input) == expected


def test_chord_reports_shift() -> None:
    assert Chord(0x41, (VK_SHIFT,)).uses_shift
    assert not Chord(0x41).uses_shift


def test_silent_keyboard_resolves_but_sends_nothing() -> None:
    editor = SimulatedEditor()
    silent = SilentKeyboard(editor)
    chord = silent.chord_for("A")
    assert chord == Chord(0x41, (VK_SHIFT,))
    silent.key_down(0x41)
    silent.key_up(0x41)
    assert editor.text == ""
    assert editor.key_downs == 0


def test_virtual_clock_moves_only_when_asked() -> None:
    clock = VirtualClock(start=5.0)
    wake = threading.Event()
    clock.sleep(2.5, wake)
    clock.advance(1.0)
    clock.sleep(-1.0, wake)
    assert clock.now() == pytest.approx(8.5)


def test_real_clock_sleep_wakes_early() -> None:
    wake = threading.Event()
    wake.set()
    started = time.monotonic()
    RealClock().sleep(5.0, wake)
    assert time.monotonic() - started < 0.5


def test_static_desktop_always_focused() -> None:
    window = WindowInfo(handle=7, title="Editor")
    desktop = StaticDesktop(window)
    assert desktop.foreground() == window
    assert not desktop.cursor_in_failsafe_corner()
    assert StaticDesktop().foreground() is not None
