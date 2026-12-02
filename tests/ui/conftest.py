"""Builds the app with fakes: simulated editor, stub prompts and a recording system."""

from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import pytest

from autotyper.alarm import Alarm
from autotyper.engine.clock import Clock, VirtualClock
from autotyper.engine.focus import Desktop, StaticDesktop
from autotyper.engine.session import SessionState
from autotyper.engine.simulated import SimulatedEditor
from autotyper.runner import Platform
from autotyper.storage.history import HistoryStore
from autotyper.storage.settings import Settings, SettingsStore
from autotyper.system import NullSystem
from autotyper.ui.app import AutoTyperApp, Services
from tests.fakes import FakePlayer

FAST = Settings(countdown_seconds=0, resume_delay_seconds=0.0)


class StubPrompts:
    def __init__(self) -> None:
        self.answer = True
        self.text: str | None = None
        self.save_path: str | None = None
        self.open_path: str | None = None
        self.messages: list[tuple[str, str]] = []
        self.questions: list[str] = []

    def confirm(self, title: str, message: str) -> bool:
        self.questions.append(message)
        return self.answer

    def ask_text(self, title: str, label: str, initial: str) -> str | None:
        return self.text

    def ask_save_path(self, title: str, default_name: str) -> str | None:
        return self.save_path

    def ask_open_path(self, title: str) -> str | None:
        return self.open_path

    def show_message(self, title: str, message: str) -> None:
        self.messages.append((title, message))


class RecordingSystem(NullSystem):
    def __init__(self) -> None:
        self.awake: list[bool] = []
        self.no_activate: list[int] = []
        self.notifications: list[tuple[str, str]] = []
        self.keys: set[str] = set()
        self.closed = False

    def keep_awake(self, enabled: bool) -> None:
        self.awake.append(enabled)

    def make_no_activate(self, window_id: int) -> None:
        self.no_activate.append(window_id)

    def notify(self, title: str, message: str) -> None:
        self.notifications.append((title, message))

    def keys_down(self, names: Iterable[str]) -> set[str]:
        return set(self.keys) & set(names)

    def close(self) -> None:
        self.closed = True


class Harness:
    """One app plus the fakes behind it."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        editor: SimulatedEditor,
        desktop: Desktop,
        clock_factory: Callable[[], Clock],
        settings: Settings,
    ) -> None:
        self.editor = editor
        self.prompts = StubPrompts()
        self.system = RecordingSystem()
        self.player = FakePlayer()
        self.settings_store = SettingsStore(tmp_path / "settings.json")
        self.settings_store.save(settings)
        self.history = HistoryStore(":memory:")
        self.alarms: list[Alarm] = []

        def make_alarm(current: Settings) -> Alarm:
            alarm = Alarm(
                self.player, folder=tmp_path / "sounds", max_minutes=current.alarm_max_minutes
            )
            alarm.ramp_seconds = 0.05
            self.alarms.append(alarm)
            return alarm

        self.app = AutoTyperApp(
            Services(
                platform=Platform(editor, desktop, clock_factory),
                settings_store=self.settings_store,
                history=self.history,
                alarm_factory=make_alarm,
                system_factory=lambda _window: self.system,
                prompts_factory=lambda _parent: self.prompts,
            )
        )
        self.app.update()

    def finish_run(self, timeout: float = 10.0) -> None:
        """Wait for the worker thread, then let the UI handle every event."""
        self.app.controller.join(timeout)
        assert not self.app.controller.running, "run did not finish"
        self.app.process_events()
        self.app.update()

    def wait_for_state(self, state: SessionState, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.app.controller.state is state:
                return
            time.sleep(0.01)
        raise AssertionError(f"controller never reached {state}")

    def close(self) -> None:
        try:
            if self.app.controller.running:
                self.app.controller.end()
                self.app.controller.join(3.0)
            for alarm in self.alarms:
                alarm.stop()
            self.app.destroy()
        except tk.TclError:
            pass


MakeHarness = Callable[..., Harness]


@pytest.fixture
def make_harness(tmp_path: Path) -> Iterator[MakeHarness]:
    harnesses: list[Harness] = []

    def factory(
        *,
        editor: SimulatedEditor | None = None,
        desktop: Desktop | None = None,
        clock_factory: Callable[[], Clock] = VirtualClock,
        settings: Settings = FAST,
    ) -> Harness:
        harness = Harness(
            tmp_path,
            editor=editor or SimulatedEditor(),
            desktop=desktop or StaticDesktop(),
            clock_factory=clock_factory,
            settings=settings,
        )
        harnesses.append(harness)
        return harness

    yield factory
    for harness in harnesses:
        harness.close()


@pytest.fixture
def harness(make_harness: MakeHarness) -> Harness:
    return make_harness()
