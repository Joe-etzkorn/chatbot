"""Test doubles for the typing session: focus, keyboard chaos and auto-resume."""

from __future__ import annotations

import random
from pathlib import Path

from autotyper.engine.clock import VirtualClock
from autotyper.engine.focus import WindowInfo
from autotyper.engine.keyboard import VK_BACK, Chord
from autotyper.engine.session import Controls
from autotyper.engine.simulated import SimulatedEditor

TARGET = WindowInfo(handle=1, title="Editor")
OTHER = WindowInfo(handle=2, title="Chat")
OWN = WindowInfo(handle=3, title="AutoTyper", is_own=True)


class FakeDesktop:
    """Focus that can move away, randomly or on demand.

    After a random loss, focus comes back on its own after a few checks, like a
    person clicking back into the editor.
    """

    def __init__(
        self,
        window: WindowInfo = TARGET,
        rng: random.Random | None = None,
        loss_chance: float = 0.0,
        focus_after_checks: int | None = None,
    ) -> None:
        self.window = window
        self.corner = False
        self.checks = 0
        self._rng = rng
        self._loss_chance = loss_chance
        self.focus_after_checks = focus_after_checks

    def foreground(self) -> WindowInfo | None:
        self.checks += 1
        if self.focus_after_checks is not None:
            self.focus_after_checks -= 1
            if self.focus_after_checks <= 0:
                self.window = TARGET
                self.focus_after_checks = None
        elif (
            self._rng is not None
            and self.window is TARGET
            and self._rng.random() < self._loss_chance
        ):
            self.window = OTHER
            self.focus_after_checks = self._rng.randint(1, 40)
        return self.window

    def cursor_in_failsafe_corner(self) -> bool:
        return self.corner


class ChaosKeyboard:
    """Forwards keys to an editor, may request Stop after any key-down, and
    fails the test if a key goes down while the target isn't focused.

    With `stop_on_vk`, every other press of that key requests Stop while the
    key is still down, so the retry after Resume can get through.
    """

    def __init__(
        self,
        editor: SimulatedEditor,
        desktop: FakeDesktop,
        controls: Controls,
        rng: random.Random | None = None,
        stop_chance: float = 0.0,
        stop_on_vk: int | None = None,
    ) -> None:
        self.editor = editor
        self.desktop = desktop
        self.controls = controls
        self.backspaces = 0
        self._rng = rng
        self._stop_chance = stop_chance
        self._stop_on_vk = stop_on_vk
        self._stop_key_presses = 0

    def chord_for(self, char: str) -> Chord | None:
        return self.editor.chord_for(char)

    def key_down(self, vk: int) -> None:
        assert self.desktop.window is TARGET, "key sent while the target had no focus"
        assert not self.controls.stop_requested(), "key sent after Stop"
        self.editor.key_down(vk)
        if vk == VK_BACK:
            self.backspaces += 1
        if vk == self._stop_on_vk:
            self._stop_key_presses += 1
            if self._stop_key_presses % 2:
                self.controls.request_stop()
        elif self._rng is not None and self._rng.random() < self._stop_chance:
            self.controls.request_stop()

    def key_up(self, vk: int) -> None:
        self.editor.key_up(vk)


class AutoResumeControls(Controls):
    """Resumes at once: checks no key is held, lets time pass, restores focus."""

    def __init__(
        self,
        editor: SimulatedEditor,
        desktop: FakeDesktop,
        clock: VirtualClock,
        stopped_seconds: float = 30.0,
        restore_focus: bool = True,
    ) -> None:
        super().__init__()
        self.resumes = 0
        self._editor = editor
        self._desktop = desktop
        self._clock = clock
        self._stopped_seconds = stopped_seconds
        self._restore_focus = restore_focus

    def wait_for_resume(self) -> bool:
        assert self._editor.held == frozenset(), "keys still held while stopped"
        self.resumes += 1
        self._clock.advance(self._stopped_seconds)
        self._desktop.corner = False
        if self._restore_focus:
            self._desktop.window = TARGET
        self.request_resume()
        return super().wait_for_resume()


class FakePlayer:
    def __init__(self) -> None:
        self.played: list[tuple[str, bool]] = []
        self.silenced = 0

    def play(self, path: Path, *, loop: bool) -> None:
        self.played.append((path.name, loop))

    def silence(self) -> None:
        self.silenced += 1
