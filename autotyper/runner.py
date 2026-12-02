"""Plans a run from the UI's fields and settings, and runs it on a worker thread.

Nothing here uses tkinter: the UI calls `plan_run`, starts a `RunController`
and polls its event queue with `after()`.
"""

from __future__ import annotations

import logging
import queue
import random
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from autotyper.engine.clock import Clock, RealClock
from autotyper.engine.focus import Desktop
from autotyper.engine.humanizer import Humanizer
from autotyper.engine.keyboard import Keyboard
from autotyper.engine.pacing import (
    Pacer,
    SpeedPreset,
    TimingMode,
    WpmRange,
    check_total_time,
    preset_target_seconds,
    words_per_minute,
)
from autotyper.engine.session import (
    ContentMode,
    Controls,
    Field,
    SessionEvent,
    SessionState,
    SessionSummary,
    StateChanged,
    TypingSession,
    estimate_profile,
)
from autotyper.storage.settings import Settings
from autotyper.text.sanitizer import CanType, Finding, scan

logger = logging.getLogger(__name__)

_SEED_RANGE = 2**32


@dataclass(frozen=True)
class FieldDraft:
    """A field as the user entered it."""

    name: str
    text: str
    mode: ContentMode


@dataclass(frozen=True)
class TimingChoice:
    mode: TimingMode
    preset: SpeedPreset = SpeedPreset.NORMAL
    total_seconds: int = 30 * 60
    allow_long_breaks: bool = False

    @property
    def value(self) -> str:
        """The preset name or the number of seconds, as stored in the history."""
        return self.preset.value if self.mode is TimingMode.SPEED else str(self.total_seconds)


@dataclass(frozen=True)
class Blocker:
    """A character that keeps the run from starting."""

    field_index: int
    field_name: str
    finding: Finding


@dataclass(frozen=True)
class RunPlan:
    fields: tuple[Field, ...]
    timing: TimingChoice
    target_seconds: float
    required_wpm: float
    blockers: tuple[Blocker, ...]
    hidden_summary: dict[str, int]
    problem: str = ""

    @property
    def ready(self) -> bool:
        return not self.problem and not self.blockers

    @property
    def chars(self) -> int:
        return sum(len(f.text) for f in self.fields)


def plan_run(
    drafts: Sequence[FieldDraft],
    settings: Settings,
    timing: TimingChoice,
    *,
    can_type: CanType,
    rng: random.Random | None = None,
) -> RunPlan:
    """Work out what will be typed, how long it takes, and what stops it starting.

    Empty fields are left out. Without `rng` a speed preset uses the middle of
    its range, which keeps the on-screen estimate steady.
    """
    fields: list[Field] = []
    blockers: list[Blocker] = []
    hidden: Counter[str] = Counter()
    for draft in drafts:
        code = draft.mode is ContentMode.CODE
        text = draft.text.replace("\r\n", "\n") if code else draft.text
        if not text:
            continue
        report = scan(text, code=code, can_type=can_type)
        hidden.update(finding.category.value for finding in report.findings)
        index = len(fields)
        blockers.extend(Blocker(index, draft.name, f) for f in report.findings if f.blocks)
        fields.append(Field(draft.name, text, draft.mode))

    chars = sum(len(f.text) for f in fields)
    if not fields:
        return RunPlan((), timing, 0.0, 0.0, (), {}, "There is nothing to type.")

    problem = ""
    if timing.mode is TimingMode.SPEED:
        wpm = settings.wpm_range(timing.preset)
        if rng is None:
            middle = (wpm.low + wpm.high) / 2
            wpm, rng = WpmRange(middle, middle), random.Random(0)
        code_chars = sum(len(f.text) for f in fields if f.mode is ContentMode.CODE)
        target = preset_target_seconds(chars - code_chars, code_chars, wpm, rng)
        required = words_per_minute(chars, target)
    else:
        target = float(timing.total_seconds)
        feasibility = check_total_time(chars, target, allow_long_breaks=timing.allow_long_breaks)
        required = feasibility.required_wpm
        if not feasibility.ok:
            problem = feasibility.message
    return RunPlan(tuple(fields), timing, target, required, tuple(blockers), dict(hidden), problem)


def format_duration(seconds: float) -> str:
    total = max(0, round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    if minutes:
        return f"{minutes} min {secs} s" if minutes < 10 and secs else f"{minutes} min"
    return f"{secs} s"


def estimate_text(plan: RunPlan, *, countdown: float, now: datetime) -> str:
    """For example "about 1 h 12 min, finishes around 15:40, 32 WPM"."""
    finish = now + timedelta(seconds=countdown + plan.target_seconds)
    return (
        f"About {format_duration(plan.target_seconds)}, finishes around "
        f"{finish:%H:%M}, {plan.required_wpm:.0f} WPM"
    )


@dataclass(frozen=True)
class Platform:
    """Where keys go and how focus and time are read."""

    keyboard: Keyboard
    desktop: Desktop
    clock_factory: Callable[[], Clock] = RealClock


@dataclass(frozen=True)
class RunFinished:
    summary: SessionSummary
    plan: RunPlan


RunEvent = SessionEvent | RunFinished


class RunController:
    """Runs one plan at a time on a worker thread; events arrive on `events`."""

    def __init__(self, platform: Platform) -> None:
        self.events: queue.Queue[RunEvent] = queue.Queue()
        self._platform = platform
        self._controls: Controls | None = None
        self._thread: threading.Thread | None = None
        self._state: SessionState | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def state(self) -> SessionState | None:
        with self._lock:
            return self._state

    def start(self, plan: RunPlan, settings: Settings, *, seed: int | None = None) -> None:
        if not plan.ready:
            raise ValueError(plan.problem or "Some characters can't be typed.")
        if self.running:
            raise RuntimeError("A run is already in progress.")
        controls = Controls()
        self._controls = controls
        with self._lock:
            self._state = SessionState.COUNTDOWN
        self._thread = threading.Thread(
            target=self._work, args=(plan, settings, controls, seed), name="typing", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if self._controls is not None:
            self._controls.request_stop()

    def resume(self) -> None:
        if self._controls is not None:
            self._controls.request_resume()

    def end(self) -> None:
        if self._controls is not None:
            self._controls.request_end()

    def toggle(self) -> None:
        """F9: resume when stopped or waiting for the next field, otherwise stop."""
        if self.state in (SessionState.STOPPED, SessionState.WAITING_NEXT_FIELD):
            self.resume()
        elif self.running:
            self.stop()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _work(
        self, plan: RunPlan, settings: Settings, controls: Controls, seed: int | None
    ) -> None:
        rng = random.Random(seed)
        options = settings.session_options()
        config = settings.humanizer_config()
        started = datetime.now()
        try:
            profile = estimate_profile(
                plan.fields,
                layout=self._platform.keyboard,
                options=options,
                config=config,
                seed=rng.randrange(_SEED_RANGE),
            )
            session = TypingSession(
                plan.fields,
                keyboard=self._platform.keyboard,
                desktop=self._platform.desktop,
                clock=self._platform.clock_factory(),
                controls=controls,
                humanizer=Humanizer(config, random.Random(rng.randrange(_SEED_RANGE))),
                pacer=Pacer(
                    profile, plan.target_seconds, rng=random.Random(rng.randrange(_SEED_RANGE))
                ),
                options=options,
                on_event=self._on_event,
            )
            summary = session.run()
        except Exception as exc:
            logger.exception("The typing run failed")
            summary = SessionSummary(
                state=SessionState.FAILED,
                results=(),
                started_at=started,
                ended_at=datetime.now(),
                active_seconds=0.0,
                stops=0,
                error=str(exc) or type(exc).__name__,
            )
            self._on_event(StateChanged(SessionState.FAILED, detail=summary.error or ""))
        self.events.put(RunFinished(summary, plan))

    def _on_event(self, event: SessionEvent) -> None:
        if isinstance(event, StateChanged):
            with self._lock:
                self._state = event.state
        self.events.put(event)
